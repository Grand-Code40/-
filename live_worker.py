"""Long-lived model processes. Protocol on pipes; model stdout is discarded."""
import base64
from dataclasses import asdict
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time


def segment_from_result(chunk,result):
    from coach_types import RawSegment
    text=' '.join(result.texts).strip()
    if not text:return None
    offset=chunk.start_sample/16;duration=len(chunk.pcm16)/32
    first,last=0,duration
    if result.words:
        first=max(0,min(duration,result.words[0].start_ts*1000))
        last=max(first,min(duration,result.words[-1].end_ts*1000))
    return RawSegment(chunk.session_id,chunk.source+'-'+chunk.chunk_id,chunk.source,
                      round(offset+first),round(offset+last),text)


def main():
    wire=sys.stdout
    sys.stdout=open(os.devnull,'w')
    lock=threading.Lock()
    def send(stage,**values):
        with lock:
            wire.write(json.dumps(dict(stage=stage,**values),ensure_ascii=False)+'\n');wire.flush()
    send('boot',pid=os.getpid())
    first=json.loads(sys.stdin.readline(2*1024*1024))  # Parent assigns Job before this command.
    session=first['session_id'];mode=first['mode'];root=Path(first['temp_root'])
    os.environ.update(TEMP=str(root),TMP=str(root),PYTHONDONTWRITEBYTECODE='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1')
    root.mkdir(parents=True,exist_ok=True)
    capture=None;frames=queue.Queue(maxsize=3750)
    def health(event):send('health',session_id=session,**{k:v for k,v in event.items() if k!='stage'},health=event['stage'])
    def frame(value):
        try:frames.put_nowait(value)
        except queue.Full:health(dict(stage='gap',source=value.source))
    if mode=='asr' and first.get('capture',True):
        from live_audio import AudioCapture
        capture=AudioCapture(session)
        capture.start(frame,health)
    # Initialize native numerical runtimes before starting pipe-reader threads.
    # On this Windows environment NumPy's extension initialization otherwise
    # stalls inside the loader while the input pipe is being read.
    send('health',session_id=session,health='runtime_loading')
    import numpy
    import torch
    commands=queue.Queue(maxsize=256)
    def read():
        try:
            for line in sys.stdin:
                if len(line)>2*1024*1024:break
                command=json.loads(line)
                commands.put(command)
        finally:commands.put(dict(cmd='finish'))
    try:
        if mode=='privacy':
            send('health',session_id=session,health='privacy_loading')
            from privacy import Metrika
            from live_privacy import StreamingPrivacy
            from coach_types import RawSegment
            started=time.monotonic()
            privacy=StreamingPrivacy(session,Metrika(Path(first['pii_home'])/'models/metrika',cpu_threads=2))
            threading.Thread(target=read,daemon=True).start()
            send('ready',session_id=session,kind=mode,seconds=time.monotonic()-started)
            last=time.monotonic()
            def output(segments):
                for segment in segments:send('safe_segment',session_id=session,segment=asdict(segment))
            while True:
                try:command=commands.get(timeout=0.25)
                except queue.Empty:
                    if privacy.pending and time.monotonic()-last>=6:
                        output(privacy.flush(final=False))
                    continue
                kind=command['cmd']
                if kind=='finish':output(privacy.flush(final=True));break
                if kind=='privacy':
                    output(privacy.push(RawSegment(**command['segment'])));last=time.monotonic()
                elif kind=='sanitize':
                    send('sanitized',session_id=session,identity=command['identity'],text=privacy.sanitize_text(command['text']))
            privacy.close()
        else:
            send('health',session_id=session,health='asr_loading')
            import numpy as np
            from live_audio import AudioCapture,LiveChunker,SpeechChunk
            from gigaam_asr import Recognizer
            from coach_types import RawSegment
            chunks=queue.Queue(maxsize=10);capture_done=threading.Event()
            def put_chunk(chunk):
                try:chunks.put_nowait(chunk)
                except queue.Full:health(dict(stage='gap',source=chunk.source))
            chunker=LiveChunker(session)
            def chunk_audio():
                try:
                    while not capture_done.is_set() or not frames.empty():
                        try:value=frames.get(timeout=.1)
                        except queue.Empty:continue
                        for chunk in chunker.push(value):put_chunk(chunk)
                    for chunk in chunker.flush():put_chunk(chunk)
                except Exception:health(dict(stage='gap',source='unknown'))
                finally:chunks.put(None)
            if capture:
                threading.Thread(target=chunk_audio,daemon=True).start()
            def control():
                while True:
                    command=commands.get()
                    if command['cmd']=='finish':
                        if capture:capture.stop();capture_done.set()
                        else:chunks.put(None)
                        return
                    if command['cmd']=='audio':
                        item=command['chunk'];item['pcm16']=base64.b64decode(item['pcm16'],validate=True)
                        if len(item['pcm16'])>20*16000*2:raise ValueError('Oversized PCM')
                        chunks.put(SpeechChunk(**item))
            recognizer=Recognizer(Path(first['asr_home'])/'models/gigaam','CPU',root)
            started=time.monotonic();recognizer.load()
            import torch
            torch.set_num_threads(4)
            threading.Thread(target=read,daemon=True).start()
            threading.Thread(target=control,daemon=True).start()
            send('ready',session_id=session,kind=mode,seconds=time.monotonic()-started)
            while True:
                chunk=chunks.get()
                if chunk is None:break
                data=np.frombuffer(chunk.pcm16,dtype='<i2').astype(np.float32)/32768
                started=time.monotonic()
                result=recognizer.generate(data,'ru')  # Per-chunk reset never reaches GUI.
                segment=segment_from_result(chunk,result)
                if segment:
                    send('raw_segment',session_id=session,segment=asdict(segment),seconds=time.monotonic()-started)
                send('health',session_id=session,health='backlog',chunks=chunks.qsize())
        send('stopped',session_id=session,kind=mode)
    except Exception as error:
        # Exception bodies can include raw input or local paths: never serialize them.
        send('health',session_id=session,health='worker_failed',kind=mode,error_type=type(error).__name__)
        raise SystemExit(2)


if __name__=='__main__':main()
