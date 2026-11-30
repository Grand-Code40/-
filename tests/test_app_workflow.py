import json
from pathlib import Path
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import app
from pipeline import HOME
from session_store import load_session


class AppWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            app.ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError,OSError):
            pass
        app.load_private_fonts()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=HOME/'temp', prefix='ui-test-')
        self.home = Path(self.tmp.name)
        self.home_patch = patch.object(app,'HOME',self.home); self.home_patch.start()
        self.root = tk.Tk(); self.root.withdraw()
        args=SimpleNamespace(file=None,preview=False,start='00:05:00',autorun=False,
                             exit_after_run=False,status_file=None,no_open=True)
        self.ui=app.App(self.root,args)
        self.ui.background=lambda work:work()
        self.ui.monitor_recording=lambda:None
        self.calls=[]
        path=self.home/'recordings'/'meeting.mkv'
        calls=self.calls
        class Recorder:
            def __init__(self,home): pass
            def start(self):
                path.parent.mkdir(); path.write_bytes(b'finalized video')
                calls.append('start'); return path
            def stop(self): calls.append('stop'); return path
            def close(self): calls.append('close')
        self.recorder_patch=patch.dict('sys.modules',{'recorder':SimpleNamespace(Recorder=Recorder)})
        self.recorder_patch.start()

    def tearDown(self):
        self.root.destroy()
        self.recorder_patch.stop(); self.home_patch.stop(); self.tmp.cleanup()

    def test_file_picker_offers_audio_and_video_and_selects_a_wav(self):
        source = self.home/'Проверка звука.WAV'
        source.touch()
        with patch.object(app.filedialog, 'askopenfilename', return_value=str(source)) as dialog:
            self.ui.choose_button.invoke()
        filters = dialog.call_args.kwargs['filetypes']
        default = self.root.tk.splitlist(filters[0][1])
        self.assertTrue({'*.wav', '*.mp3', '*.mp4', '*.mkv'}.issubset(default))
        audio = self.root.tk.splitlist(dict(filters).get('Аудиофайлы', ()))
        self.assertTrue({'*.wav', '*.mp3'}.issubset(audio))
        self.assertNotIn('*.mp4', audio)
        self.assertEqual(self.ui.filename.get(), source.name)
        self.assertEqual(self.ui.go.caption, 'Преобразовать в текст')
        self.assertEqual(self.ui.task_title.get(), 'Выбранный файл')
        self.assertFalse(self.ui.coach_button.winfo_manager())
        self.assertEqual(self.ui.context_button.caption, 'К выбору записи')
        self.assertEqual(self.ui.progress.winfo_manager(), '')
        with patch.object(self.ui, 'start_conversion') as convert:
            self.ui.go.invoke()
        convert.assert_called_once_with(language='auto')
        self.ui.context_button.invoke()
        self.assertIs(self.ui.main_action_button(), self.ui.choose_button)
        self.ui.record_button.invoke()
        self.assertEqual(self.ui.task_title.get(), 'Запись встречи')
        self.assertTrue(self.ui.coach_button.winfo_manager())
        self.assertTrue(self.ui.context_button.winfo_manager())

    def test_audio_result_offers_local_text(self):
        self.ui.source = str(self.home/'Запись.MP3')
        self.ui.result = self.home/'results'/'completed'
        self.ui.refresh_controls()
        self.assertEqual(self.ui.more_menu.entrycget(2, 'state'), 'normal')
        self.assertEqual(self.ui.more_menu.index('end'), 2)
        with patch.object(app.filedialog, 'askopenfilename', return_value='') as picker:
            self.ui.invoke_main_action(None)
            picker.assert_called_once()

    def test_recent_rows_open_their_own_files_and_keep_current_session(self):
        directory = self.home/'Транскрипции'
        directory.mkdir()
        for i, name in enumerate(('Ранняя.txt', 'Интервью.txt', 'Встреча — 2026-11-22 12-40-00.txt', 'Служебный.json')):
            path = directory/name
            path.write_text('sample', encoding='utf-8')
            app.os.utime(path, (1700000000+i, 1700000000+i))
        self.ui.refresh_controls()
        self.assertEqual([p.name for _, p in self.ui.recent_files],
                         ['Встреча — 2026-11-22 12-40-00.txt', 'Интервью.txt'])
        self.assertEqual(app.home.display_title(self.ui.recent_files[0][1]), 'Встреча')
        rows = [w for w in self.ui.history_rows.winfo_children() if isinstance(w, app.home.DrawButton)]
        with patch.object(app.os, 'startfile') as open_file:
            rows[1].invoke()
            open_file.assert_called_once_with(directory/'Интервью.txt')
        self.assertIsNone(self.ui.result)
        (directory/'Интервью.txt').unlink()
        rows[1].invoke()
        self.assertIn('Не удалось открыть', self.ui.status.get())
        self.assertEqual(self.ui.recent_files[1][1].name, 'Ранняя.txt')

    def test_stop_automatically_converts_and_pairs_video_but_never_uploads(self):
        def transcribe(source,**kwargs):
            self.assertEqual(self.calls,['start','stop','close'])
            self.calls.append('transcribe')
            self.assertTrue(kwargs['speakers'])
            folder=self.home/'results'/'completed'; folder.mkdir(parents=True)
            (folder/'transcript.txt').write_text('Спикер 1: [ИМЯ_1]',encoding='utf-8')
            (folder/'transcript.json').write_text(json.dumps({'anonymized':True,'status':'complete'}))
            kwargs['emit']({'stage':'complete','folder':str(folder),'seconds':1})
            return folder
        with patch.object(app,'run_pipeline',side_effect=transcribe), patch.object(self.ui,'upload') as upload:
            self.ui.record_button.invoke(); self.ui.go.invoke(); self.ui.poll()
            self.assertEqual(self.ui.state,'recording')
            self.ui.action(); self.ui.poll()
            self.assertEqual(self.ui.state,'idle')
            self.assertEqual(self.calls,['start','stop','close','transcribe'])
            self.assertEqual(load_session(self.home),(Path(self.ui.source),self.ui.result))
            upload.assert_not_called()
            with patch.object(app.os,'startfile') as startfile:
                self.ui.open_result()
                startfile.assert_called_once_with(self.ui.result/'transcript.txt')

    def test_close_during_start_finalizes_video_without_conversion(self):
        with patch.object(app,'run_pipeline') as transcribe:
            self.ui.record_button.invoke(); self.ui.go.invoke()
            self.ui.close()
            self.ui.poll()
            self.assertEqual(self.calls,['start','stop','close'])
            transcribe.assert_not_called()
            self.assertTrue(Path(self.ui.source).is_file())

    def test_settings_and_main_controls_fit_and_processing_blocks_settings(self):
        self.root.update_idletasks()
        self.assertLessEqual(self.ui.main_frame.winfo_reqheight(),self.ui.px(440))
        self.ui.show_settings(); self.root.update_idletasks()
        self.ui.preference_status.set('Не удалось подключиться. Проверьте доступ к диску D: и подключение к интернету. Повторите подключение.')
        self.root.update_idletasks()
        self.assertLessEqual(self.ui.settings_frame.winfo_reqheight(),self.ui.px(650))
        self.ui.show_main(); self.ui.set_state('processing')
        self.ui.show_settings()
        self.assertFalse(self.ui.settings_visible)
        self.assertEqual(str(self.ui.choose_button['state']),'disabled')

    def test_settings_switches_change_and_persist_output_choices(self):
        self.ui.show_settings()
        self.ui.timestamp_switch.invoke()
        self.assertFalse(self.ui.text_timestamps.get())
        self.ui.timestamp_switch.invoke()
        self.assertTrue(self.ui.text_timestamps.get())
        previous = self.ui.speakers.get()
        self.ui.speaker_button.invoke()
        self.assertEqual(self.ui.speakers.get(),not previous)
        from preferences import load_settings
        saved=load_settings(self.ui.preferences_path)
        self.assertEqual(saved['speakers'],not previous)
        self.assertTrue(saved['text_timestamps'])

    def completed_result(self, speakers=True):
        from session_store import save_session
        from transcribe import write_outputs
        video=self.home/'Встреча.mkv'; video.write_bytes(b'video')
        folder=self.home/'results'/'meeting_20261102_161817_aabbccdd'; folder.mkdir(parents=True)
        segments=[{'start':0,'end':2,'text':'Здравствуйте, [ИМЯ_1].'}]
        if speakers:
            segments[0]['speaker']=1
        write_outputs(folder,segments,{'status':'complete','anonymized':True,
            'text_timestamps':True,'speakers':speakers})
        save_session(self.home,video,folder)
        self.ui.terminal({'stage':'complete','source':str(video),'folder':str(folder)})
        return folder

    def test_ready_format_updates_preview_local_file_and_upload_hash_without_inference(self):
        from session_store import load_session_data
        folder=self.completed_result()
        before=load_session_data(self.home)
        self.ui.show_processing()
        self.ui.drive_url='https://drive.google.com/drive/folders/old'
        with patch.object(app,'run_pipeline',side_effect=AssertionError('must not transcribe')), \
                patch('drive_api.upload_meeting',side_effect=AssertionError('must not upload')):
            self.ui.select_format(False)
        expected='Спикер 1: Здравствуйте, [ИМЯ_1].\n'
        self.assertEqual(self.ui.processing.text,expected)
        self.assertEqual(self.ui.processing_window.text.get('1.0','end-1c'),expected)
        self.assertEqual((folder/'transcript.txt').read_text(encoding='utf-8-sig'),expected)
        exports=list((self.home/'Транскрипции').glob('*.txt'))
        self.assertEqual(len(exports),1)
        self.assertEqual(exports[0].read_text(encoding='utf-8-sig'),expected)
        self.assertEqual(self.ui.drive_url,'')
        after=load_session_data(self.home)
        self.assertNotEqual(before['text_sha256'],after['text_sha256'])
        self.assertEqual(before['source_stamp'],after['source_stamp'])
        with patch.object(app.os,'startfile') as startfile:
            self.ui.open_result()
            startfile.assert_called_once_with(exports[0])

    def test_speaker_toggle_reformats_stored_ids_and_explains_missing_capability(self):
        self.completed_result()
        self.ui.toggle_speakers()
        self.assertNotIn('Спикер',self.ui.processing.text)
        self.ui.toggle_speakers()
        self.assertIn('Спикер 1:',self.ui.processing.text)
        self.ui.source,self.ui.result='',None
        import shutil
        shutil.rmtree(self.home/'results')
        self.ui.speakers.set(False)
        self.ui.save_settings()
        self.completed_result(speakers=False)
        with patch.object(app,'run_pipeline',side_effect=AssertionError('must not transcribe')):
            self.ui.toggle_speakers()
        self.assertTrue(self.ui.speakers.get())
        self.assertNotIn('Спикер',self.ui.processing.text)
        self.assertIn('обработ',self.ui.preference_status.get().lower())

    def test_local_export_is_created_on_completion_and_reused_after_restart(self):
        self.completed_result()
        exports=list((self.home/'Транскрипции').glob('*.txt'))
        self.assertEqual(len(exports),1)
        self.ui.select_format(False)
        args=self.ui.args
        self.root.destroy()
        self.root=tk.Tk(); self.root.withdraw()
        self.ui=app.App(self.root,args)
        self.assertEqual(self.ui.processing.text,'Спикер 1: Здравствуйте, [ИМЯ_1].\n')
        with patch.object(app.os,'startfile') as startfile:
            self.ui.open_result()
            startfile.assert_called_once_with(exports[0])
        self.assertEqual(list(exports[0].parent.glob('*.txt')),exports)

    def test_failed_format_save_keeps_buttons_preview_and_verified_cloud_link(self):
        import result_exports
        self.completed_result()
        original=self.ui.processing.text
        self.ui.drive_url='https://drive.google.com/drive/folders/current'
        original_replace=result_exports.os.replace
        def fail_settings(source,destination):
            if Path(destination)==self.ui.preferences_path:
                raise PermissionError('locked settings')
            return original_replace(source,destination)
        with patch.object(result_exports.os,'replace',side_effect=fail_settings):
            self.ui.select_format(False)
        self.assertTrue(self.ui.text_timestamps.get())
        self.assertEqual(self.ui.processing.text,original)
        self.assertTrue(self.ui.drive_url.endswith('/current'))
        self.assertIn('сохран',self.ui.preference_status.get().lower())
        self.assertIsNotNone(load_session(self.home))

    def test_settings_folder_button_opens_local_transcripts_directory(self):
        self.ui.show_settings()
        with patch.object(app.os,'startfile') as startfile:
            self.ui.texts_folder_button.invoke()
            startfile.assert_called_once_with(self.home/'Транскрипции')
        self.assertTrue((self.home/'Транскрипции').is_dir())

    def test_missing_google_client_opens_setup_without_browser_or_upload(self):
        with patch('google_auth.GoogleAuth') as auth, patch.object(self.ui,'upload') as upload:
            auth.return_value.status.return_value={'client_configured':False,'connected':False}
            self.ui.connect_drive()
            self.assertTrue(self.ui.auth_setup_visible)
            auth.return_value.connect.assert_not_called()
            upload.assert_not_called()
            self.root.update_idletasks()
            self.assertLessEqual(self.ui.auth_frame.winfo_reqheight(),self.ui.px(560))

    def test_configured_google_client_can_be_replaced_from_settings(self):
        with patch('google_auth.GoogleAuth') as auth:
            auth.return_value.status.return_value={'client_configured':True,'connected':True}
            self.ui.update_drive_status()
            self.ui.show_settings()
            self.ui.auth_settings_button.invoke()
            self.assertTrue(self.ui.auth_setup_visible)
            auth.return_value.connect.assert_not_called()

    def test_open_shared_archive_is_separate_from_meeting_upload(self):
        target = 'https://drive.google.com/drive/folders/archive-root'
        with patch('google_auth.GoogleAuth') as auth, patch('drive_api.prepare_archive') as prepare, \
                patch('drive_api.upload_meeting') as upload, patch.object(app.webbrowser,'open') as browser:
            auth.return_value.status.return_value = {'client_configured': True, 'connected': True}
            prepare.return_value = {'folder_url': target}
            self.ui.update_drive_status()
            self.ui.show_settings()
            self.ui.drive_archive_button.invoke()
            self.ui.poll()
            prepare.assert_called_once()
            self.assertEqual(prepare.call_args.kwargs['home'], self.home)
            upload.assert_not_called()
            browser.assert_called_once_with(target)
            self.assertEqual(self.ui.drive_url, '')
            self.assertEqual(self.ui.state, 'idle')

    def test_google_login_and_cancellation_never_start_upload(self):
        from pipeline import Cancelled
        with patch('google_auth.GoogleAuth') as auth, patch.object(self.ui,'upload') as upload:
            auth.return_value.status.return_value={'client_configured':True,'connected':True}
            auth.return_value.connect.side_effect=lambda **kwargs:kwargs['cancel'].publish(lambda:None)
            self.ui.show_settings()
            self.ui.connect_drive()
            self.assertEqual(self.ui.state,'connecting')
            self.ui.stop()
            self.assertFalse(self.ui.io_cancel.is_set())
            self.assertEqual(self.ui.preference_status.get(),'Вход уже завершён…')
            self.ui.poll()
            self.assertEqual(self.ui.state,'idle')
            upload.assert_not_called()
            self.assertIn('Подключён',self.ui.drive_status.get())
            def cancelled_work(work):
                try: work()
                except Cancelled: self.ui.events.put({'stage':'cancelled'})
            self.ui.background=cancelled_work
            auth.return_value.connect.side_effect=Cancelled()
            self.ui.connect_drive(); self.ui.poll()
            self.assertEqual(self.ui.state,'idle')
            self.assertEqual(self.ui.preference_status.get(),'Вход отменён.')
            upload.assert_not_called()

    def test_manual_upload_passes_frozen_pair_and_opens_only_verified_folder(self):
        video=self.home/'meeting.mkv'; video.write_bytes(b'video')
        folder=self.home/'results'/'paired'; folder.mkdir(parents=True)
        (folder/'transcript.txt').write_text('[ИМЯ_1]',encoding='utf-8')
        (folder/'transcript.json').write_text(json.dumps({'anonymized':True,'status':'complete'}))
        from session_store import save_session,load_session_data
        save_session(self.home,video,folder)
        session=load_session_data(self.home)
        self.ui.source,self.ui.result=str(video),folder
        target='https://drive.google.com/drive/folders/test-folder'
        with patch('google_auth.GoogleAuth') as auth, patch('drive_api.upload_meeting') as upload, patch.object(app.webbrowser,'open') as browser:
            auth.return_value.status.return_value={'client_configured':True,'connected':True}
            upload.return_value={'folder_url':target,'remote_verified':True}
            self.ui.upload(); self.ui.poll()
            self.assertEqual(upload.call_args.kwargs['expected_source_stamp'],session['source_stamp'])
            self.assertEqual(upload.call_args.kwargs['expected_text_sha256'],session['text_sha256'])
            self.assertEqual(self.ui.drive_url,target)
            browser.assert_not_called()
            self.ui.upload()
            upload.assert_called_once()
            browser.assert_called_once_with(target)

    def test_unverified_upload_does_not_report_cloud_success(self):
        self.ui.set_state('uploading')
        self.ui.terminal({'stage':'uploaded','remote_verified':False,'folder_url':'https://drive.google.com/drive/folders/test'})
        self.assertEqual(self.ui.drive_url,'')
        self.assertNotIn('загружены',self.ui.status.get())

    def test_live_window_reopens_and_final_text_replaces_private_draft(self):
        self.ui.processing.begin()
        self.ui.set_state('processing')
        self.assertEqual(str(self.ui.processing_button['state']),'normal')
        self.ui.processing_button.invoke()
        window=self.ui.processing_window
        self.ui.events.put({'stage':'decoded','audio_seconds':60})
        self.ui.events.put({'stage':'text_preview','text':'Иван 89991234567','replace':False})
        self.ui.poll()
        self.assertIn('Иван',window.text.get('1.0','end'))
        self.assertIn('Черновик',window.text_state.get())
        self.assertEqual(str(window.text['state']),'disabled')
        window.hide()
        self.ui.events.put({'stage':'text_preview','text':' продолжение.'})
        self.ui.poll()
        self.ui.show_processing()
        self.assertIs(self.ui.processing_window,window)
        self.assertIn('продолжение.',window.text.get('1.0','end'))
        folder=self.home/'results'/'complete'; folder.mkdir(parents=True)
        sanitized='[ИМЯ_1] [ТЕЛЕФОН_1] продолжение.'
        (folder/'transcript.txt').write_text(sanitized,encoding='utf-8')
        (folder/'transcript.json').write_text(json.dumps({'status':'complete','anonymized':True}))
        self.ui.events.put({'stage':'complete','source':'meeting.mkv','folder':str(folder)})
        self.ui.poll()
        self.assertEqual(window.text.get('1.0','end-1c'),sanitized)
        self.assertEqual(window.percent.get(),'100%')
        self.assertEqual(window.text_state.get(),'Обезличенный текст')
        self.ui.events.put({'stage':'text_preview','text':'late private'})
        self.ui.poll()
        self.assertEqual(window.text.get('1.0','end-1c'),sanitized)

    def test_cancel_clears_raw_preview_immediately_and_diagnostics_never_save_it(self):
        path=self.home/'reports'/'status.json'
        self.ui.args.status_file=str(path)
        self.ui.processing.begin()
        self.ui.set_state('processing')
        self.ui.show_processing()
        self.ui.events.put({'stage':'text_preview','text':'PRIVATE DRAFT'})
        self.ui.poll()
        self.assertNotIn('PRIVATE',path.read_text())
        self.ui.stop()
        self.assertEqual(self.ui.processing_window.text.get('1.0','end-1c'),'')
        self.ui.events.put({'stage':'text_preview','text':'LATE PRIVATE'})
        self.ui.events.put({'stage':'cancelled'})
        self.ui.poll()
        self.assertEqual(self.ui.processing.text,'')
        self.assertLess(self.ui.processing.percent,100)

    def test_failed_and_invalid_completed_result_never_leave_raw_or_claim_anonymized(self):
        status_path=self.home/'reports'/'status.json'
        self.ui.args.status_file=str(status_path)
        for event in ({'stage':'failed','message':'failed'},
                      {'stage':'complete','source':'meeting.mkv','folder':str(self.home/'missing')}):
            self.ui.processing.begin()
            self.ui.set_state('processing')
            self.ui.show_processing()
            self.ui.events.put({'stage':'text_preview','text':'PRIVATE'})
            self.ui.events.put(event)
            self.ui.poll()
            self.assertEqual(self.ui.processing.text,'')
            self.assertFalse(self.ui.processing.anonymized)
            self.assertLess(self.ui.processing.percent,100)
            self.assertEqual(json.loads(status_path.read_text())['stage'],'failed')

    def test_progress_footer_fits_and_reading_earlier_text_does_not_jump(self):
        self.ui.file_mode=True
        self.ui.refresh_controls()
        self.root.update_idletasks()
        self.assertLessEqual(self.ui.main_frame.winfo_reqwidth(),self.ui.width)
        self.ui.processing.begin()
        self.ui.set_state('processing')
        self.ui.show_processing()
        window=self.ui.processing_window
        self.ui.events.put({'stage':'text_preview','text':('Строка текста\n'*300)})
        self.ui.poll(); self.root.update_idletasks()
        window.text.yview_moveto(0)
        self.ui.events.put({'stage':'text_preview','text':'Новая строка\n'})
        self.ui.poll(); self.root.update_idletasks()
        self.assertLess(window.text.yview()[0],.01)
        window.text.yview_moveto(1)
        self.ui.events.put({'stage':'text_preview','text':'Ещё строка\n'})
        self.ui.poll(); self.root.update_idletasks()
        self.assertGreater(window.text.yview()[1],.99)
        self.assertIsNone(window.window.grab_current())

    def test_trimmed_long_preview_keeps_reading_anchor_and_selection(self):
        self.ui.processing.max_chars=6000
        self.ui.processing.begin()
        self.ui.set_state('processing')
        self.ui.show_processing()
        window=self.ui.processing_window
        text=''.join(f'{i:05d} Строка 😀 текста\n' for i in range(700))
        self.ui.events.put({'stage':'text_preview','text':text})
        self.ui.poll(); self.root.update_idletasks()
        window.text.yview_moveto(.45)
        self.root.update_idletasks()
        index=window.text.index('@0,0')
        anchor=window.text.get(index,index+' lineend')
        window.text.tag_add('sel',index,index+' lineend')
        for i in range(5):
            self.ui.events.put({'stage':'text_preview','text':f'Дополнение {i} 😀\n'*10})
            self.ui.poll(); self.root.update_idletasks()
        self.assertEqual(window.text.get('@0,0','@0,0 lineend'),anchor)
        self.assertEqual(window.text.get('sel.first','sel.last'),anchor)
