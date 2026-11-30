"""User workflows: one folder, physical paste, and current-job side panel."""
from pathlib import Path
from contextlib import contextmanager
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import app
from pipeline import HOME


class CurrentProcessingUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.load_private_fonts()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=HOME/'temp', prefix='panel-ui-')
        self.home = Path(self.tmp.name)
        self.home_patch = patch.object(app, 'HOME', self.home)
        self.home_patch.start()
        self.root = tk.Tk()
        self.root.withdraw()
        args = SimpleNamespace(file=None, preview=False, start='00:05:00', autorun=False,
                               exit_after_run=False, status_file=None, no_open=True)
        self.ui = app.App(self.root, args)
        self.pending = []
        self.ui.background = self.pending.append

    def tearDown(self):
        self.ui.progress.stop()
        for timer in self.root.tk.splitlist(self.root.tk.call('after','info')):
            # Cancel the Tcl timer, leaving Python callback deletion to its owner
            # widget's destroy (some timers were registered on the panel frame).
            self.root.tk.call('after','cancel',timer)
        self.root.destroy()
        self.home_patch.stop()
        self.tmp.cleanup()

    @contextmanager
    def animation_clock(self, panel):
        """Run actual scheduled callbacks without depending on CPU/Tk timer jitter."""
        pending = {}
        sequence = 0
        def schedule(milliseconds, callback):
            nonlocal sequence
            sequence += 1
            token = f'animation-{sequence}'
            pending[token] = callback
            return token
        def drain():
            steps = 0
            while pending:
                token = next(iter(pending))
                pending.pop(token)()
                steps += 1
                self.assertLess(steps,100,'Streaming must catch up in bounded steps')
        with patch.object(panel.frame,'winfo_ismapped',return_value=True), \
                patch.object(panel.frame,'after',side_effect=schedule), \
                patch.object(panel.frame,'after_cancel',side_effect=lambda token:pending.pop(token,None)):
            yield drain

    def test_main_folder_button_opens_common_directory_even_while_processing(self):
        self.ui.set_state('processing')
        with patch.object(app.os, 'startfile') as startfile:
            self.ui.main_texts_folder_button.invoke()
        startfile.assert_called_once_with(self.home/'Транскрипции')
        self.assertTrue((self.home/'Транскрипции').is_dir())
        self.assertFalse(self.ui.settings_visible)

    def test_paste_replaces_selection_in_english_and_russian_layout_without_submitting(self):
        self.ui.choose_youtube()
        entry = self.ui.youtube_entry
        self.assertTrue(entry.bind('<Control-KeyPress>'))
        for keysym in ('v', 'V', 'Cyrillic_em', 'Cyrillic_EM'):
            with self.subTest(keysym=keysym):
                self.ui.youtube_url.set('old text')
                entry.selection_range(0, 'end')
                with patch.object(entry, 'clipboard_get', return_value='https://youtu.be/jNQXAC9IVRw'):
                    result = self.ui.youtube_keypress(SimpleNamespace(state=4, keycode=86, keysym=keysym))
                self.assertEqual(result, 'break')
                self.assertEqual(self.ui.youtube_url.get(), 'https://youtu.be/jNQXAC9IVRw')
                self.assertEqual(self.pending, [])
        self.assertIsNone(self.ui.youtube_keypress(SimpleNamespace(state=4, keycode=67, keysym='c')))

    def test_paste_button_and_empty_clipboard_keep_dialog_usable(self):
        self.ui.choose_youtube()
        with patch.object(self.ui.youtube_entry, 'clipboard_get', return_value='https://youtu.be/jNQXAC9IVRw'):
            self.ui.youtube_paste_button.invoke()
        self.assertEqual(self.ui.youtube_url.get(), 'https://youtu.be/jNQXAC9IVRw')
        with patch.object(self.ui.youtube_entry, 'clipboard_get', side_effect=tk.TclError('no text')):
            self.ui.youtube_paste_button.invoke()
        self.assertTrue(self.ui.youtube_error.get())
        self.assertEqual(self.ui.youtube_url.get(), 'https://youtu.be/jNQXAC9IVRw')

    def test_ctrl_v_inserts_the_link_when_the_youtube_paste_button_has_focus(self):
        self.root.deiconify()
        self.root.update()
        self.ui.choose_youtube()
        self.root.update()
        entry = self.ui.youtube_entry
        button = self.ui.youtube_paste_button
        button.focus_force()
        self.root.update()
        self.assertIs(self.root.focus_get(), button)

        link = 'https://youtu.be/jNQXAC9IVRw'
        with patch.object(entry, 'clipboard_get', return_value=link) as clipboard:
            button.event_generate('<Control-KeyPress>', keycode=86)
        clipboard.assert_called_once_with()
        self.assertEqual(entry.get(), link)
        self.assertIs(self.root.focus_get(), entry)
        self.assertEqual(self.pending, [])

    def test_youtube_submission_clears_previous_result_before_download(self):
        self.ui.result = self.home/'previous-result'
        self.ui.processing.finish('OLD CACHED TEXT')
        self.ui.drive_url = 'https://drive.google.com/old'
        self.ui.show_processing()
        self.ui.start_youtube('https://youtu.be/jNQXAC9IVRw')
        panel = self.ui.processing_window
        self.assertEqual(panel.text.get('1.0', 'end-1c'), '')
        self.assertIsNone(self.ui.result)
        self.assertEqual(self.ui.processing.source, 'YouTube_jNQXAC9IVRw')
        self.assertEqual(self.ui.processing.stage, 'youtube_loading')
        self.assertFalse(self.ui.processing.anonymized)
        self.assertEqual(self.ui.drive_url, '')
        self.ui.events.put({'stage':'youtube_downloading', 'downloaded_bytes':50, 'total_bytes':100})
        self.ui.poll()
        self.assertIn('50%', panel.stage.get())
        self.assertNotEqual(panel.percent.get(), '100%')
        self.ui.events.put({'stage':'failed', 'message':'network'})
        self.ui.poll()
        self.assertEqual(self.ui.processing.stage, 'failed')
        self.assertNotIn('OLD', panel.text.get('1.0', 'end'))

    def test_preview_is_embedded_and_can_hide_without_stopping(self):
        self.ui.processing.begin()
        self.ui.set_state('processing')
        with patch.object(self.root,'geometry',wraps=self.root.geometry) as geometry:
            self.ui.show_processing()
            requested = geometry.call_args.args[0]
        panel = self.ui.processing_window
        self.root.update_idletasks()
        self.assertIs(panel.text.winfo_toplevel(), self.root)
        self.assertTrue(self.ui.processing_visible)
        self.assertGreater(int(requested.split('x')[0]), self.ui.width)
        with patch.object(self.root,'geometry',wraps=self.root.geometry) as geometry:
            panel.hide()
            requested = geometry.call_args.args[0]
        self.root.update_idletasks()
        self.assertEqual(int(requested.split('x')[0]), self.ui.width)
        self.assertEqual(self.ui.state, 'processing')
        self.assertFalse(self.ui.cancel.is_set())
        self.ui.show_processing()
        self.assertIs(panel, self.ui.processing_window)

    def test_history_contains_stage_labels_only_and_resets_for_next_source(self):
        self.ui.start_youtube('https://youtu.be/jNQXAC9IVRw')
        self.ui.events.put({'stage':'youtube_processing', 'source':'YouTube_jNQXAC9IVRw', 'speakers':True})
        self.ui.events.put({'stage':'decoded', 'audio_seconds':60})
        self.ui.events.put({'stage':'text_preview', 'text':'PRIVATE DRAFT'})
        self.ui.events.put({'stage':'privacy_loading'})
        self.ui.poll()
        self.ui.show_processing()
        history = self.ui.processing_window.log.get('1.0', 'end')
        self.assertIn('YouTube', history)
        self.assertIn('обезлич', history)
        self.assertNotIn('PRIVATE', history)
        self.ui.stop()
        self.ui.events.put({'stage':'cancelled'})
        self.ui.poll()
        self.ui.start_youtube('https://youtu.be/abcdefghijk')
        self.assertNotIn('обезлич', self.ui.processing_window.log.get('1.0', 'end'))
        self.assertEqual(self.ui.processing_window.text.get('1.0', 'end-1c'), '')

    def test_pending_stream_cannot_reappear_after_anonymization_or_new_job(self):
        self.ui.processing.begin()
        self.ui.set_state('processing')
        self.ui.show_processing()
        panel = self.ui.processing_window
        with self.animation_clock(panel) as drain:
            self.ui.events.put({'stage':'text_preview', 'text':'PRIVATE words ' * 70})
            self.ui.poll()
            initial = panel.text.get('1.0', 'end-1c')
            self.assertTrue(initial)
            self.assertLess(len(initial), len(self.ui.processing.text))
            self.ui.processing.finish('[ИМЯ_1]')
            self.ui.render_processing()
            drain()
            self.assertEqual(panel.text.get('1.0', 'end-1c'), '[ИМЯ_1]')
            self.ui.processing.begin()
            self.ui.render_processing()
            self.assertEqual(panel.text.get('1.0', 'end-1c'), '')

    def test_stream_completes_then_cancel_clears_pending_characters(self):
        self.ui.processing.begin()
        self.ui.set_state('processing')
        self.ui.show_processing()
        panel = self.ui.processing_window
        with self.animation_clock(panel) as drain:
            self.ui.events.put({'stage':'text_preview','text':'Новый фрагмент. ' * 80})
            self.ui.poll()
            drain()
            self.assertEqual(panel.text.get('1.0','end-1c'),self.ui.processing.text)
            self.ui.events.put({'stage':'text_preview','text':'Личные данные. ' * 80})
            self.ui.poll()
            self.ui.stop()
            drain()
            self.assertEqual(panel.text.get('1.0','end-1c'),'')

    def test_settings_temporarily_hide_panel_and_restore_current_preview(self):
        self.ui.show_processing()
        panel = self.ui.processing_window
        self.ui.show_settings()
        self.assertEqual(panel.frame.winfo_manager(),'')
        self.assertTrue(self.ui.processing_visible)
        self.ui.show_main()
        self.assertEqual(panel.frame.winfo_manager(),'grid')
        self.assertIs(panel.text.winfo_toplevel(),self.root)

    def test_late_download_events_after_stop_cannot_restore_stage_or_text(self):
        self.ui.start_youtube('https://youtu.be/jNQXAC9IVRw')
        self.ui.show_processing()
        self.ui.stop()
        for event in ({'stage':'youtube_downloading','downloaded_bytes':100,'total_bytes':100},
                      {'stage':'youtube_processing','source':'OLD','speakers':True},
                      {'stage':'text_preview','text':'OLD PRIVATE'}):
            self.ui.events.put(event)
        self.ui.poll()
        self.assertEqual(self.ui.processing.stage,'stopping')
        self.assertEqual(self.ui.processing.text,'')
        self.assertEqual(self.ui.processing.source,'YouTube_jNQXAC9IVRw')

    def test_expansion_preserves_absolute_position_on_monitor_left_and_above_primary(self):
        def monitor_info(handle, pointer):
            info = pointer._obj
            info.work.left, info.work.top = -1920, -1080
            info.work.right, info.work.bottom = 0, 0
            return 1
        user32 = SimpleNamespace(MonitorFromWindow=Mock(return_value=1),
                                 GetMonitorInfoW=Mock(side_effect=monitor_info))
        with patch.object(app.ctypes.windll,'user32',user32), \
                patch.object(self.root,'winfo_x',return_value=-1850), \
                patch.object(self.root,'winfo_y',return_value=-1000), \
                patch.object(self.root,'geometry',wraps=self.root.geometry) as geometry:
            self.ui.show_processing()
        # DPI can require clamping toward the monitor's top-left. Both resulting
        # positions must remain absolute negative coordinates, not edge offsets.
        size, x, y = geometry.call_args.args[0].split('+')
        width, height = map(int,size.split('x'))
        x, y = int(x), int(y)
        self.assertLess(x,0)
        self.assertLess(y,0)
        self.assertGreaterEqual(x,-1920)
        self.assertGreaterEqual(y,-1080)
        self.assertLessEqual(x+width,0)
        self.assertLessEqual(y+height,0)


if __name__ == '__main__':
    unittest.main()
