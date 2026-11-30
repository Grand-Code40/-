"""Live draft events must remain lossless, bounded and separate from saved text."""
import contextlib
import inspect
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

import numpy  # Import outside patch.dict(sys.modules): native modules cannot be reloaded.
import transcribe
import worker


class LiveTranscriptionTests(unittest.TestCase):
    def test_worker_delivers_decoded_duration_and_live_text_before_writing_outputs(self):
        events = []
        test = self

        class NativeGigaAM:
            def transcribe(self, path, word_timestamps=False):
                test.assertIn({'stage': 'decoded', 'audio_seconds': .125}, events)
                test.assertTrue(word_timestamps)
                return SimpleNamespace(text='Тестовый текст.', words=[
                    SimpleNamespace(start=0,end=.06,text='Тестовый'),
                    SimpleNamespace(start=.06,end=.125,text='текст.')])

        def load(recognizer, force_cpu=False):
            recognizer.pipeline, recognizer.device = NativeGigaAM(), 'CPU'

        with tempfile.TemporaryDirectory() as scratch:
            job = Path(scratch)
            source = job / 'input.wav'
            source.touch()
            (job / 'request.json').write_text(json.dumps({
                'home': str(job), 'asr_home': str(job / 'runtime'), 'source': str(source),
                'start': 300, 'duration': None}), encoding='utf-8')

            def decode(executable, source, target, start, duration, audio_track):
                with wave.open(str(target), 'wb') as output:
                    output.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
                    output.writeframes(b'\x01\x00' * 2000)

            with patch.dict(sys.modules, {'imageio_ffmpeg': SimpleNamespace(get_ffmpeg_exe=lambda: 'ffmpeg')}), \
                    patch.object(transcribe, 'decode_audio', side_effect=decode), \
                    patch.object(transcribe.Recognizer, 'load', load), \
                    patch.object(worker, 'emit', side_effect=lambda **event: events.append(event)), \
                    patch.object(sys, 'argv', ['worker.py', 'transcribe', str(job)]), \
                    patch.dict(os.environ), patch.object(tempfile, 'tempdir', tempfile.tempdir), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(worker.main(), 0)
            result = json.loads((job / 'recognition-result.json').read_text(encoding='utf-8'))
            transcript = json.loads(Path(result['file']).read_text(encoding='utf-8'))
            self.assertEqual(transcript['segments'], [{'start': 300, 'end': 300.125, 'text': 'Тестовый текст.'}])
            self.assertTrue(any(e.get('progress') == 1.0 for e in events))
            self.assertTrue(any(e.get('text','').strip() == 'Тестовый текст.' for e in events))
            self.assertEqual(events[-1]['stage'],'text_preview')
            self.assertTrue(events[-1]['replace'])
            self.assertFalse(events[-1]['anonymized'])

    def test_digital_silence_resets_preview_and_completes_without_loading_model(self):
        events = []
        recognizer = transcribe.Recognizer(Path('model'), 'CPU', Path('cache'))
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            (root / 'temp').mkdir()
            source = root / 'silence.wav'
            source.touch()
            args = SimpleNamespace(home=root, output_dir=None, start=0, duration=None,
                                   audio_track=0, language='ru', emit=lambda **event: events.append(event))

            def decode(executable, source, target, start, duration, audio_track):
                with wave.open(str(target), 'wb') as output:
                    output.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
                    output.writeframes(b'\x00\x00' * 2000)

            with patch.dict(sys.modules, {'imageio_ffmpeg': SimpleNamespace(get_ffmpeg_exe=lambda: 'ffmpeg')}), \
                    patch.object(transcribe, 'decode_audio', side_effect=decode), \
                    patch.object(recognizer, 'load', side_effect=AssertionError('Silence must not load ASR')), \
                    contextlib.redirect_stdout(io.StringIO()):
                folder = transcribe.transcribe_file(source, args, recognizer)
            self.assertIn({'stage': 'decoded', 'audio_seconds': .125}, events)
            self.assertIn({'stage': 'text_preview', 'text': '', 'replace': True, 'anonymized': False}, events)
            self.assertIn({'stage': 'transcribing', 'progress': 1.0, 'estimated': False}, events)
            self.assertEqual(json.loads((folder / 'transcript.json').read_text(encoding='utf-8'))['segments'], [])
            self.assertIn('Речь не обнаружена', (folder / 'transcript.txt').read_text(encoding='utf-8-sig'))


if __name__ == '__main__':
    unittest.main()
