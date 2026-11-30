from contextlib import contextmanager
from pathlib import Path
import shutil
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import app
from pipeline import Cancelled, HOME
from session_store import load_session_data
from transcribe import write_outputs


class YouTubeWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.load_private_fonts()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HOME/'temp',prefix='youtube-ui-')
        self.home=Path(self.tmp.name)
        self.home_patch=patch.object(app,'HOME',self.home);self.home_patch.start()
        self.root=tk.Tk();self.root.withdraw()
        self.args=SimpleNamespace(file=None,preview=False,start='00:05:00',autorun=False,
            exit_after_run=False,status_file=None,no_open=True)
        self.ui=app.App(self.root,self.args)
        self.pending=[];self.ui.background=self.pending.append
        self.audio_paths=[]

    def tearDown(self):
        self.root.destroy();self.home_patch.stop();self.tmp.cleanup()

    @contextmanager
    def audio(self,url,**kwargs):
        self.assertEqual(url,'https://www.youtube.com/watch?v=jNQXAC9IVRw')
        directory=self.home/'temp'/'youtube-fixture';directory.mkdir(parents=True)
        path=directory/'YouTube_jNQXAC9IVRw.m4a';path.write_bytes(b'audio only')
        self.audio_paths.append(path)
        try:
            if kwargs['cancel'].is_set():
                raise Cancelled()
            yield path
        finally:
            shutil.rmtree(directory)

    def pipeline(self,source,**kwargs):
        self.assertEqual(kwargs['source_kind'],'youtube')
        if kwargs['cancel'].is_set():
            raise Cancelled()
        self.assertTrue(Path(source).exists())
        kwargs['on_transcribed']()
        self.assertFalse(Path(source).exists(),'Delete audio before anonymization')
        kwargs['emit']({'stage':'privacy_loading'})
        result=self.home/'results'/'complete';result.mkdir(parents=True)
        write_outputs(result,[{'start':0,'end':2,'text':'Текст [ИМЯ_1].','speaker':1}],
            {'status':'complete','anonymized':True,'source_kind':'youtube',
             'speakers':True,'text_timestamps':True})
        kwargs['cancel'].publish(lambda:None)
        return result

    def complete(self):
        with patch.object(app,'temporary_youtube_audio',side_effect=self.audio), \
             patch.object(app,'run_pipeline',side_effect=self.pipeline), \
             patch('drive_api.upload_meeting',side_effect=AssertionError('YouTube must not upload')):
            self.ui.start_youtube('https://youtu.be/jNQXAC9IVRw?si=tracking')
            self.pending.pop(0)()
            self.ui.poll()

    def test_dialog_has_cancel_and_validation_without_losing_existing_selection(self):
        self.ui.source,self.ui.file_mode='existing.mp4',True
        self.ui.choose_youtube()
        self.ui.youtube_url.set('https://example.com/private');self.ui.submit_youtube()
        self.assertEqual(self.ui.state,'idle');self.assertTrue(self.ui.youtube_error.get())
        self.assertEqual(self.ui.source,'existing.mp4');self.assertEqual(self.pending,[])
        self.ui.cancel_youtube_dialog();self.assertIsNone(self.ui.youtube_window)

    def test_youtube_detects_the_language_without_an_extra_step(self):
        self.ui.choose_youtube()
        self.ui.youtube_url.set('https://youtu.be/jNQXAC9IVRw')
        with patch.object(app, 'temporary_youtube_audio', side_effect=self.audio), \
             patch.object(app, 'run_pipeline', side_effect=self.pipeline) as process:
            self.ui.submit_youtube()
            self.pending.pop(0)()
        self.assertEqual(process.call_args.kwargs.get('language'), 'auto')

    def test_source_buttons_and_dialog_fit_existing_window(self):
        self.root.update_idletasks()
        self.assertLessEqual(self.ui.main_frame.winfo_reqwidth(),self.ui.width)
        self.assertLessEqual(self.ui.main_frame.winfo_reqheight(),self.ui.px(440))
        self.ui.choose_youtube();self.root.update_idletasks()
        self.assertLessEqual(self.ui.youtube_window.winfo_reqwidth(),self.ui.width)
        self.ui.youtube_url.set('https://youtu.be/jNQXAC9IVRw');self.ui.submit_youtube()
        self.assertIsNone(self.ui.youtube_window);self.assertEqual(self.ui.state,'downloading')
        self.assertEqual(str(self.ui.youtube_button['state']),'disabled')

    def test_success_deletes_audio_and_keeps_local_text_without_drive_action(self):
        self.complete()
        self.assertTrue(self.ui.result)
        self.assertEqual(self.ui.source_kind,'youtube')
        self.assertEqual(load_session_data(self.home)['kind'],'youtube')
        self.assertEqual(len(list((self.home/'Транскрипции').glob('*.txt'))),1)
        self.assertTrue(all(not p.exists() for p in self.audio_paths))
        self.assertFalse((self.home/'downloads').exists())
        self.assertFalse(list((self.home/'temp').glob('youtube-*')))
        self.assertEqual(self.ui.more_menu.index('end'),2)
        self.ui.drive_url='https://drive.google.com/drive/folders/old'
        with patch.object(app.webbrowser,'open',side_effect=AssertionError('No Drive action')):
            self.ui.upload()
        self.assertEqual(self.ui.state,'idle')

    def test_restart_and_formatting_work_after_audio_is_deleted(self):
        self.complete();result=self.ui.result;export=self.ui.export_path
        self.root.destroy();self.root=tk.Tk();self.root.withdraw()
        self.ui=app.App(self.root,self.args)
        self.assertEqual(self.ui.result,result);self.assertEqual(self.ui.source_kind,'youtube')
        self.assertEqual(self.ui.more_menu.index('end'),2)
        self.ui.select_format(False)
        self.assertEqual(self.ui.export_path,export)
        self.assertNotIn('-->',export.read_text(encoding='utf-8-sig'))
        self.assertIsNotNone(load_session_data(self.home))
        self.ui.select_format(True)
        self.assertIn('-->',export.read_text(encoding='utf-8-sig'))
        self.assertTrue(all(not p.exists() for p in self.audio_paths))

    def test_download_progress_diagnostics_do_not_contain_url(self):
        status=self.home/'status.json';self.ui.args.status_file=str(status)
        self.ui.start_youtube('https://youtu.be/jNQXAC9IVRw?si=secret')
        self.ui.events.put({'stage':'youtube_downloading','downloaded_bytes':50,'total_bytes':100})
        self.ui.poll()
        self.assertEqual(float(self.ui.progress['value']),50)
        self.assertIn('аудио',self.ui.status.get().lower())
        self.assertNotIn('https://',status.read_text());self.assertNotIn('secret',status.read_text())

    def test_cancellation_before_handoff_cleans_audio_and_does_not_start_inference(self):
        with patch.object(app,'temporary_youtube_audio',side_effect=self.audio), \
             patch.object(app,'run_pipeline',side_effect=AssertionError('Cancelled download')):
            self.ui.start_youtube('https://youtu.be/jNQXAC9IVRw');self.ui.stop()
            with self.assertRaises(Cancelled):self.pending.pop(0)()
        self.ui.events.put({'stage':'cancelled'});self.ui.poll()
        self.assertTrue(all(not p.exists() for p in self.audio_paths))
        self.assertEqual(self.ui.state,'idle');self.assertFalse(self.ui.file_mode)

    def test_asr_failure_removes_audio_and_does_not_save_a_session(self):
        with patch.object(app,'temporary_youtube_audio',side_effect=self.audio), \
             patch.object(app,'run_pipeline',side_effect=RuntimeError('ASR failed')):
            self.ui.start_youtube('https://youtu.be/jNQXAC9IVRw')
            with self.assertRaisesRegex(RuntimeError,'ASR failed'):self.pending.pop(0)()
        self.ui.events.put({'stage':'failed','message':'ASR failed'});self.ui.poll()
        self.assertTrue(all(not p.exists() for p in self.audio_paths))
        self.assertIsNone(load_session_data(self.home));self.assertFalse(self.ui.file_mode)
        self.assertEqual(self.ui.more_menu.index('end'),2)

    def test_close_during_download_cleans_audio_and_does_not_transcribe(self):
        with patch.object(app,'temporary_youtube_audio',side_effect=self.audio), \
             patch.object(app,'run_pipeline',side_effect=AssertionError('Closed window')):
            self.ui.start_youtube('https://youtu.be/jNQXAC9IVRw');self.ui.close()
            with self.assertRaises(Cancelled):self.pending.pop(0)()
        self.assertTrue(all(not p.exists() for p in self.audio_paths))

    def test_picking_a_local_file_restores_normal_file_mode(self):
        self.complete()
        source=self.home/'local.mp4';source.write_bytes(b'video')
        with patch.object(app.filedialog,'askopenfilename',return_value=str(source)):
            self.ui.choose()
        self.assertEqual(self.ui.source_kind,'file');self.assertTrue(self.ui.file_mode)
        self.assertEqual(self.ui.source,str(source))


if __name__=='__main__':
    unittest.main()
