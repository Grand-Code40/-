import json
import ctypes
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import pipeline


class PipelineTests(unittest.TestCase):
    def test_english_job_rejects_a_russian_result(self):
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch)
            source = base/'source.wav'; source.touch()
            settings = pipeline.Settings(home=base/'app')

            def stage(command, *_):
                job = Path(command[-1])
                self.assertEqual(json.loads((job/'request.json').read_text())['language'], 'en')
                if command[-2] == 'anonymize':
                    final = job/'final'; final.mkdir()
                    (final/'transcript.json').write_text(json.dumps({
                        'status':'complete', 'anonymized':True, 'language':'ru', 'vad_enabled':True}))

            with patch.object(pipeline, 'run_stage', side_effect=stage), \
                 patch.object(pipeline, 'check_installation'):
                with self.assertRaisesRegex(RuntimeError, 'язык'):
                    pipeline.run_pipeline(source, settings=settings, language='en')
            self.assertFalse(list((settings.home/'results').iterdir()))

    def test_automatic_job_accepts_a_detected_english_result(self):
        with tempfile.TemporaryDirectory() as scratch:
            base = Path(scratch)
            source = base/'source.wav'; source.touch()
            settings = pipeline.Settings(home=base/'app')

            def stage(command, *_):
                job = Path(command[-1])
                self.assertEqual(json.loads((job/'request.json').read_text())['language'], 'auto')
                if command[-2] == 'anonymize':
                    final = job/'final'; final.mkdir()
                    (final/'transcript.json').write_text(json.dumps({
                        'status':'complete', 'anonymized':True, 'language':'en', 'vad_enabled':True,
                        'replacements':0}))
                    (final/'transcript.txt').touch(); (final/'transcript.srt').touch()

            with patch.object(pipeline, 'run_stage', side_effect=stage), \
                 patch.object(pipeline, 'check_installation'):
                result = pipeline.run_pipeline(source, settings=settings, language='auto')
            self.assertTrue((result/'transcript.txt').is_file())

    def test_speaker_choice_reaches_workers_and_wrong_mode_cannot_be_published(self):
        import inspect
        self.assertIn('speakers', inspect.signature(pipeline.run_pipeline).parameters)
        for returned_mode in (True, False):
            with self.subTest(returned_mode=returned_mode), tempfile.TemporaryDirectory(dir=pipeline.HOME/'temp', prefix='speaker-test-') as scratch:
                base = Path(scratch)
                source = base/'source.mp4'; source.touch()
                settings = pipeline.Settings(home=base/'jobhome')
                requests, caches = [], []
                def stage(command, env, *args):
                    job = Path(command[-1])
                    requests.append(json.loads((job/'request.json').read_text(encoding='utf-8')))
                    caches.append(env.get('PYTHONPYCACHEPREFIX'))
                    if command[-2] == 'anonymize':
                        final = job/'final'; final.mkdir()
                        (final/'transcript.json').write_text(json.dumps({
                            'status': 'complete', 'anonymized': True, 'replacements': 0,
                            'text_timestamps': False, 'speakers': returned_mode, 'vad_enabled':True}))
                        (final/'transcript.txt').touch(); (final/'transcript.srt').touch()
                with patch.object(pipeline, 'run_stage', side_effect=stage), patch.object(pipeline, 'check_installation'):
                    if returned_mode:
                        destination = pipeline.run_pipeline(source, settings=settings, speakers=True, text_timestamps=False)
                        self.assertTrue((destination/'transcript.txt').is_file())
                    else:
                        with self.assertRaisesRegex(RuntimeError, 'спикер'):
                            pipeline.run_pipeline(source, settings=settings, speakers=True, text_timestamps=False)
                        self.assertEqual(list((settings.home/'results').iterdir()), [])
                self.assertEqual([r['speakers'] for r in requests], [True, True])
                self.assertTrue(all(r['diarization_home'] == str(settings.diarization_home) for r in requests))
                self.assertEqual(caches, [str(settings.home/'cache'/'python')] * 2)
                self.assertEqual(list((settings.home/'temp').iterdir()), [])

    def test_completed_publication_has_a_clear_cancel_boundary(self):
        control=pipeline.JobControl()
        published=[]
        control.publish(lambda:published.append(True))
        self.assertFalse(control.set())
        self.assertFalse(control.is_set())
        self.assertEqual(published,[True])

    def test_exited_parent_does_not_leave_child_running(self):
        children=[]
        program = "import subprocess,sys,json; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); print('@@'+json.dumps({'stage':'child','pid':p.pid}),flush=True)"
        try:
            pipeline.run_stage([sys.executable,'-B','-c',program],os.environ.copy(),threading.Event(),
                               lambda event: children.append(event['pid']) if 'pid' in event else None)
            self.assertEqual(len(children),1)
            kernel=ctypes.WinDLL('kernel32',use_last_error=True)
            kernel.OpenProcess.restype=ctypes.c_void_p
            kernel.CloseHandle.argtypes=[ctypes.c_void_p]
            kernel.GetExitCodeProcess.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_ulong)]
            handle=kernel.OpenProcess(0x1000,False,children[0])
            active=False
            if handle:
                code=ctypes.c_ulong()
                kernel.GetExitCodeProcess(handle,ctypes.byref(code))
                active=code.value==259
                kernel.CloseHandle(handle)
            self.assertFalse(active,'Worker exited but its child is still running')
        finally:
            for pid in children:
                import subprocess
                subprocess.run(['taskkill','/PID',str(pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=pipeline.NO_WINDOW)

    def test_cancel_stops_owned_process(self):
        cancel = threading.Event()
        timer = threading.Timer(0.35, cancel.set)
        timer.start()
        start = time.monotonic()
        try:
            with self.assertRaises(pipeline.Cancelled):
                pipeline.run_stage([sys.executable,'-B','-c','import time; time.sleep(30)'],os.environ.copy(),cancel,lambda e:None)
        finally:
            timer.cancel()
        self.assertLess(time.monotonic()-start,8)

    def test_failure_removes_raw_data_and_does_not_publish(self):
        with tempfile.TemporaryDirectory(dir=pipeline.HOME/'temp',prefix='test-') as scratch:
            base=Path(scratch)
            source=base/'Пример видео.mp4'
            source.write_bytes(b'test')
            runtime=base/'runtime'
            executable=runtime/'.venv/Scripts/python.exe'
            executable.parent.mkdir(parents=True)
            executable.touch()
            settings=pipeline.Settings(home=base/'jobhome',asr_home=runtime,pii_home=runtime)
            def stage(command,*args):
                job=Path(command[-1])
                (job/'private.txt').write_text('Частная исходная расшифровка',encoding='utf-8')
                if command[-2]=='anonymize':
                    raise RuntimeError('Model failed')
            with patch.object(pipeline,'run_stage',side_effect=stage), patch.object(pipeline,'check_installation'):
                with self.assertRaisesRegex(RuntimeError,'Model failed'):
                    pipeline.run_pipeline(source,settings=settings)
            self.assertEqual(list((settings.home/'temp').iterdir()),[])
            self.assertEqual(list((settings.home/'results').iterdir()),[])

    def test_cancellation_before_publish_discards_finished_stage(self):
        with tempfile.TemporaryDirectory(dir=pipeline.HOME/'temp',prefix='test-') as scratch:
            base=Path(scratch)
            source=base/'source.mp4'; source.touch()
            executable=base/'runtime/.venv/Scripts/python.exe'
            executable.parent.mkdir(parents=True); executable.touch()
            cancel=pipeline.JobControl()
            settings=pipeline.Settings(home=base/'jobhome',asr_home=base/'runtime',pii_home=base/'runtime')
            def stage(command,*args):
                if command[-2]=='anonymize':
                    final=Path(command[-1])/'final'; final.mkdir()
                    (final/'transcript.json').write_text(json.dumps({'status':'complete','anonymized':True,'replacements':1}))
                    (final/'transcript.txt').touch(); (final/'transcript.srt').touch()
                    cancel.set()
            with patch.object(pipeline,'run_stage',side_effect=stage), patch.object(pipeline,'check_installation'):
                with self.assertRaises(pipeline.Cancelled):
                    pipeline.run_pipeline(source,settings=settings,cancel=cancel)
            self.assertEqual(list((settings.home/'temp').iterdir()),[])
            self.assertEqual(list((settings.home/'results').iterdir()),[])

    def test_cancellation_during_result_validation_does_not_publish(self):
        with tempfile.TemporaryDirectory(dir=pipeline.HOME/'temp',prefix='test-') as scratch:
            base=Path(scratch)
            source=base/'source.mp4'; source.touch()
            settings=pipeline.Settings(home=base/'jobhome')
            cancel=pipeline.JobControl()
            def stage(command,*args):
                if command[-2]=='anonymize':
                    final=Path(command[-1])/'final'; final.mkdir()
                    (final/'transcript.json').write_text(json.dumps({'status':'complete','anonymized':True,'replacements':1,'vad_enabled':True}))
                    (final/'transcript.txt').touch(); (final/'transcript.srt').touch()
            real_read=Path.read_text
            def read(path,*args,**kwargs):
                if path.name=='transcript.json' and path.parent.name=='final':
                    cancel.set()
                return real_read(path,*args,**kwargs)
            with patch.object(pipeline,'run_stage',side_effect=stage), patch.object(pipeline,'check_installation'), patch.object(Path,'read_text',read):
                with self.assertRaises(pipeline.Cancelled):
                    pipeline.run_pipeline(source,settings=settings,cancel=cancel)
            self.assertEqual(list((settings.home/'results').iterdir()),[])

    def test_requested_pause_filter_cannot_be_silently_omitted(self):
        with tempfile.TemporaryDirectory(dir=pipeline.HOME/'temp',prefix='vad-test-') as scratch:
            base=Path(scratch)
            source=base/'source.mp4';source.touch()
            settings=pipeline.Settings(home=base/'jobhome')
            def stage(command,*args):
                job=Path(command[-1])
                self.assertTrue(json.loads((job/'request.json').read_text())['vad_enabled'])
                if command[-2]=='anonymize':
                    final=job/'final';final.mkdir()
                    (final/'transcript.json').write_text(json.dumps({'status':'complete','anonymized':True,
                        'text_timestamps':True,'speakers':False,'replacements':0,'vad_enabled':False}))
                    (final/'transcript.txt').touch();(final/'transcript.srt').touch()
            with patch.object(pipeline,'run_stage',side_effect=stage),patch.object(pipeline,'check_installation'):
                with self.assertRaisesRegex(RuntimeError,'фильтрация пауз'):
                    pipeline.run_pipeline(source,settings=settings)
            self.assertEqual(list((settings.home/'results').iterdir()),[])


if __name__=='__main__':
    unittest.main()
