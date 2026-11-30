"""Speech retention and original-time mapping, without an ASR model or GPU."""
import importlib
import io
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np


class SpeechActivityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.vad = importlib.import_module('speech_activity')
        except ModuleNotFoundError:
            cls.vad = None

    def setUp(self):
        self.assertIsNotNone(self.vad, 'Speech activity filtering has not been implemented')

    def intervals(self, probabilities, samples=None):
        return self.vad.speech_intervals_from_probabilities(
            probabilities, len(probabilities) * 512 if samples is None else samples)

    def test_silence_and_isolated_noise_spike_do_not_reach_whisper(self):
        self.assertEqual(self.intervals([0.0] * 80), [])
        self.assertEqual(self.intervals([0.01] * 20 + [0.99] + [0.01] * 30), [])

    def test_ninety_six_millisecond_reply_is_kept_with_boundary_padding(self):
        actual = self.intervals([0.01] * 20 + [0.95] * 3 + [0.01] * 30)
        self.assertEqual(actual, [{'start': 3840, 'end': 18176}])

    def test_hysteresis_keeps_soft_continuation_without_new_onset(self):
        probabilities = [0.01] * 20 + [0.90] * 3 + [0.34] * 10 + [0.01] * 30
        self.assertEqual(self.intervals(probabilities), [{'start': 3840, 'end': 23296}])
        self.assertEqual(self.intervals([0.34] * 40), [])

    def test_nearby_replies_merge_but_long_silence_remains_a_gap(self):
        short_gap = [0.0] * 20 + [0.9] * 4 + [0.0] * 20 + [0.9] * 4 + [0.0] * 30
        self.assertEqual(self.intervals(short_gap), [{'start': 3840, 'end': 30976}])
        long_gap = [0.0] * 20 + [0.9] * 4 + [0.0] * 60 + [0.9] * 4 + [0.0] * 30
        self.assertEqual(self.intervals(long_gap), [
            {'start': 3840, 'end': 18688}, {'start': 36608, 'end': 51456}])

    def test_padding_stays_within_audio_including_partial_final_frame(self):
        self.assertEqual(self.intervals([0.9] * 4, samples=1601), [{'start': 0, 'end': 1601}])
        self.assertEqual(self.intervals([], samples=0), [])

    def test_invalid_probabilities_cannot_silently_drop_the_audio(self):
        for bad in [math.nan, math.inf, -0.01, 1.01]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.intervals([bad])
        with self.assertRaises(ValueError):
            self.intervals([0.9], samples=1024)

    def test_compaction_removes_only_excluded_samples_in_chronological_order(self):
        source = np.arange(100, dtype=np.float32)
        compact, timeline = self.vad.compact_speech(
            source, [{'start': 10, 'end': 20}, {'start': 60, 'end': 80}], sample_rate=10)
        np.testing.assert_array_equal(compact, np.r_[10:20, 60:80])
        self.assertEqual(compact.dtype, np.float32)
        self.assertEqual(timeline.compact_duration, 3.0)
        self.assertEqual(timeline.original_duration, 10.0)

    def test_mapping_restores_words_after_removed_pause_and_crop_offset(self):
        _, timeline = self.vad.compact_speech(np.zeros(100, dtype=np.float32),
            [{'start': 10, 'end': 20}, {'start': 60, 'end': 80}], sample_rate=10)
        chunks = [{'start': 0.2, 'end': 0.8, 'text': 'Да', 'speaker': 'A'},
                  {'start': 1.2, 'end': 1.9, 'text': 'Продолжим', 'speaker': 'B'}]
        mapped = timeline.restore_chunks(chunks, offset=300.0)
        self.assertEqual(mapped, [
            {'start': 301.2, 'end': 301.8, 'text': 'Да', 'speaker': 'A'},
            {'start': 306.2, 'end': 306.9, 'text': 'Продолжим', 'speaker': 'B'}])
        self.assertEqual(chunks[1]['start'], 1.2)

    def test_exact_join_uses_later_start_and_earlier_end(self):
        _, timeline = self.vad.compact_speech(np.zeros(100, dtype=np.float32),
            [{'start': 10, 'end': 20}, {'start': 60, 'end': 80}], sample_rate=10)
        mapped = timeline.restore_chunks([
            {'start': 0, 'end': 1.0, 'text': 'До'},
            {'start': 1.0, 'end': 2.0, 'text': 'После'},
            {'start': 1.0, 'end': 1.0, 'text': 'Метка'}])
        self.assertEqual(mapped, [
            {'start': 1.0, 'end': 2.0, 'text': 'До'},
            {'start': 6.0, 'end': 7.0, 'text': 'После'},
            {'start': 6.0, 'end': 6.0, 'text': 'Метка'}])

    def test_binary_rounding_cannot_move_a_word_across_a_removed_gap(self):
        _, timeline = self.vad.compact_speech(np.zeros(500000, dtype=np.float32),
            [{'start': 16000, 'end': 272256}, {'start': 400000, 'end': 480000}])
        # 16.016 * 16000 is 256255.99999999997 in binary floating point.
        self.assertEqual(timeline.restore_timestamp(16.016), 25.0)
        self.assertAlmostEqual(timeline.restore_timestamp(16.016, end=True), 17.016)

    def test_mapping_clamps_model_overshoot_without_moving_before_clip(self):
        _, timeline = self.vad.compact_speech(np.zeros(100, dtype=np.float32),
            [{'start': 10, 'end': 20}, {'start': 60, 'end': 80}], sample_rate=10)
        self.assertEqual(timeline.restore_chunks([
            {'start': -0.2, 'end': 100, 'text': 'Фраза'}], offset=30),
            [{'start': 31.0, 'end': 38.0, 'text': 'Фраза'}])
        with self.assertRaises(ValueError):
            timeline.restore_chunks([{'start': math.nan, 'end': 1, 'text': 'Ошибка'}])

    def test_empty_speech_produces_empty_audio_and_empty_mapping(self):
        compact, timeline = self.vad.compact_speech(np.ones(16000, dtype=np.float32), [])
        self.assertEqual(len(compact), 0)
        self.assertEqual(timeline.restore_chunks([]), [])
        with self.assertRaises(ValueError):
            timeline.restore_chunks([{'start': 0, 'end': 1, 'text': 'Невозможная речь'}])

    def test_invalid_intervals_are_rejected_instead_of_reordering_or_duplicating_speech(self):
        source = np.zeros(100, dtype=np.float32)
        cases = [[{'start': -1, 'end': 20}], [{'start': 10, 'end': 101}],
                 [{'start': 20, 'end': 20}], [{'start': 1.5, 'end': 20}],
                 [{'start': 40, 'end': 60}, {'start': 20, 'end': 30}],
                 [{'start': 10, 'end': 40}, {'start': 30, 'end': 60}]]
        for intervals in cases:
            with self.subTest(intervals=intervals), self.assertRaises(ValueError):
                self.vad.compact_speech(source, intervals)

    def test_detector_rejects_stereo_wrong_rate_and_nonfinite_samples(self):
        for source, rate in [(np.zeros((2, 512), np.float32), 16000),
                             (np.zeros(512, np.float32), 8000),
                             (np.array([math.nan], np.float32), 16000)]:
            with self.subTest(shape=source.shape, rate=rate), self.assertRaises(ValueError):
                self.vad.detect_speech(source, sample_rate=rate)

    def test_missing_and_corrupt_models_fail_with_setup_guidance(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / 'model.onnx'
            with self.assertRaisesRegex(RuntimeError, 'setup_vad'):
                self.vad.detect_speech(np.zeros(512, np.float32), model_path=model)
            model.write_bytes(b'corrupt model')
            with self.assertRaisesRegex(RuntimeError, 'setup_vad'):
                self.vad.detect_speech(np.zeros(512, np.float32), model_path=model)

    def test_detector_emits_bounded_counters_without_audio_or_text(self):
        # Neural inference is external; the real framing/segmentation/event path runs here.
        events = []
        audio = np.full(21 * 512 + 100, 0.00001, dtype=np.float32)
        probabilities = [0.0] * 5 + [0.9] * 4 + [0.0] * 13
        with patch.object(self.vad, '_create_infer_request', return_value='controlled request'), \
             patch.object(self.vad, '_infer_probabilities', return_value=iter(probabilities)):
            intervals = self.vad.detect_speech(audio, emit=lambda **event: events.append(event))
        self.assertEqual(intervals, [{'start': 0, 'end': 10852}])
        self.assertEqual(events[0]['stage'], 'speech_filtering')
        self.assertEqual(events[-1]['state'], 'complete')
        self.assertEqual(events[-1]['processed_samples'], len(audio))
        self.assertEqual(events[-1]['speech_intervals'], 1)
        self.assertTrue(events)
        for event in events:
            self.assertTrue(set(event).isdisjoint({'audio', 'text', 'transcript', 'probabilities'}))
            self.assertLessEqual(event['processed_samples'], len(audio))

    def test_setup_guidance_uses_the_requested_transcription_home(self):
        with tempfile.TemporaryDirectory() as folder:
            custom_home=Path(folder)/'custom-runtime'
            model=custom_home/'models'/'silero-vad'/self.vad.DEFAULT_VAD_MODEL.name
            with self.assertRaises(RuntimeError) as caught:
                self.vad.detect_speech(np.zeros(512,np.float32),model_path=model)
            self.assertIn(f'"{custom_home}"',str(caught.exception))


class VadSetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.setup_tool = importlib.import_module('tools.setup_vad')
        except ModuleNotFoundError:
            cls.setup_tool = None

    def setUp(self):
        self.assertIsNotNone(self.setup_tool, 'Reproducible VAD setup has not been implemented')

    def test_verified_download_is_written_and_reused_without_network(self):
        # SHA-256 for the standard literal "abc", independent of setup code.
        checksum = 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / 'model.onnx'
            with patch.object(self.setup_tool, 'urlopen', return_value=io.BytesIO(b'abc')):
                self.setup_tool.download_verified('https://example.invalid/model', destination, checksum)
            self.assertEqual(destination.read_bytes(), b'abc')
            with patch.object(self.setup_tool, 'urlopen', side_effect=AssertionError('Unexpected download')):
                self.setup_tool.download_verified('https://example.invalid/model', destination, checksum)
            self.assertEqual(destination.read_bytes(), b'abc')

    def test_bad_download_never_overwrites_existing_model_or_leaves_partial_file(self):
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / 'model.onnx'
            destination.write_bytes(b'previous model')
            with patch.object(self.setup_tool, 'urlopen', return_value=io.BytesIO(b'corrupted')):
                with self.assertRaisesRegex(RuntimeError, 'SHA-256'):
                    self.setup_tool.download_verified('https://example.invalid/model', destination, '0' * 64)
            self.assertEqual(destination.read_bytes(), b'previous model')
            self.assertEqual(sorted(path.name for path in Path(folder).iterdir()), ['model.onnx'])


if __name__ == '__main__':
    unittest.main()
