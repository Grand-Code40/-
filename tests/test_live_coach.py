from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import tempfile
from coach_fixtures import scratch
import unittest
import time
from unittest.mock import patch
from coach_types import CoachConfig,SafeSegment
from live_coach import LiveCoach
from coach_backend import TransientBackendError


class ControllerTests(unittest.TestCase):
    def test_new_context_is_filtered_and_invalidates_old_revision(self):
        with scratch() as folder:
            coach=LiveCoach(SimpleNamespace(home=Path(folder)),None,lambda e:None)
            with patch.object(coach,'_launch'):coach.start(CoachConfig())
            coach.workers=SimpleNamespace(ready={'privacy'},sanitize_text=lambda text,cancel,**kw:text.replace('Иван','[ИМЯ_1]'))
            coach.update_context('Иван: интервью об SCADA')
            self.assertEqual(coach.config.safe_preparation,'[ИМЯ_1]: интервью об SCADA')
            self.assertEqual(coach.state.revision,1)
            persisted=''.join(p.read_text(encoding='utf-8') for p in Path(folder).rglob('*.json'))
            self.assertNotIn('Иван',persisted)
    def test_manual_revision_during_reply_is_discarded_without_invalid_retry(self):
        class Backend:
            last_usage={};calls=0
            def complete(self,request,cancel):
                self.calls+=1;coach.state.correct('p1','cost','partial','Уточняю вручную')
                return dict(current_problem_id='p1',problem_title='Проверка',facts=[],checklist_changes=[],hint=None,summary='')
        with scratch() as folder:
            events=[];backend=Backend();coach=LiveCoach(SimpleNamespace(home=Path(folder)),backend,events.append)
            with patch.object(coach,'_launch'):sid=coach.start(CoachConfig())
            coach.workers=SimpleNamespace(sanitize_text=lambda text,cancel:text)
            coach.budget.policy.interval=coach.budget.policy.refill=0;coach.started=time.monotonic()-40
            coach._worker_event(dict(stage='safe_segment',session_id=sid,segment=dict(session_id=sid,
                segment_id='1',source='unknown',start_ms=0,end_ms=1000,text='Нет.',privacy_revision=1)))
            for _ in range(3):coach.manual=True;coach.retry_at=0;coach._tick()
            self.assertEqual(backend.calls,3);self.assertFalse(coach.paused)
            self.assertFalse(any(e.get('health') in ('invalid_reply','retry_wait') for e in events))

    def test_one_retry_includes_new_safe_speech_without_resetting_retry_scope(self):
        class Backend:
            last_usage={};calls=0
            def complete(self,request,cancel):
                self.calls+=1
                if self.calls==1:raise TransientBackendError('timeout')
                return dict(current_problem_id='p1',problem_title='Проверка',facts=[],checklist_changes=[],hint=None,summary='')
        with scratch() as folder:
            backend=Backend();coach=LiveCoach(SimpleNamespace(home=Path(folder)),backend,lambda e:None)
            with patch.object(coach,'_launch'):sid=coach.start(CoachConfig())
            coach.workers=SimpleNamespace(sanitize_text=lambda text,cancel:text)
            coach.budget.policy.interval=coach.budget.policy.refill=0;coach.started=time.monotonic()-40
            for i in range(2):
                coach._worker_event(dict(stage='safe_segment',session_id=sid,segment=dict(session_id=sid,
                    segment_id=str(i),source='unknown',start_ms=0,end_ms=1000,text='Нет.',privacy_revision=1)))
                coach.manual=True;coach.retry_at=0;coach._tick()
            self.assertEqual(backend.calls,2);self.assertEqual(coach.pending,[])

    def test_user_pause_does_not_count_as_invalid_backend_retry(self):
        class Backend:
            last_usage={}
            calls=0
            def interrupt(self):pass
            def complete(self,request,cancel):
                self.calls+=1;coach.pause_analysis(True)
                raise TransientBackendError('Interrupted by owner')
        with scratch() as folder:
            backend=Backend();events=[];coach=LiveCoach(SimpleNamespace(home=Path(folder)),backend,events.append)
            with patch.object(coach,'_launch'):sid=coach.start(CoachConfig())
            coach.workers=SimpleNamespace(sanitize_text=lambda text,cancel:text)
            coach.started=time.monotonic()-40;coach.budget.policy.interval=coach.budget.policy.refill=0
            coach._worker_event(dict(stage='safe_segment',session_id=sid,segment=dict(session_id=sid,
                segment_id='1',source='unknown',start_ms=0,end_ms=1000,text='Нет.',privacy_revision=1)))
            for _ in range(3):
                coach.pause_analysis(False);coach.manual=True;coach.retry_at=0;coach._tick()
            self.assertEqual(backend.calls,3)
            self.assertFalse(any(e.get('health') in ('invalid_reply','retry_wait') for e in events))

    def test_short_safe_fragments_wait_for_local_tail_before_one_batch(self):
        class Backend:
            last_usage={}
            def __init__(self):self.calls=0
            def complete(self,request,cancel):
                self.calls+=1
                return dict(current_problem_id='p1',problem_title='Проверка',facts=[],checklist_changes=[],hint=None,summary='')
        with scratch() as folder:
            backend=Backend();coach=LiveCoach(SimpleNamespace(home=Path(folder)),backend,lambda e:None)
            with patch.object(coach,'_launch'):sid=coach.start(CoachConfig())
            coach.workers=SimpleNamespace(sanitize_text=lambda text,cancel:text)
            now=time.monotonic();coach.started=now-40
            for i in range(2):
                coach._worker_event(dict(stage='safe_segment',session_id=sid,segment=dict(session_id=sid,
                    segment_id=str(i),source='unknown',start_ms=39000,end_ms=40000,text='Нет.',privacy_revision=1)))
            coach._tick();self.assertEqual(backend.calls,0)
            with patch('live_coach.time.monotonic',return_value=now+9):coach._tick()
            self.assertEqual(backend.calls,1);self.assertEqual(coach.pending,[])

    def test_batch_latency_includes_oldest_consumed_reply(self):
        class Backend:
            last_usage={}
            def complete(self,request,cancel):
                return dict(current_problem_id='p1',problem_title='Проверка',facts=[],checklist_changes=[],hint=None,summary='')
        with scratch() as folder:
            coach=LiveCoach(SimpleNamespace(home=Path(folder)),Backend(),lambda e:None)
            with patch.object(coach,'_launch'):sid=coach.start(CoachConfig())
            coach.workers=SimpleNamespace(sanitize_text=lambda text,cancel:text)
            coach.started=time.monotonic()-40;coach.manual=True
            for i,end in enumerate((1000,20000)):
                coach._worker_event(dict(stage='safe_segment',session_id=sid,segment=dict(session_id=sid,
                    segment_id=str(i),source='unknown',start_ms=0,end_ms=end,text='Нет.',privacy_revision=1)))
            coach._tick()
            self.assertGreaterEqual(coach.metrics[0]['latency_s'],38.5)

    def test_invalid_profile_does_not_leave_active_session(self):
        with scratch() as folder:
            coach=LiveCoach(SimpleNamespace(home=Path(folder)),None,lambda e:None)
            with self.assertRaises(OSError):coach.start(CoachConfig(profile_id='missing'))
            self.assertFalse(coach.active)

    def test_invalid_reply_does_not_restart_same_batch_with_new_data(self):
        class InvalidBackend:
            last_usage={}
            def __init__(self):self.calls=0
            def complete(self,request,cancel):self.calls+=1;return {}
        with scratch() as folder:
            backend=InvalidBackend();coach=LiveCoach(SimpleNamespace(home=Path(folder)),backend,lambda e:None)
            with patch.object(coach,'_launch'):
                sid=coach.start(CoachConfig())
            coach.workers=SimpleNamespace(sanitize_text=lambda text,cancel:text)
            coach.budget.policy.interval=coach.budget.policy.refill=0
            coach.manual=True
            for i in range(3):
                coach._worker_event(dict(stage='safe_segment',session_id=sid,segment=dict(
                    session_id=sid,segment_id=str(i),source='unknown',start_ms=0,end_ms=1,text='Нет.',privacy_revision=1)))
                coach.manual=True;coach.retry_at=0;coach._tick()
            self.assertEqual(backend.calls,2);self.assertTrue(coach.paused)

    def test_worker_health_does_not_break_pipe_reader(self):
        with scratch() as folder:
            events=[];coach=LiveCoach(SimpleNamespace(home=Path(folder)),None,events.append)
            with patch.object(coach,'_launch'):
                sid=coach.start(CoachConfig())
                coach._worker_event(dict(stage='ready',session_id=sid,kind='asr',seconds=12))
            self.assertEqual(events[-1]['kind'],'asr')

    def test_new_start_clears_and_late_event_ignored(self):
        with scratch() as folder:
            settings=SimpleNamespace(home=Path(folder))
            coach=LiveCoach(settings,None,lambda e:None)
            with patch.object(coach,'_launch'):
                first=coach.start(CoachConfig())
                coach._worker_event(dict(stage='safe_segment',session_id=first,
                    segment=dict(session_id=first,segment_id='x',source='unknown',start_ms=0,end_ms=1,text='безопасно',privacy_revision=1)))
                self.assertEqual(len(coach.pending),1)
                coach.cancel.set();coach.active=False
                second=coach.start(CoachConfig())
                coach._worker_event(dict(stage='safe_segment',session_id=first,segment={}))
                self.assertEqual(len(coach.pending),0);self.assertNotEqual(first,second)

    def test_safe_backlog_is_bounded_and_gap_visible(self):
        with scratch() as folder:
            events=[];coach=LiveCoach(SimpleNamespace(home=Path(folder)),None,events.append)
            with patch.object(coach,'_launch'):
                sid=coach.start(CoachConfig());coach.max_backlog=100
                coach._worker_event(dict(stage='safe_segment',session_id=sid,segment=dict(
                    session_id=sid,segment_id='x',source='unknown',start_ms=0,end_ms=1,text='б'*100,privacy_revision=1)))
                self.assertTrue(coach.partial);self.assertTrue(coach.paused)
                self.assertLessEqual(coach.backlog_bytes,100)
                self.assertTrue(any(e.get('health')=='gap' for e in events))
