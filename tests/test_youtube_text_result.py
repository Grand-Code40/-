from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import drive_api
import pipeline
from result_exports import publish_result
import session_store
from transcribe import write_outputs


class YouTubeTextResultTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(dir=pipeline.HOME/'temp',prefix='youtube-text-test-')
        self.addCleanup(self.scratch.cleanup)
        self.home = Path(self.scratch.name)
        self.result = self.home/'results'/'text'
        self.result.mkdir(parents=True)
        write_outputs(self.result,[{'start':0.,'end':2.,'text':'Текст [ИМЯ_1].','speaker':1}],
                      {'status':'complete','anonymized':True,'source_kind':'youtube',
                       'speakers':True,'text_timestamps':True})

    def test_text_session_restores_and_reformats_without_any_source_file(self):
        label='YouTube_jNQXAC9IVRw'
        session_store.save_text_session(self.home,label,self.result)
        restored=session_store.load_session_data(self.home)
        self.assertEqual(restored['kind'],'youtube')
        self.assertEqual(restored['source_label'],label)
        self.assertFalse(Path(restored['source']).exists())
        first=publish_result(self.home,label,self.result,text_timestamps=False,speakers=True)
        self.assertIn('Спикер 1:',first.text)
        self.assertNotIn('-->',first.text)
        second=publish_result(self.home,label,self.result,text_timestamps=True,speakers=True)
        self.assertEqual(first.path,second.path)
        self.assertIn('-->',second.text)
        restored=session_store.load_session_data(self.home)
        self.assertEqual(restored['result'],self.result)
        self.assertNotIn('source_stamp',restored)
        self.assertEqual(len(list((self.home/'Транскрипции').glob('*.txt'))),1)

    def test_youtube_result_cannot_become_a_video_pair(self):
        video=self.home/'video.mp4'; video.write_bytes(b'video')
        with self.assertRaisesRegex(ValueError,'YouTube'):
            session_store.save_session(self.home,video,self.result)

    def test_drive_input_rejects_youtube_even_with_an_existing_video(self):
        video=self.home/'video.mp4'; video.write_bytes(b'video')
        with ExitStack() as stack, self.assertRaisesRegex(ValueError,'YouTube'):
            drive_api._Inputs(video,self.result,stack,None,None,None)

    def test_audio_callback_runs_before_anonymization_and_source_kind_is_checked(self):
        source=self.home/'temporary.m4a'; source.write_bytes(b'audio')
        seen=[]
        def stage(command,*args):
            name=command[-2];job=Path(command[-1]);seen.append(name)
            request=json.loads((job/'request.json').read_text(encoding='utf-8'))
            self.assertEqual(request['source_kind'],'youtube')
            if name=='transcribe':
                self.assertTrue(source.exists())
            else:
                self.assertFalse(source.exists(),'Audio must be gone before privacy starts')
                final=job/'final';final.mkdir()
                write_outputs(final,[],{'status':'complete','anonymized':True,'replacements':0,
                    'source_kind':'youtube','speakers':False,'text_timestamps':True,'vad_enabled':True})
        with patch.object(pipeline,'check_installation'),patch.object(pipeline,'run_stage',side_effect=stage):
            folder=pipeline.run_pipeline(source,settings=pipeline.Settings(home=self.home),
                source_kind='youtube',on_transcribed=source.unlink)
        self.assertEqual(seen,['transcribe','anonymize'])
        self.assertEqual(json.loads((folder/'transcript.json').read_text())['source_kind'],'youtube')


if __name__=='__main__':
    unittest.main()
