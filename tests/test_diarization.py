"""Word/voice alignment must retain the transcript even at uncertain boundaries."""
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SPEC = importlib.util.find_spec('diarization')
if SPEC:
    import diarization


class DiarizationTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(SPEC, 'Speaker alignment is not implemented')

    def test_native_arguments_avoid_the_unicode_install_root(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / 'Установка 测试'
            job = root / 'app' / 'job'
            job.mkdir(parents=True)
            home = root / 'diarization'
            original = home / diarization.CPU_RUNTIME
            original.parent.mkdir(parents=True)
            original.touch()
            utf8 = original.with_name(diarization.UTF8_EXECUTABLE)
            utf8.touch()

            def run(command, **kwargs):
                self.assertEqual(kwargs['cwd'], job)
                self.assertEqual(Path(command[0]), utf8)
                self.assertEqual(command[2], 'audio.wav')
                self.assertTrue(command[4].isascii())
                self.assertEqual((job / command[4]).resolve(), home / diarization.MODEL)
                self.assertEqual(command[-1], 'speaker-turns.json')
                (job / command[-1]).write_text('{"segments": []}', encoding='utf-8')
                return SimpleNamespace(returncode=0)

            with patch.object(diarization, 'check_installation'), patch.object(diarization.subprocess, 'run', run):
                self.assertEqual(diarization.diarize(job / 'audio.wav', home=home), [])

    def test_speaker_changes_split_words_and_keep_source_timestamps(self):
        words = [{'start': 300.0, 'end': 300.7, 'text': 'Добрый'},
                 {'start': 300.7, 'end': 301.0, 'text': 'день.'},
                 {'start': 301.2, 'end': 302.0, 'text': 'Здравствуйте.'}]
        turns = [{'start': 0, 'end': 1, 'speaker': 1},
                 {'start': 1.1, 'end': 2.1, 'speaker': 2}]
        actual = diarization.align_words(words, turns, offset=300, duration=3)
        self.assertEqual(actual, [
            {'start': 300.0, 'end': 301.0, 'text': 'Добрый день.', 'speaker': 1},
            {'start': 301.2, 'end': 302.0, 'text': 'Здравствуйте.', 'speaker': 2}])

    def test_simultaneous_voices_are_unknown_and_no_words_are_dropped(self):
        words = [{'start': 0, 'end': .4, 'text': 'Да,'},
                 {'start': .5, 'end': 1, 'text': 'согласен.'},
                 {'start': 2, 'end': 2, 'text': 'Спасибо.'},
                 {'start': 4, 'end': 4, 'text': 'Конец.'}]
        turns = [{'start': 0, 'end': 2.1, 'speaker': 1},
                 {'start': .5, 'end': 1.5, 'speaker': 2}]
        actual = diarization.align_words(words, turns, offset=0, duration=4)
        self.assertEqual([s['speaker'] for s in actual], [1, None, 1, None])
        self.assertEqual(' '.join(s['text'] for s in actual), 'Да, согласен. Спасибо. Конец.')
        self.assertTrue(all(0 <= s['start'] < s['end'] <= 4 for s in actual))

    def test_bounded_generic_ids_never_copy_names_or_private_metadata(self):
        words = [{'start': 0, 'end': 1, 'text': 'Речь.'}]
        for unsafe in ('Иван', 'Спикер Иван', True, 0, 9, 1.0, {'name': 'Иван'}):
            with self.subTest(unsafe=unsafe):
                actual = diarization.align_words(words,
                    [{'start': -10, 'end': 20, 'speaker': unsafe, 'private': 'secret'}],
                    offset=0, duration=1)
                self.assertEqual(actual, [{'start': 0, 'end': 1, 'text': 'Речь.', 'speaker': None}])

    def test_boundary_crossing_uses_midpoint_and_distant_gaps_stay_unknown(self):
        words = [{'start': .8, 'end': 1.4, 'text': 'Ответ.'},
                 {'start': 4, 'end': 5, 'text': 'Неясно.'}]
        turns = [{'start': 0, 'end': 1, 'speaker': 1},
                 {'start': 1, 'end': 2, 'speaker': 2}]
        actual = diarization.align_words(words, turns, offset=0, duration=5)
        self.assertEqual([s['speaker'] for s in actual], [2, None])

    def test_long_turn_is_split_into_readable_subtitles_without_loss(self):
        words = [{'start': i, 'end': i + 1, 'text': f'слово{i}'} for i in range(45)]
        actual = diarization.align_words(words, [{'start': 0, 'end': 45, 'speaker': 1}], 0, 45)
        self.assertGreater(len(actual), 1)
        self.assertTrue(all(s['end'] - s['start'] <= 15 for s in actual))
        self.assertEqual(' '.join(s['text'] for s in actual), ' '.join(f'слово{i}' for i in range(45)))


if __name__ == '__main__':
    unittest.main()
