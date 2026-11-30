"""Local lifecycle, privacy gate, bounded incremental model loop and safe reports."""
from dataclasses import replace
import json
from pathlib import Path
import threading
import time
import uuid
from coach_backend import CoachBackend,AuthRequired,QuotaExceeded,TransientBackendError,InvalidReply
from coach_budget import shared_budget,BudgetPolicy
from coach_context import build_request,HintPolicy
from coach_knowledge import KnowledgeStore
from coach_state import CoachState
from coach_store import CoachStore
from coach_types import RawSegment,SafeSegment,SafeRequest,RequestKey,compact
from live_workers import LiveWorkers
from pipeline import Cancelled


class LiveCoach:
    def __init__(self,settings,backend,emit,budget_path=None):
        self.settings,self.backend,self.emit=settings,backend,emit
        self.budget_path=budget_path
        self.lock=threading.RLock();self.active=False;self.session_id=None;self.workers=None
        self.max_backlog=2*1024*1024;self.generation=0;self.thread=None

    def _event(self,event_kind,**data):
        self.emit(dict(stage='coach_'+event_kind,session_id=self.session_id,generation=self.generation,**data))

    def start(self,config,preparation='',capture=True):
        if self.active:raise RuntimeError('Уже идёт встреча.')
        with self.lock:
            self.session_id=uuid.uuid4().hex;self.generation+=1
            self.config=replace(config);self.cancel=threading.Event();self.stop_analysis=threading.Event()
            self.started=time.monotonic();self.active=False;self.paused=False;self.manual=False
            self.partial=False;self.disk_error=False;self.pending=[];self.backlog_bytes=0
            self.safe_received={};self.last_safe_at=self.started
            self.context_changed=False
            self.attempts={};self.retry_at=0;self.retry_ids=None;self.metrics=[];self.hints=HintPolicy()
            self.state=CoachState(self.session_id);self.state.generation=self.generation
            self.store=CoachStore(self.settings.home,self.session_id)
            self.knowledge=KnowledgeStore(self.settings.home/'coaching/library')
            self.rules=self.knowledge.profile(config.profile_id,config.profile_version)['rules']
            self.budget=shared_budget(self.budget_path or self.settings.home/'coaching/usage.json',BudgetPolicy(session_tokens=config.session_tokens))
            self.budget.policy.session_tokens=config.session_tokens
            self.budget.begin_session()
            self.active=True
            self._event('reset',snapshot=self.state.snapshot())
            try:self._launch(preparation,capture)
            except Exception:
                self.active=False;raise
            return self.session_id

    def _launch(self,preparation,capture):
        def run():
            try:
                if not self.workers or self.workers.closing:
                    self.workers=LiveWorkers(self.settings,self.session_id,
                        self.settings.home/'temp'/('coach-'+self.session_id),capture=capture)
                    self.workers.start(self._worker_event)
                self._event('health',health='warming',message='Прогреваю локальные модели…')
                if self.backend is None:self.backend=CoachBackend(self.config.model_id,timeout_s=self.config.timeout_s)
                self.backend.connect(self.cancel)
                self._event('health',health='connected',message='Агент подключён · '+self.config.model_id)
                deadline=time.monotonic()+150
                while 'privacy' not in self.workers.ready and not self.cancel.wait(.1):
                    if 'privacy' in getattr(self.workers,'failed',set()):raise RuntimeError('Локальный фильтр остановлен.')
                    if time.monotonic()>deadline:raise RuntimeError('Локальный фильтр не прогрелся.')
                if self.cancel.is_set():return
                if preparation.strip():
                    self.update_context(preparation)
                self._event('health',health='ready',message='Слушаю · анализ порциями, подсказки не чаще минуты')
                while not self.stop_analysis.wait(.2):
                    self._tick()
            except (AuthRequired,QuotaExceeded) as error:
                self.paused=True;self._event('health',health='auth_required' if isinstance(error,AuthRequired) else 'quota_exceeded',message=str(error))
                # Local workers keep recording/transcribing until explicitly stopped.
            except Cancelled:pass
            except Exception:
                self.partial=True;self.paused=True
                self._event('health',health='failed',message='Помощник недоступен. Запись продолжается; проверьте подключение и локальные модели.')
        self.thread=threading.Thread(target=run,daemon=True);self.thread.start()

    def _worker_event(self,event):
        if not self.active or event.get('session_id')!=self.session_id:return
        kind=event.get('stage')
        if kind=='raw_segment':
            if self.workers and not self.workers.closing:
                try:self.workers.submit_privacy(RawSegment(**event['segment']))
                except Exception:self.partial=True;self._event('health',health='gap',message='Фильтр отстаёт. Фрагмент не отправлен.')
        elif kind=='safe_segment':
            segment=SafeSegment(**event['segment'])
            with self.lock:
                try:self.store.append_safe(segment)
                except OSError:
                    self.disk_error=self.partial=self.paused=True
                    self._event('health',health='disk_error',message='Не удалось сохранить безопасный текст на D:. Анализ приостановлен.')
                    return
                size=len(segment.text.encode('utf-8'))
                if self.backlog_bytes+size>self.max_backlog:
                    self.partial=self.paused=True
                    self._event('health',health='gap',message='Очередь анализа переполнена. Полный текст будет восстановлен из записи.')
                    return
                self.pending.append(segment);self.backlog_bytes+=size;self.state.add_segments([segment])
                self.last_safe_at=time.monotonic();self.safe_received[segment.segment_id]=self.last_safe_at
                self._event('text',text=segment.text+'\n\n',anonymized=True,end_ms=segment.end_ms)
        elif kind in ('health','ready'):
            if event.get('health') in ('gap','worker_failed'):self.partial=True
            self._event('health',health=event.get('health','ready'),kind=event.get('kind'),seconds=event.get('seconds',0),
                chunks=event.get('chunks',0),message={'gap':'Источник звука пропал или очередь переполнена. Есть пропуск.',
                    'worker_failed':'Локальная модель остановилась. Запись продолжается.',
                    'capture_ready':'Живой звук подключён.', 'ready':'Локальная модель готова.'}.get(event.get('health',kind),''))

    def _sanitize_reply(self,reply):
        # Filter free text in the same session worker. Evidence quotes are checked
        # without modification; they refer to the original safe input exactly.
        import copy
        data=copy.deepcopy(reply)
        paths=[]
        for key in ('summary','problem_title','stage','update','interpretation'):
            if isinstance(data.get(key),str):paths.append((data,key))
        for group in ('facts','checklist_changes','checkpoints'):
            for item in data.get(group,[]):
                if not isinstance(item,dict):raise InvalidReply('Неверное свидетельство.')
                if item.get('quote') and self.workers.sanitize_text(item['quote'],self.cancel)!=item['quote']:
                    raise InvalidReply('Повторный фильтр изменил цитату. Ответ отклонён.')
                if isinstance(item.get('reason'),str):paths.append((item,'reason'))
                if isinstance(item.get('title'),str):paths.append((item,'title'))
        for item in data.get('questions',[]):
            if isinstance(item,dict) and isinstance(item.get('question'),str):paths.append((item,'question'))
        if isinstance(data.get('hint'),dict):
            for key in ('question','reason'):
                if isinstance(data['hint'].get(key),str):paths.append((data['hint'],key))
        # One local model call for all free text, preserving field boundaries.
        if paths:
            separator='\n|||FIELD|||\n'
            safe=self.workers.sanitize_text(separator.join(value[key] for value,key in paths),self.cancel)
            values=safe.split(separator)
            if len(values)!=len(paths):raise InvalidReply('Фильтр изменил границы ответа.')
            for (target,key),value in zip(paths,values):target[key]=value
        return data

    def _tick(self):
        with self.lock:
            if self.paused or not self.pending or self.cancel.is_set():return
            now=time.time()
            if now<self.retry_at:return
            if not self.manual and not self.context_changed and time.monotonic()-self.started<30:return
            if not self.manual and not self.context_changed:
                mono=time.monotonic()
                oldest=min(self.safe_received.values(),default=mono)
                oldest_speech_age=mono-self.started-min(s.end_ms for s in self.pending)/1000
                if mono-self.last_safe_at<8 and mono-oldest<15 and oldest_speech_age<30:
                    return  # Let the local privacy tail join the same meaningful batch.
            key=RequestKey(self.session_id,uuid.uuid4().hex,self.generation,self.state.revision)
            rules=self.knowledge.retrieve(self.config.profile_id,self.pending[-1].text,1900,self.config.profile_version)
            request=build_request(key,'coach',self.pending,self.state.snapshot(),rules,self.config)
            identity=request.segment_ids
            attempt_scope=self.retry_ids or identity
            if self.attempts.get(attempt_scope,0)>=2:
                self.paused=True;self._event('health',health='invalid_reply',message='Два ответа на один блок отклонены. Анализ приостановлен; запись продолжается.')
                return
            if not self.budget.reserve('coach',len(request.text)//2):
                self._event('usage',usage=self.budget.usage(),health='budget_wait');return
            self.attempts[attempt_scope]=self.attempts.get(attempt_scope,0)+1
            self.state.register(key,identity,set(request.rule_ids))
            self.context_changed=False
            manual=self.manual;self.manual=False
        dispatched=time.monotonic();accepted=False;failure_stage='backend'
        try:
            reply=self.backend.complete(request,self.cancel)
            failure_stage='privacy'
            reply=self._sanitize_reply(reply)
            failure_stage='evidence'
            with self.lock:
                if (self.cancel.is_set() or key.generation!=self.generation
                        or key.base_revision!=self.state.revision):return
                accepted=self.state.apply(key,reply)
                if not accepted:raise InvalidReply('Ответ не прошёл проверку фактов или ревизии.')
                consumed=set(identity);batch=[s for s in self.pending if s.segment_id in consumed]
                last=max(s.end_ms for s in batch)
                segment_latencies=[max(0,time.monotonic()-self.started-s.end_ms/1000) for s in batch]
                latency=max(segment_latencies)
                self.pending=[s for s in self.pending if s.segment_id not in consumed]
                self.safe_received={k:v for k,v in self.safe_received.items() if k not in consumed}
                self.backlog_bytes=sum(len(s.text.encode('utf-8')) for s in self.pending)
                self.state.forget_consumed({s.segment_id for s in self.pending})
                self.attempts.pop(attempt_scope,None);self.retry_at=0;self.retry_ids=None
                current=self.state.data['current_problem_id'];hint=reply.get('hint')
                fresh=not self.pending and latency<60
                show_hint=fresh and self.hints.accept(hint,time.monotonic(),current,manual)
                snapshot=self.state.snapshot();self.store.save_snapshot(snapshot)
                self.metrics.append(dict(end_ms=last,dispatch=dispatched-self.started,
                    valid=time.monotonic()-self.started,latency_s=latency,segment_latencies_s=segment_latencies,
                    sources=sorted({s.source for s in batch}),
                    request_chars=request.context_chars,hint=bool(show_hint)))
                self._event('snapshot',snapshot=snapshot,hint=hint if show_hint else None,latency_s=latency)
        except (AuthRequired,QuotaExceeded) as error:
            self.paused=True;self._event('health',health='auth_required' if isinstance(error,AuthRequired) else 'quota_exceeded',message=str(error))
        except Cancelled:pass
        except (TransientBackendError,InvalidReply) as error:
            if (key.generation!=self.generation or self.cancel.is_set()
                    or key.base_revision!=self.state.revision):return
            self.retry_at=time.time()+60;self.retry_ids=attempt_scope
            self._event('health',health='retry_wait',failure_stage=failure_stage,error_type=type(error).__name__,
                message='Анализ не принят. Один повтор не раньше чем через минуту; запись продолжается.')
        except OSError:
            self.disk_error=self.partial=self.paused=True
            self._event('health',health='disk_error',message='Ошибка сохранения на D:. Анализ приостановлен.')
        finally:
            if key.session_id==self.session_id and (key.generation!=self.generation
                    or (not accepted and key.base_revision!=self.state.revision)):
                with self.lock:
                    count=self.attempts.get(attempt_scope,0)-1
                    if count>0:self.attempts[attempt_scope]=count
                    else:self.attempts.pop(attempt_scope,None)
                    self.state.requests.pop(key.request_id,None)
            usage=getattr(self.backend,'last_usage',{})
            self.budget.record_usage(usage.get('inputTokens'),usage.get('outputTokens'),estimate=len(request.text)//2+600)
            self._event('usage',usage=self.budget.usage())

    def pause_analysis(self,paused):
        with self.lock:
            self.paused=bool(paused)
            if self.paused:
                self.generation+=1;self.state.generation=self.generation
                if self.backend:self.backend.interrupt()
            if not self.paused:self.retry_at=0
        self._event('health',health='paused' if paused else 'ready',message='Анализ на паузе' if paused else 'Анализ продолжен')

    def request_hint(self):
        self.manual=True

    def resume_connection(self):
        if not self.active:return
        self.stop_analysis.set();self.cancel.set()
        if self.backend:self.backend.interrupt()
        if self.thread:self.thread.join(timeout=5)
        if self.thread and self.thread.is_alive():raise RuntimeError('Дождитесь отмены текущего запроса.')
        if self.backend:self.backend.close()
        self.generation+=1;self.state.generation=self.generation
        self.cancel=threading.Event();self.stop_analysis=threading.Event();self.paused=False
        self._launch('',False)

    def correct_item(self,problem_id,item_id,status,reason):
        if not self.workers:raise RuntimeError('Сначала начните встречу.')
        safe=self.workers.sanitize_text(reason,self.cancel)
        with self.lock:
            self.state.correct(problem_id,item_id,status,safe)
            self.store.save_snapshot(self.state.snapshot())
            self._event('snapshot',snapshot=self.state.snapshot(),hint=None)

    def update_context(self,text,answers=None):
        import textwrap
        answers=answers or []
        if len(text)>4000 or len(answers)>2 or any(not isinstance(a.get('answer'),str) or len(a['answer'])>1000 for a in answers):
            raise ValueError('Дополнение до 4000 знаков, ответы — до 1000 знаков каждый.')
        raw='\n'.join([text]+[f'Уточнение помощника: {a["question"]}\nОтвет владельца: {a["answer"]}' for a in answers]).strip()
        if not raw:return
        deadline=time.monotonic()+150
        while self.active and (not self.workers or 'privacy' not in self.workers.ready):
            if self.workers and 'privacy' in getattr(self.workers,'failed',set()):raise RuntimeError('Локальный фильтр остановлен.')
            if self.cancel.wait(.1):return
            if time.monotonic()>deadline:raise RuntimeError('Локальный фильтр ещё не готов.')
        if not self.active:return
        safe=self.workers.sanitize_text(raw,self.cancel,timeout=150)
        with self.lock:
            if not self.active or self.cancel.is_set():return
            if not self.config.safe_preparation:self.config.safe_preparation=safe[:900]
            self.state.data['goals']=self.config.safe_preparation
            self.state.data['owner_notes']=(self.state.data['owner_notes']+[safe])[-8:]
            known=self.state.data['answered_question_ids']
            self.state.data['answered_question_ids']=list(dict.fromkeys(known+[a['id'] for a in answers]))[-40:]
            self.state.revision+=1
            now=round((time.monotonic()-self.started)*1000);identity=uuid.uuid4().hex[:12]
            for index,part in enumerate(textwrap.wrap(safe,width=650,replace_whitespace=False,drop_whitespace=False,break_long_words=False,break_on_hyphens=False)):
                segment=SafeSegment(self.session_id,f'owner-{identity}-{index}','owner',now,now,part,1)
                from dataclasses import asdict
                self._worker_event(dict(stage='safe_segment',session_id=self.session_id,segment=asdict(segment)))
            self.context_changed=True
            self.store.save_snapshot(self.state.snapshot())
            self._event('snapshot',snapshot=self.state.snapshot(),hint=None)

    def stop(self,drain=True):
        if not self.active:return None
        self.stop_analysis.set();self.cancel.set();self.generation+=1;self.state.generation=self.generation
        if self.backend:self.backend.interrupt()
        if self.thread:self.thread.join(timeout=3)
        try:
            try:
                if self.workers and drain:
                    self.workers.finish_input()
                    if not self.workers.stopped.wait(45):self.partial=True
            finally:
                try:
                    if self.workers:self.workers.close()
                finally:
                    if self.backend:self.backend.close()
            with self.lock:
                status='complete' if not self.partial and not self.pending and not self.disk_error else 'partial'
                result=self.store.finish(self.state.snapshot(),status,self.budget.usage())
                self._event('stopped',folder=str(result),health=status)
                return result
        finally:
            self.active=False
            import shutil
            temp=self.settings.home/'temp'/('coach-'+self.session_id)
            if temp.is_dir():shutil.rmtree(temp,ignore_errors=True)
