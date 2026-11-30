import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

import transcribe


class SpeechPipelineTests(unittest.TestCase):
    def run_fake(self, *, speech=True):
        events=[]
        scratch=tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        home=Path(scratch.name); (home/'temp').mkdir()
        source=home/'sample.wav';source.touch()
        args=SimpleNamespace(home=home,output_dir=None,start=300.,duration=None,audio_track=0,
                             language='ru',speakers=True,vad_enabled=True,
                             emit=lambda **event:events.append(event))
        def decode(*args):
            with wave.open(str(args[2]),'wb') as out:
                out.setparams((1,2,16000,0,'NONE','not compressed'))
                out.writeframes(b'\x01\x00'*(16000*10))
        class FakeTimeline:
            def restore_chunks(self,chunks,offset=0):
                return [{**chunk,'start':offset+2+chunk['start'],
                         'end':offset+2+chunk['end']} for chunk in chunks]
        class FakeRecognizer:
            load_seconds=0
            device='CPU'
            def generate(inner,audio,language,*,emit):
                self.assertTrue(speech,'No speech must skip recognition entirely')
                self.assertEqual(len(audio),32000,'Whisper must receive filtered audio')
                emit(stage='text_preview',text='Продолжение следует.',replace=False,anonymized=False)
                return SimpleNamespace(texts=['Продолжение следует.'],
                    words=[SimpleNamespace(start_ts=0,end_ts=1,word='Продолжение'),
                           SimpleNamespace(start_ts=1,end_ts=2,word='следует.')])
        import numpy as np
        fake=SimpleNamespace(detect_speech=lambda *a,**k:([{'start':32000,'end':64000}] if speech else []),
                             compact_speech=lambda *a,**k:(np.ones(32000 if speech else 0,dtype=np.float32),FakeTimeline()))
        with patch.dict('sys.modules',{'speech_activity':fake,
                        'imageio_ffmpeg':SimpleNamespace(get_ffmpeg_exe=lambda:'ffmpeg')}), \
             patch.object(transcribe,'decode_audio',side_effect=decode), \
             patch('diarization.diarize',return_value=[{'start':2,'end':3,'speaker':1},{'start':3,'end':4,'speaker':2}]), \
             contextlib.redirect_stdout(io.StringIO()):
            folder=transcribe.transcribe_file(source,args,FakeRecognizer())
        return json.loads((folder/'transcript.json').read_text(encoding='utf-8')),events

    def test_filter_audio_then_restore_timestamps_before_speaker_alignment(self):
        result,events=self.run_fake()
        self.assertEqual([s['speaker'] for s in result['segments']],[1,2])
        self.assertEqual([(s['start'],s['end']) for s in result['segments']],[(302,303),(303,304)])
        # This phrase may be genuinely spoken: filtering must never blacklist it.
        self.assertEqual(' '.join(s['text'] for s in result['segments']),'Продолжение следует.')
        preview=[e for e in events if e['stage']=='text_preview'][-1]
        self.assertTrue(preview['replace'])
        self.assertTrue(preview['speakers_ready'])
        self.assertFalse(preview['anonymized'])
        self.assertIn('Спикер 1: Продолжение',preview['text'])
        self.assertIn('Спикер 2: следует.',preview['text'])
        self.assertIn('00:05:02',preview['text'])

    def test_no_detected_speech_skips_whisper_and_clears_preview(self):
        result,events=self.run_fake(speech=False)
        self.assertEqual(result['segments'],[])
        preview=[e for e in events if e['stage']=='text_preview'][-1]
        self.assertTrue(preview['replace'])
        self.assertIn('Речь не обнаружена',preview['text'])
