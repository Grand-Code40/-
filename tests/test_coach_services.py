import unittest
from coach_services import validate_preparation


class PreparationTests(unittest.TestCase):
    def test_real_observed_placeholder_reply_is_not_preparation(self):
        with self.assertRaises(ValueError):
            validate_preparation(dict(role='string',goal='string',priorities=['string']))

    def test_domain_specific_preparation_is_accepted(self):
        value=dict(role='Интервьюер инженеров SCADA',goal='Узнать, как в последний раз переносили теги.',
                   priorities=['Уточнить затраты времени и последствия ошибки.'])
        self.assertEqual(validate_preparation(value),value)

    def test_empty_priorities_and_non_text_goal_rejected(self):
        for value in [dict(role='Интервьюер',goal='Выяснить реальный случай',priorities=[]),
                      dict(role='Интервьюер',goal=5,priorities=['Уточнить затраты времени'])]:
            with self.assertRaises(ValueError):validate_preparation(value)
