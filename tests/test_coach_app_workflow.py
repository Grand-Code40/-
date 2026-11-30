from types import SimpleNamespace
import unittest
import threading
from unittest.mock import patch
import test_app_workflow as workflow


class CoachAppTests(unittest.TestCase):
    setUpClass=workflow.AppWorkflowTests.__dict__['setUpClass']
    setUp=workflow.AppWorkflowTests.setUp
    def tearDown(self):
        if self.ui.coach_overlay:self.ui.coach_overlay.close();self.ui.coach_overlay=None
        if self.ui.coach_window and hasattr(self.ui.coach_window,'close'):self.ui.coach_window.close()
        workflow.AppWorkflowTests.tearDown(self)

    def test_one_click_shows_overlay_and_context_before_recorder_confirmation(self):
        with patch('live_coach.LiveCoach._launch'):
            self.ui.record_button.invoke();self.ui.coach_button.invoke();self.root.update_idletasks()
            self.assertTrue(self.ui.coach_overlay.visible)
            self.assertTrue(self.ui.coach_window.window.winfo_exists())
            self.assertEqual(self.ui.state,'starting')
            self.assertFalse(self.ui.coach_overlay.health.get('recording'))
            session=self.ui.coach_session
            self.ui.poll()
            self.assertEqual(self.ui.state,'recording')
            self.assertTrue(self.ui.coach_overlay.health['recording'])
            self.ui.coach_window.hide()
            self.ui.show_coach();self.ui.poll()
            self.assertEqual(self.ui.coach_session,session)
            self.assertEqual(self.calls,['start'])

    def test_context_popup_does_not_gate_recording(self):
        with patch('live_coach.LiveCoach._launch'):
            self.ui.show_coach();self.ui.poll()
            self.ui.coach_window.hide()
            self.assertEqual(self.ui.state,'recording')
            self.assertTrue(self.ui.coach.active)
            self.assertEqual(self.ui.coach_window.context(),'')

    def test_new_agent_context_preserves_typed_notes_and_quick_answers(self):
        from coach_state import CoachState
        ui=self.ui.coach_ui();ui.show();snapshot=CoachState('s').snapshot()
        snapshot.update(stage='Разбираем перенос тегов',summary='Уже известен прошлый случай.',interpretation='Нужно уточнить затраты.',
                        questions=[dict(id='goal',question='Какова цель встречи?')])
        ui.render(dict(snapshot=snapshot));ui.answer_values['goal'][1].set('Понять затраты')
        ui.prep.insert('1.0','Ещё уточнение')
        snapshot['summary']='Появились новые сведения.';ui.render(dict(snapshot=snapshot))
        self.assertEqual(ui.answer_values['goal'][1].get(),'Понять затраты')
        self.assertEqual(ui.context(),'Ещё уточнение')
        self.assertIn('Нужно уточнить затраты.',ui.agent_view.get('1.0','end'))
        snapshot['hints']=[dict(problem_id='p2',question='Устаревший вопрос другой темы')]
        ui.render(dict(snapshot=snapshot))
        self.assertNotIn('Устаревший вопрос',ui.agent_view.get('1.0','end'))

    def test_model_and_limit_persist_from_settings(self):
        self.ui.show_settings()
        self.ui.coach_token_limit.set('250000');self.ui.coach_model.set('gpt-5.6-luna')
        self.assertTrue(self.ui.save_coach_settings())
        from preferences import load_settings
        self.assertEqual(load_settings(self.ui.preferences_path)['coach_session_tokens'],250000)
        self.ui.coach_token_limit.set('0');self.assertFalse(self.ui.save_coach_settings())
        self.assertEqual(load_settings(self.ui.preferences_path)['coach_session_tokens'],250000)

    def test_details_before_first_reply_have_no_fixed_items_or_correction_target(self):
        from coach_state import CoachState
        ui=self.ui.coach_ui();ui.snapshot=CoachState('s').snapshot();ui.show_details()
        self.assertEqual(tuple(ui.item['values']),())
        self.ui.coach=SimpleNamespace(active=True)
        ui.correct()
        self.assertIn('дождитесь',ui.status.get())

    def test_automatic_login_keeps_waiting_while_account_is_not_yet_present(self):
        from coach_backend import AuthRequired
        finished=threading.Event();reads=iter([{'account':None},{'account':{'type':'chatgpt'}}])
        class Transport:
            def __init__(self,*args):pass
            def connect(self,cancel):raise AuthRequired('login')
            def login(self,cancel):return {'authUrl':'https://auth.openai.com/'}
            def _rpc(self,*args,**kwargs):return next(reads)
            def close(self):finished.set()
            def interrupt(self):pass
        ui=self.ui.coach_ui();ui.cancel=SimpleNamespace(wait=lambda seconds:False,is_set=lambda:False,set=lambda:None)
        with patch('coach_window.CoachBackend',Transport):
            ui.connect();self.assertTrue(finished.wait(2))
        events=[]
        while not self.ui.events.empty():events.append(self.ui.events.get())
        self.assertTrue(any(e['stage']=='coach_connected' for e in events))

    def test_stop_during_start_finishes_only_owned_recording(self):
        with patch('live_coach.LiveCoach._launch'):
            self.ui.show_coach()
            self.ui.coach_window.overlay_action('stop')
            with patch.object(self.ui.coach,'stop',side_effect=lambda **kw:setattr(self.ui.coach,'active',False)):
                self.ui.poll()
            self.assertEqual(self.ui.state,'idle')
            self.assertEqual(self.calls,['start','stop','close'])

    def test_late_events_cannot_restore_old_window(self):
        seen=[]
        self.ui.coach_window=SimpleNamespace(render=seen.append)
        self.ui.coach_session='new';self.ui.coach=SimpleNamespace(generation=3)
        self.ui.coach_event(dict(stage='coach_snapshot',session_id='old',generation=1,snapshot={'old':True}))
        self.assertEqual(seen,[])

    def test_live_preview_updates_while_recording(self):
        self.ui.coach_session='s';self.ui.coach=SimpleNamespace(generation=1)
        self.ui.state='recording';self.ui.processing.begin(source='live')
        self.ui.coach_event(dict(stage='coach_text',session_id='s',generation=1,text='[ИМЯ_1] сообщил о задержке.'))
        self.assertIn('[ИМЯ_1]',self.ui.processing.text)
        self.assertTrue(self.ui.processing.anonymized)

    def test_recording_start_immediately_clears_old_overlay(self):
        calls=[];self.ui.coach_overlay=SimpleNamespace(close=lambda:calls.append('overlay_closed'))
        self.ui.processing.begin();self.ui.processing.update(dict(stage='text_preview',text='old',replace=True))
        self.ui.start_recording()
        self.assertEqual(calls,['overlay_closed']);self.assertEqual(self.ui.processing.text,'')

    def test_stop_releases_models_before_conversion(self):
        self.ui.record_button.invoke();self.ui.go.invoke();self.ui.poll()
        calls=self.calls
        def stop(drain):calls.append('live_stopped');self.ui.coach.active=False
        self.ui.coach=SimpleNamespace(active=True,stop=stop)
        with patch.object(self.ui,'start_conversion',side_effect=lambda:calls.append('conversion')):
            self.ui.finish_recording();self.ui.poll()
        self.assertLess(calls.index('live_stopped'),calls.index('conversion'))
