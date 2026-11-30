import unittest

from processing_progress import ProcessingProgress, safe_status_event


class ProcessingProgressTests(unittest.TestCase):
    def test_audio_progress_uses_processed_fraction_not_character_guess(self):
        progress=ProcessingProgress()
        progress.begin()
        progress.update({'stage':'decoded','audio_seconds':60})
        progress.update({'stage':'transcribing','progress':0.0,'estimated':False})
        progress.update({'stage':'text_preview','text':'Очень много текста. '*500})
        self.assertEqual(progress.percent,20)
        progress.update({'stage':'transcribing','progress':.5,'estimated':False})
        self.assertEqual(progress.percent,47.5)
        progress.update({'stage':'transcribing','progress':1.,'estimated':False})
        self.assertEqual(progress.percent,75)

    def test_stream_retry_and_final_replacement(self):
        progress = ProcessingProgress()
        progress.begin()
        progress.update({'stage':'decoded','audio_seconds':60})
        progress.update({'stage':'transcribing','progress':0.0})
        progress.update({'stage':'text_preview','text':'Меня зовут Иван. ','replace':False})
        self.assertFalse(progress.anonymized)
        self.assertEqual(progress.text,'Меня зовут Иван. ')
        self.assertGreater(progress.percent,20)
        previous = progress.percent
        progress.update({'stage':'text_preview','text':'','replace':True})
        self.assertEqual(progress.text,'')
        self.assertGreaterEqual(progress.percent,previous)
        progress.update({'stage':'text_preview','text':'Меня зовут Иван.'})
        progress.update({'stage':'transcribing','progress':1.0})
        self.assertEqual(progress.percent,75)
        progress.update({'stage':'anonymizing','current':2,'total':2})
        self.assertLess(progress.percent,100)
        self.assertFalse(progress.anonymized)
        progress.finish('Меня зовут [ИМЯ_1].')
        self.assertEqual(progress.text,'Меня зовут [ИМЯ_1].')
        self.assertTrue(progress.anonymized)
        self.assertEqual(progress.percent,100)
        progress.update({'stage':'text_preview','text':' late raw'})
        self.assertNotIn('raw',progress.text)

    def test_tail_is_bounded_but_character_estimate_uses_all_received_text(self):
        progress = ProcessingProgress(max_chars=12)
        progress.begin()
        progress.update({'stage':'decoded','audio_seconds':60})
        for text in ('abcdefghijkl','mnopqrstuvwxyz'):
            progress.update({'stage':'text_preview','text':text})
        self.assertEqual(progress.text,'opqrstuvwxyz')
        self.assertEqual(progress.received_chars,26)
        self.assertTrue(progress.truncated)
        self.assertGreater(progress.percent,20)
        progress.finish('anonymized')
        self.assertFalse(progress.truncated)
        self.assertEqual(progress.text,'anonymized')

    def test_failure_and_cancel_erase_draft_and_ignore_late_events(self):
        for phase in ('failed','cancelled','stopping'):
            with self.subTest(phase=phase):
                progress = ProcessingProgress()
                progress.begin()
                progress.update({'stage':'text_preview','text':'private'})
                progress.abort(phase)
                progress.update({'stage':'text_preview','text':'private again'})
                self.assertEqual(progress.text,'')
                self.assertFalse(progress.anonymized)
                self.assertLess(progress.percent,100)

    def test_diagnostic_allowlist_never_contains_transcript_or_arbitrary_messages(self):
        secret = 'Иван 89991234567'
        for stage in ('text_preview','failed','transcribing','complete'):
            event={'stage':stage,'text':secret,'message':secret,'raw':secret,
                   'current':1,'total':3,'seconds':12,'audio_seconds':60}
            safe=safe_status_event(event)
            self.assertNotIn(secret,str(safe))
            self.assertEqual(safe['stage'],stage)
        self.assertEqual(safe_status_event({'stage':'text_preview','text':secret}),
                         {'stage':'text_preview'})

    def test_long_stream_has_bounded_display_lines_without_lost_words(self):
        progress=ProcessingProgress()
        progress.begin()
        text='Длинный разговор без абзацев 😀. '*3500
        for start in range(0,len(text),264):
            progress.update({'stage':'text_preview','text':text[start:start+264]})
        self.assertEqual(progress.text.split(),text.split())
        self.assertEqual(progress.received_chars,len(text))
        self.assertLessEqual(max(map(len,progress.text.splitlines())),1000)

    def test_speaker_preview_is_still_raw_and_only_clears_pending_labels(self):
        progress=ProcessingProgress()
        progress.begin(speakers=True)
        self.assertTrue(progress.speakers_pending)
        progress.update({'stage':'text_preview','text':'Черновик'})
        self.assertTrue(progress.speakers_pending)
        progress.update({'stage':'aligning'})
        progress.update({'stage':'text_preview','text':'Спикер 1: Черновик',
                         'replace':True,'speakers_ready':True})
        self.assertFalse(progress.speakers_pending)
        self.assertFalse(progress.anonymized)
        self.assertLess(progress.percent,100)


if __name__ == '__main__':
    unittest.main()
