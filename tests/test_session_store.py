import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from pipeline import HOME

SPEC = importlib.util.find_spec('session_store')
if SPEC:
    import session_store


class SessionStoreTests(unittest.TestCase):
    def test_module_exists(self):
        self.assertIsNotNone(SPEC, 'Persistent source/result association is missing')

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_restore_only_matching_unchanged_video_and_anonymized_text(self):
        with tempfile.TemporaryDirectory(dir=HOME/'temp', prefix='session-test-') as tmp:
            home = Path(tmp)
            video = home/'meeting.mkv'; video.write_bytes(b'video source')
            result = home/'results'/'meeting'; result.mkdir(parents=True)
            (result/'transcript.txt').write_text('Обезличенный текст', encoding='utf-8-sig')
            (result/'transcript.json').write_text(json.dumps({'status':'complete','anonymized':True}), encoding='utf-8')
            session_store.save_session(home, video, result)
            restored = session_store.load_session(home)
            self.assertEqual(restored, (video, result))
            stamp = session_store.source_stamp(video)
            video.write_bytes(b'a different video')
            self.assertIsNone(session_store.load_session(home))
            with self.assertRaisesRegex(ValueError, 'изменилось'):
                session_store.save_session(home, video, result, expected_stamp=stamp)

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_rejects_raw_result_and_changed_transcript(self):
        with tempfile.TemporaryDirectory(dir=HOME/'temp', prefix='session-test-') as tmp:
            home = Path(tmp)
            video = home/'meeting.mkv'; video.write_bytes(b'video')
            result = home/'results'/'meeting'; result.mkdir(parents=True)
            (result/'transcript.txt').write_text('text', encoding='utf-8')
            metadata = result/'transcript.json'
            metadata.write_text(json.dumps({'status':'complete','anonymized':False}), encoding='utf-8')
            with self.assertRaises(ValueError):
                session_store.save_session(home, video, result)
            metadata.write_text(json.dumps({'status':'complete','anonymized':True}), encoding='utf-8')
            session_store.save_session(home, video, result)
            for malformed in ([], None, 1, 'text'):
                metadata.write_text(json.dumps(malformed),encoding='utf-8')
                self.assertIsNone(session_store.load_session(home))
            metadata.write_text(json.dumps({'status':'complete','anonymized':True}), encoding='utf-8')
            (result/'transcript.txt').write_text('another transcript', encoding='utf-8')
            self.assertIsNone(session_store.load_session(home))

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_settings_preserve_timestamp_speaker_and_drive_choices(self):
        from preferences import load_settings, save_settings, save_preferences, load_preferences
        with tempfile.TemporaryDirectory(dir=HOME/'temp', prefix='settings-test-') as tmp:
            path = Path(tmp)/'settings.json'
            save_settings(path, {'text_timestamps':False,'speakers':False,'drive_folder':str(Path(tmp)/'Drive')})
            save_preferences(path, True)
            self.assertTrue(load_preferences(path))
            self.assertFalse(load_settings(path)['speakers'])
            self.assertEqual(load_settings(path)['drive_folder'], str(Path(tmp)/'Drive'))
            path.write_text('{broken', encoding='utf-8')
            self.assertTrue(load_settings(path)['text_timestamps'])
            self.assertTrue(load_settings(path)['speakers'])


if __name__ == '__main__':
    unittest.main()
