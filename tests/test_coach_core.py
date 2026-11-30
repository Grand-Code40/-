"""Safety and scheduling contracts for the live meeting assistant."""
import json
from pathlib import Path
import tempfile
from coach_fixtures import scratch
import threading
import unittest

from coach_types import RawSegment, SafeSegment, RequestKey, CoachConfig,reply_schema
from coach_state import CoachState
from coach_context import build_request, HintPolicy
from coach_budget import RequestBudget, BudgetPolicy, shared_budget


def segment(text='Вчера потратили три часа на перенос тегов.', sid='s1'):
    return SafeSegment('meeting', sid, 'unknown', 0, 5000, text, 1)


class CoachContracts(unittest.TestCase):
    def test_model_schema_disallows_quotes_concatenated_from_separate_fragments(self):
        shape=reply_schema('coach',('past',))['properties']['checkpoints']['items']
        self.assertEqual(shape['properties']['segment_ids']['maxItems'],1)

    def test_preparation_and_coach_share_inflight_reservation(self):
        with scratch() as folder:
            path=Path(folder)/'ledger.json'
            first=shared_budget(path);second=shared_budget(path)
            self.assertTrue(first.reserve('prepare',100))
            self.assertFalse(second.reserve('coach',100))
            first.record_usage(10,2)

    def setUp(self):
        self.state = CoachState('meeting')
        self.state.add_segments([segment()])
        self.key = RequestKey('meeting', 'r1', 1, 0)
        self.state.register(self.key, ['s1'], {'past'})

    def reply(self, **values):
        result = dict(current_problem_id='p1', problem_title='Перенос тегов', facts=[],
                      checklist_changes=[], hint=None, summary='')
        result.update(values)
        return result

    def test_unknown_quote_rejected_atomically(self):
        before = self.state.snapshot()
        self.assertFalse(self.state.apply(self.key, self.reply(facts=[dict(problem_id='p1',
            item_id='cost', segment_ids=['s1'], quote='Сто тысяч рублей', status='evidence')])))
        self.assertEqual(self.state.snapshot(), before)

    def test_question_does_not_complete_item(self):
        self.state.add_segments([segment('Сколько времени это занимает?', 'q')])
        self.state.register(self.key, ['q'], {'past'})
        self.assertFalse(self.state.apply(self.key, self.reply(checklist_changes=[dict(
            problem_id='p1', item_id='cost', segment_ids=['q'], quote='Сколько времени это занимает?',
            status='evidence', reason='')])) )

    def test_evidence_and_duplicate_reply(self):
        change = dict(problem_id='p1', item_id='cost', segment_ids=['s1'],
                      quote='потратили три часа', status='evidence', reason='')
        self.assertTrue(self.state.apply(self.key, self.reply(checklist_changes=[change])))
        self.assertEqual(self.state.snapshot()['problems']['p1']['items']['cost']['status'], 'evidence')
        self.assertFalse(self.state.apply(self.key, self.reply()))

    def test_manual_edit_survives_late_reply(self):
        self.state.correct('p1', 'cost', 'partial', 'Уточнить измерение')
        before = self.state.snapshot()
        self.assertFalse(self.state.apply(self.key, self.reply()))
        self.assertEqual(self.state.snapshot(), before)

    def test_old_generation_and_unknown_rule_rejected(self):
        self.state.generation += 1
        self.assertFalse(self.state.apply(self.key, self.reply()))
        self.state.generation = 1
        self.assertFalse(self.state.apply(self.key, self.reply(hint=dict(problem_id='p1',
            rule_id='invented', question='Что произошло?', reason=''))))

    def test_not_applicable_requires_reason(self):
        with self.assertRaises(ValueError):
            self.state.correct('p1', 'next', 'na', '')

    def test_short_negative_and_repeated_text_keep_ids(self):
        items = [segment('Нет.', 'a'), segment('Нет.', 'b')]
        request = build_request(self.key, 'coach', items, self.state.snapshot(), [], CoachConfig())
        self.assertEqual(request.segment_ids, ('a', 'b'))
        self.assertIn('Нет.', request.text)

    def test_raw_segment_cannot_cross_request_boundary(self):
        raw = RawSegment('meeting', 'x', 'mic', 0, 1, 'Иван')
        with self.assertRaises(TypeError):
            build_request(self.key, 'coach', [raw], {}, [], CoachConfig())

    def test_context_limit_preserves_unconsumed_ids(self):
        items = [segment('Длинный текст. ' * 50, f's{i}') for i in range(40)]
        request = build_request(self.key, 'coach', items, self.state.snapshot(), [], CoachConfig())
        self.assertLessEqual(len(request.text), 8000)
        self.assertLessEqual(request.context_chars,8000)
        self.assertGreater(len(request.segment_ids), 0)
        self.assertLess(len(request.segment_ids), 40)
        self.assertEqual(request.segment_ids, tuple(s.segment_id for s in items[:len(request.segment_ids)]))

    def test_long_bounded_summary_and_hint_history_leave_room_for_new_speech(self):
        snapshot=self.state.snapshot();snapshot['summary']='Сводка. '*200
        snapshot['hints']=[dict(question='Уточните последний случай и последствия. '*9) for _ in range(5)]
        snapshot['problems']={f'p{i}':dict(title='Отдельная инженерная проблема. '*3,items={}) for i in range(30)}
        snapshot['current_problem_id']='p0'
        rules=[dict(id=str(i),instruction='Правило о фактах. '*20) for i in range(5)]
        request=build_request(self.key,'coach',[segment('Вчера потратили три часа. '*15)],snapshot,rules,CoachConfig())
        self.assertEqual(request.segment_ids,('s1',));self.assertLessEqual(request.context_chars,8000)

    def test_budget_silence_inflight_hour_and_reconnect(self):
        with scratch() as folder:
            now = [0.0]
            path = Path(folder)/'ledger.json'
            budget = RequestBudget(BudgetPolicy(hourly_calls=3), lambda:now[0], path)
            self.assertEqual(budget.usage()['calls'], 0)
            self.assertTrue(budget.reserve('coach', 100))
            self.assertFalse(budget.reserve('coach', 100))
            budget.record_usage(100, 20)
            now[0] = 40
            self.assertTrue(budget.reserve('rules', 100))
            budget.record_usage(100, 20)
            now[0] = 80
            self.assertTrue(budget.reserve('prepare', 100))
            budget.record_usage(100, 20)
            now[0] = 120
            again = RequestBudget(BudgetPolicy(hourly_calls=3), lambda:now[0], path)
            self.assertFalse(again.reserve('coach', 100))
            self.assertEqual(again.usage()['input_tokens'], 300)

    def test_hint_frequency_and_dedup(self):
        policy = HintPolicy()
        hint = dict(problem_id='p1', rule_id='past', question='Как это было в последний раз?')
        self.assertTrue(policy.accept(hint, 0, 'p1'))
        self.assertFalse(policy.accept(hint, 80, 'p1'))
        hint['question'] = 'Что пробовали сделать?'
        self.assertFalse(policy.accept(hint, 30, 'p1'))
        self.assertTrue(policy.accept(hint, 80, 'p1'))

    def test_near_verbatim_real_hint_is_suppressed(self):
        policy=HintPolicy()
        first=dict(problem_id='p1',question='Как вы тогда справились с этой задачей и что пробовали до ручного переноса?')
        repeated=dict(problem_id='p1',question='Как вы справились тогда и что пробовали до ручного переноса?')
        self.assertTrue(policy.accept(first,0,'p1'))
        self.assertFalse(policy.accept(repeated,120,'p1'))

    def test_same_question_for_a_different_problem_is_useful(self):
        policy=HintPolicy();hint=dict(problem_id='p1',question='Как часто это происходит?')
        self.assertTrue(policy.accept(hint,0,'p1'))
        self.assertTrue(policy.accept({**hint,'problem_id':'p2'},120,'p2'))

    def test_time_and_money_questions_are_distinct(self):
        policy=HintPolicy()
        self.assertTrue(policy.accept(dict(problem_id='p1',question='Сколько потратили времени на ручной перенос?'),0,'p1'))
        self.assertTrue(policy.accept(dict(problem_id='p1',question='Сколько потратили денег на ручной перенос?'),120,'p1'))
