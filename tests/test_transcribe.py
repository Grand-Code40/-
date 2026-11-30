import importlib
import math
import os
from pathlib import Path
import tempfile
import unittest


class TranscriptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.app = importlib.import_module('transcribe')
        except ModuleNotFoundError:
            cls.app = None

    def setUp(self):
        self.assertIsNotNone(self.app, 'The transcription tool has not been implemented')

    def test_timestamp_rounding_carries_into_hours(self):
        self.assertEqual(self.app.timestamp(3599.9996), '01:00:00.000')
        self.assertEqual(self.app.timestamp(7261.125, srt=True), '02:01:01,125')

    def test_timestamp_rejects_invalid_values(self):
        for value in [-1, math.inf, math.nan]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.app.timestamp(value)

    def test_time_parser(self):
        for source, expected in [('300', 300), ('05:00', 300), ('1:02:03.5', 3723.5)]:
            self.assertEqual(self.app.parse_time(source), expected)
        for source in ['-1', 'nan', 'inf', '1:70', '1:60:00', 'abc']:
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.app.parse_time(source)

    def test_clip_timestamps_are_relative_to_source(self):
        chunks = [{'start': 0.5, 'end': 4.0, 'text': ' Привет, мир! '}]
        segments = self.app.normalize_chunks(chunks, offset=300, duration=60)
        self.assertEqual(segments, [{'start': 300.5, 'end': 304.0, 'text': 'Привет, мир!'}])

    def test_open_end_uses_next_start_then_audio_end(self):
        chunks = [{'start': 0, 'end': -1, 'text': 'Один'},
                  {'start': 2, 'end': -1, 'text': 'Два'}]
        segments = self.app.normalize_chunks(chunks, offset=10, duration=4)
        self.assertEqual([(s['start'], s['end']) for s in segments], [(10, 12), (12, 14)])

    def test_silence_and_blank_segments(self):
        self.assertEqual(self.app.normalize_chunks([], offset=0, duration=60), [])
        self.assertEqual(self.app.normalize_chunks([{'start': 0, 'end': 1, 'text': ' '}], 0, 1), [])

    def test_segments_never_extend_past_clip(self):
        result = self.app.normalize_chunks([{'start': 59, 'end': 65, 'text': 'Конец'}], 300, 60)
        self.assertEqual(result[0]['end'], 360)

    def test_word_timing_preserves_zero_duration_and_clamps_to_clip(self):
        from types import SimpleNamespace
        self.assertTrue(hasattr(self.app, 'normalize_words'), 'Word timing support is not implemented')
        words = [SimpleNamespace(start_ts=-.1, end_ts=.4, word=' Начало'),
                 SimpleNamespace(start_ts=.4, end_ts=.4, word=' тоже'),
                 SimpleNamespace(start_ts=59.8, end_ts=65, word='конец.')]
        actual = self.app.normalize_words(words, offset=300, duration=60)
        self.assertEqual(actual, [
            {'start': 300, 'end': 300.4, 'text': 'Начало'},
            {'start': 300.4, 'end': 300.4, 'text': 'тоже'},
            {'start': 359.8, 'end': 360, 'text': 'конец.'}])

    def test_ffmpeg_path_is_an_argument_not_shell_code(self):
        source = Path('D:/Видео/Тест & запись.mp4')
        target = Path('D:/temp/audio.wav')
        cmd = self.app.ffmpeg_command('ffmpeg.exe', source, target, start=300, duration=60, audio_track=1)
        self.assertEqual(cmd[cmd.index('-i') + 1], str(source))
        self.assertEqual(cmd[cmd.index('-t') + 1], '60')
        self.assertEqual(cmd[cmd.index('-map') + 1], '0:a:1')
        self.assertLess(cmd.index('-ss'), cmd.index('-i'))

    def test_ffmpeg_failure_does_not_look_like_silence(self):
        import subprocess
        from unittest.mock import patch
        with patch('transcribe.subprocess.run', return_value=subprocess.CompletedProcess([], 1, stderr='No audio stream')):
            with self.assertRaisesRegex(RuntimeError, 'No audio stream'):
                self.app.decode_audio('ffmpeg.exe', Path('missing.mp4'), Path('out.wav'), 0, None, 0)

    def test_results_do_not_overwrite_previous_runs(self):
        with tempfile.TemporaryDirectory() as root:
            first = self.app.create_run_dir(Path(root), Path('Разговор.mp4'))
            second = self.app.create_run_dir(Path(root), Path('Разговор.mp4'))
            self.assertNotEqual(first, second)
            self.assertTrue(first.is_dir() and second.is_dir())

    def test_exports_unicode_and_absolute_srt_timestamps(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            segments = [{'start': 300, 'end': 302.25, 'text': 'Привет, мир!'}]
            self.app.write_outputs(folder, segments, {'source': 'Разговор.mp4', 'status': 'complete'})
            txt = (folder / 'transcript.txt').read_text(encoding='utf-8-sig')
            srt = (folder / 'transcript.srt').read_text(encoding='utf-8-sig')
            self.assertIn('[00:05:00.000 --> 00:05:02.250] Привет, мир!', txt)
            self.assertIn('1\n00:05:00,000 --> 00:05:02,250\nПривет, мир!', srt)

    def test_empty_transcription_is_explicit(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            self.app.write_outputs(folder, [], {'status': 'complete'})
            self.assertIn('Речь не обнаружена', (folder / 'transcript.txt').read_text(encoding='utf-8-sig'))
            self.assertEqual((folder / 'transcript.srt').read_text(encoding='utf-8-sig'), '')


if __name__ == '__main__':
    unittest.main()
