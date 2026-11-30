"""Own exactly two persistent workers, bounded pipes, and their descendants."""
import base64
from dataclasses import asdict
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
import uuid
from pipeline import NO_WINDOW
from windows_job import WindowsJob


class LiveWorkers:
    def __init__(self,settings,session_id,temp_root,capture=True,modes=('privacy','asr')):
        self.settings,self.session_id,self.temp_root=settings,session_id,Path(temp_root)
        self.capture=capture;self.children={};self.jobs={};self.locks={};self.waiters={}
        self.modes=modes
        self.stopped=threading.Event();self.ready=set();self.failed=set();self.closing=False;self.emit=lambda e:None

    def start(self,emit):
        self.emit=emit;self.temp_root.mkdir(parents=True,exist_ok=True)
        python=self.settings.pii_home/'.venv/Scripts/python.exe'
        for mode in self.modes:
            env=os.environ.copy();env.update(TEMP=str(self.temp_root),TMP=str(self.temp_root),PYTHONDONTWRITEBYTECODE='1',PYTHONIOENCODING='utf-8',
                PYTHONPATH=str(self.settings.asr_home/'deps'))
            process=subprocess.Popen([str(python),'-B',str(Path(__file__).with_name('live_worker.py'))],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,
                creationflags=NO_WINDOW,text=True,encoding='utf-8',bufsize=1)
            self.children[mode]=process;self.locks[mode]=threading.Lock()
            boot=json.loads(process.stdout.readline(1000))
            if boot.get('stage')!='boot' or not isinstance(boot.get('pid'),int):
                process.terminate();raise RuntimeError('Рабочий процесс не запустился.')
            from types import SimpleNamespace
            job=WindowsJob();job.assign(SimpleNamespace(pid=boot['pid']));self.jobs[mode]=job
            self._send(mode,dict(cmd='start',session_id=self.session_id,mode=mode,capture=self.capture,
                temp_root=str(self.temp_root/mode),pii_home=str(self.settings.pii_home),asr_home=str(self.settings.asr_home)))
            threading.Thread(target=self._read,args=(mode,process),daemon=True).start()

    def _send(self,mode,value):
        text=json.dumps(value,ensure_ascii=False)+'\n'
        if len(text.encode('utf-8'))>2*1024*1024:raise ValueError('Слишком большой пакет IPC.')
        with self.locks[mode]:
            process=self.children[mode]
            process.stdin.write(text);process.stdin.flush()

    def _read(self,mode,process):
        stopped=False
        try:
            while True:
                line=process.stdout.readline(2*1024*1024+1)
                if not line:break
                if len(line)>2*1024*1024:raise ValueError('IPC limit')
                event=json.loads(line)
                if event.get('session_id')!=self.session_id:continue
                stage=event['stage']
                if stage=='ready':self.ready.add(mode)
                if stage=='sanitized':
                    waiter=self.waiters.get(event['identity'])
                    if waiter:waiter.put(event['text'])
                    continue
                if stage=='stopped':
                    stopped=True
                    if mode=='asr':self._send('privacy',dict(cmd='finish'))
                    else:self.stopped.set()
                self.emit(event)
        except Exception:pass
        finally:
            # EOF precedes poll() observing process termination on Windows.
            if not self.closing and not stopped:
                self.failed.add(mode)
                self.emit(dict(stage='health',session_id=self.session_id,health='worker_failed',kind=mode))

    def submit_audio(self,chunk):
        value=asdict(chunk);value['pcm16']=base64.b64encode(chunk.pcm16).decode('ascii')
        self._send('asr',dict(cmd='audio',chunk=value))

    def submit_privacy(self,segment):self._send('privacy',dict(cmd='privacy',segment=asdict(segment)))

    def sanitize_text(self,text,cancel=None,timeout=60):
        if 'privacy' in self.failed:raise RuntimeError('Локальный фильтр остановлен. Отправка заблокирована.')
        identity=uuid.uuid4().hex;waiter=queue.Queue(maxsize=1);self.waiters[identity]=waiter
        try:
            self._send('privacy',dict(cmd='sanitize',identity=identity,text=text))
            deadline=time.monotonic()+timeout
            while time.monotonic()<deadline:
                if cancel and cancel.is_set():raise RuntimeError('Фильтрация отменена.')
                if 'privacy' in self.failed:raise RuntimeError('Локальный фильтр остановлен. Отправка заблокирована.')
                try:return waiter.get(timeout=.1)
                except queue.Empty:pass
            raise RuntimeError('Локальный фильтр недоступен. Отправка заблокирована.')
        finally:self.waiters.pop(identity,None)

    def finish_input(self):
        if 'asr' in self.children:self._send('asr',dict(cmd='finish'))
        elif 'privacy' in self.children:self._send('privacy',dict(cmd='finish'))

    def close(self,timeout_s=10):
        self.closing=True
        failures=[]
        for job in self.jobs.values():
            try:job.close()
            except Exception:failures.append('job')
        for child in self.children.values():
            try:
                if child.poll() is None:child.terminate()
                child.wait(timeout=timeout_s)
            except Exception:failures.append('process')
            for stream in (child.stdin,child.stdout):
                try:stream.close()
                except OSError:pass  # Peer may have exited before buffered pipe close.
        self.children.clear();self.jobs.clear()
        if failures:raise RuntimeError('Не удалось подтвердить остановку всех собственных процессов.')
