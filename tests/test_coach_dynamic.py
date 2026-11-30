from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from coach_fixtures import scratch
from coach_state import CoachState
from coach_types import SafeSegment,RequestKey,CoachConfig
from live_coach import LiveCoach


class DynamicTests(unittest.TestCase):
    def setUp(self):
        self.state=CoachState('s');self.key=RequestKey('s','r',1,0)
        self.state.add_segments([SafeSegment('s','a','loopback',0,1000,'Вчера потратили три часа на перенос тегов.',1)])
        self.state.register(self.key,['a'],{'past','cost'})

    def reply(self,**changes):
        value=dict(current_problem_id='p1',problem_title='Перенос тегов',stage='Разбираем последний случай',
            summary='Вчера переносили теги три часа.',update='Установлены затраты на перенос.',
            interpretation='Известны затраты, но значимость ещё не установлена.',
            checkpoints=[dict(id='transfer-time',title='Измерить затраты переноса тегов',status='evidence',
                action='upsert',segment_ids=['a'],quote='потратили три часа',reason='Названо время.',rule_id='cost')],
            questions=[dict(id='meeting-goal',question='Что важнее выяснить на этой встрече?')],hint=None)
        value.update(changes);return value

    def test_agent_creates_specific_checkpoint_and_visible_context(self):
        self.assertTrue(self.state.apply(self.key,self.reply()))
        s=self.state.snapshot();point=s['problems']['p1']['checkpoints']['transfer-time']
        self.assertEqual(point['title'],'Измерить затраты переноса тегов')
        self.assertEqual(point['status'],'evidence');self.assertEqual(s['stage'],'Разбираем последний случай')
        self.assertEqual(s['updates'][-1]['text'],'Установлены затраты на перенос.')

    def test_unknown_initial_checkpoint_needs_no_invented_evidence(self):
        point=self.reply()['checkpoints'][0];point.update(status='unknown',quote='',segment_ids=[])
        self.assertTrue(self.state.apply(self.key,self.reply(checkpoints=[point])))

    def test_untraceable_confirmation_or_rule_rejected_atomically(self):
        for fields in ({'quote':'Потратили миллион'},{'rule_id':'invented'}):
            point=self.reply()['checkpoints'][0];point.update(fields);before=self.state.snapshot()
            self.assertFalse(self.state.apply(self.key,self.reply(checkpoints=[point])))
            self.assertEqual(self.state.snapshot(),before)

    def test_retired_checkpoint_keeps_evidence_and_manual_correction(self):
        self.assertTrue(self.state.apply(self.key,self.reply()))
        self.state.correct('p1','transfer-time','partial','Уточнить измерение')
        key=RequestKey('s','next',1,self.state.revision);self.state.register(key,['a'],{'cost'})
        point=self.reply()['checkpoints'][0];point.update(action='retire')
        self.assertTrue(self.state.apply(key,self.reply(checkpoints=[point])))
        point=self.state.snapshot()['problems']['p1']['checkpoints']['transfer-time']
        self.assertEqual(point['status'],'partial');self.assertFalse(point['retired'])

    def test_retiring_a_point_archives_its_evidence_instead_of_deleting(self):
        self.assertTrue(self.state.apply(self.key,self.reply()))
        key=RequestKey('s','next',1,self.state.revision);self.state.register(key,['a'],{'cost'})
        point=self.reply()['checkpoints'][0];point.update(action='retire',quote='',segment_ids=[],status='unknown',reason='Изменился фокус')
        self.assertTrue(self.state.apply(key,self.reply(checkpoints=[point])))
        archived=self.state.snapshot()['problems']['p1']['checkpoints']['transfer-time']
        self.assertTrue(archived['retired']);self.assertEqual(archived['evidence'][0]['quote'],'потратили три часа')

    def test_new_topic_can_archive_an_old_topic_without_moving_its_facts(self):
        self.assertTrue(self.state.apply(self.key,self.reply()))
        key=RequestKey('s','next',1,self.state.revision);self.state.register(key,['a'],{'cost'})
        point=self.reply()['checkpoints'][0];point.update(problem_id='p1',action='retire',quote='',segment_ids=[],status='unknown',reason='Другая тема')
        self.assertTrue(self.state.apply(key,self.reply(current_problem_id='p2',problem_title='Согласование',checkpoints=[point])))
        state=self.state.snapshot();self.assertTrue(state['problems']['p1']['checkpoints']['transfer-time']['retired'])
        self.assertEqual(state['problems']['p2']['facts'],[])

    def test_owner_answers_append_safe_context_and_trigger_analysis_without_audio(self):
        with scratch() as folder:
            events=[];coach=LiveCoach(SimpleNamespace(home=Path(folder)),None,events.append)
            with patch.object(coach,'_launch'):sid=coach.start(CoachConfig())
            coach.workers=SimpleNamespace(ready={'privacy'},sanitize_text=lambda text,cancel,**kw:text.replace('Иван','[ИМЯ_1]'))
            coach.update_context('Разговор с Иван',answers=[dict(id='goal',question='Зачем встреча?',answer='Понять затраты')])
            self.assertTrue(coach.pending);self.assertEqual(coach.pending[0].source,'owner')
            self.assertNotIn('Иван',coach.pending[0].text)
            self.assertIn('goal',coach.state.snapshot()['answered_question_ids'])
            self.assertTrue(coach.context_changed)
