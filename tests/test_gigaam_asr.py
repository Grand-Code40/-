import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
import wave
from unittest.mock import patch

import numpy as np

import gigaam_asr


class GigaAMTests(unittest.TestCase):
    def test_prepared_pcm_is_loaded_exactly_without_starting_a_console_process(self):
        import torch
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch)/'part.wav'
            with wave.open(str(path), 'wb') as out:
                out.setparams((1,2,16000,0,'NONE','not compressed'))
                out.writeframes(np.array([-32768,0,32767],dtype='<i2').tobytes())
            model = SimpleNamespace(_device=torch.device('cpu'),_dtype=torch.float32)
            with patch('subprocess.run',side_effect=AssertionError('No external decoder for prepared PCM')):
                wav, length = gigaam_asr.prepare_pcm_wave(model,path)
            self.assertEqual(wav.tolist(),[[-1.0,0.0,32767/32768]])
            self.assertEqual(length.tolist(),[3])

    def test_chunk_ranges_cover_every_sample_and_prefer_quiet_boundary(self):
        audio = np.ones(62 * 16000 + 173, dtype=np.float32) * .1
        audio[18 * 16000:19 * 16000] = 0
        ranges = list(gigaam_asr.chunk_ranges(audio))
        self.assertEqual(ranges[0][0], 0)
        self.assertEqual(ranges[-1][1], len(audio))
        self.assertTrue(18 <= ranges[0][1] / 16000 <= 19)
        for index, (start, end) in enumerate(ranges):
            self.assertGreater(end, start)
            self.assertLessEqual(end - start, 24 * 16000)
            if index:
                self.assertEqual(start, ranges[index - 1][1])

    def test_short_and_empty_audio(self):
        self.assertEqual(list(gigaam_asr.chunk_ranges(np.zeros(17))), [(0, 17)])
        self.assertEqual(list(gigaam_asr.chunk_ranges(np.zeros(0))), [])
        with self.assertRaises(ValueError):
            list(gigaam_asr.chunk_ranges(np.array([np.nan])))

    def test_native_words_live_text_and_real_progress_across_chunks(self):
        events, lengths = [], []
        class Native:
            def transcribe(inner, path, word_timestamps=False):
                self.assertTrue(word_timestamps)
                with wave.open(str(path)) as stream:
                    lengths.append(stream.getnframes())
                return SimpleNamespace(text='3 млн ₽.', words=[
                    SimpleNamespace(text='3', start=.1, end=.2),
                    SimpleNamespace(text='млн', start=.2, end=.3),
                    SimpleNamespace(text='₽.', start=.3, end=.4)])
        audio = np.ones(51 * 16000, dtype=np.float32) * .1
        with tempfile.TemporaryDirectory() as scratch:
            rec = gigaam_asr.Recognizer(Path(scratch)/'models', 'CPU', Path(scratch)/'temp', word_timestamps=True)
            rec.pipeline, rec.device = Native(), 'CPU'
            result = rec.generate(audio, 'ru', emit=lambda **event: events.append(event))
            self.assertEqual(list((Path(scratch)/'temp').iterdir()), [])
        self.assertEqual(sum(lengths), len(audio))
        self.assertEqual(len(result.words), 3 * len(lengths))
        self.assertEqual(result.words[3].start_ts, lengths[0]/16000 + .1)
        self.assertEqual(''.join(''.join(result.texts).split()),
                         ''.join(''.join(w.word for w in result.words).split()))
        deltas = [e['text'] for e in events if e['stage'] == 'text_preview' and not e['replace']]
        self.assertEqual(''.join(deltas).split(), ' '.join(result.texts).split())
        progress = [e['progress'] for e in events if e['stage'] == 'transcribing']
        self.assertEqual(progress[0], 0)
        self.assertEqual(progress[-1], 1)
        self.assertEqual(progress, sorted(progress))
        self.assertGreater(len(progress), 2)

    def test_native_failure_cleans_temporary_audio_and_never_reports_complete(self):
        events = []
        class Broken:
            def transcribe(self, *args, **kwargs):
                raise RuntimeError('recognition failed')
        with tempfile.TemporaryDirectory() as scratch:
            rec = gigaam_asr.Recognizer(Path(scratch)/'models', 'CPU', Path(scratch)/'temp')
            rec.pipeline = Broken()
            with self.assertRaisesRegex(RuntimeError, 'recognition failed'):
                rec.generate(np.ones(16000, dtype=np.float32), 'ru', emit=lambda **e: events.append(e))
            self.assertEqual(list((Path(scratch)/'temp').iterdir()), [])
        self.assertFalse(any(e.get('progress') == 1 for e in events))

    def test_missing_assets_fail_before_model_loader_can_download(self):
        with tempfile.TemporaryDirectory() as scratch:
            rec = gigaam_asr.Recognizer(Path(scratch)/'models', 'CPU', Path(scratch)/'temp')
            with self.assertRaisesRegex(RuntimeError, 'GigaAM'):
                rec.load()


if __name__ == '__main__':
    unittest.main()
