import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from pipeline import HOME
from preferences import load_settings, save_settings
from session_store import load_session_data, save_session
from transcribe import write_outputs

SPEC = importlib.util.find_spec('result_exports')
if SPEC:
    import result_exports


class ResultExportsTests(unittest.TestCase):
    def test_local_result_publisher_exists(self):
        self.assertIsNotNone(SPEC, 'Ready results need local export and formatting without ASR')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=HOME/'temp', prefix='exports-')
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.source = self.home/'Встреча.mkv'
        self.source.write_bytes(b'video')
        self.result = self.home/'results'/'meeting_20261102_161817_aabbccdd'
        self.result.mkdir(parents=True)
        self.segments = [{'start': 0, 'end': 2, 'text': 'Здравствуйте, [ИМЯ_1].', 'speaker': 1},
                         {'start': 2, 'end': 3, 'text': 'Добрый день.', 'speaker': 2}]
        self.metadata = {'status': 'complete', 'anonymized': True,
                         'text_timestamps': True, 'speakers': True}
        write_outputs(self.result, self.segments, self.metadata)
        save_session(self.home, self.source, self.result)

    def publish(self, timestamps=False, speakers=True, **kwargs):
        return result_exports.publish_result(self.home, self.source, self.result,
                                             text_timestamps=timestamps, speakers=speakers, **kwargs)

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_reformat_updates_both_txt_files_and_frozen_session_only(self):
        before = {name: (self.result/name).read_bytes() for name in ('transcript.json', 'transcript.srt')}
        session = load_session_data(self.home)
        output = self.publish()
        expected = 'Спикер 1: Здравствуйте, [ИМЯ_1].\n\nСпикер 2: Добрый день.\n'
        self.assertEqual(output.text, expected)
        self.assertEqual(output.path.parent, self.home/'Транскрипции')
        self.assertTrue(output.path.name.startswith('Встреча'))
        self.assertEqual(output.path.read_text(encoding='utf-8-sig'), expected)
        self.assertEqual((self.result/'transcript.txt').read_text(encoding='utf-8-sig'), expected)
        restored = load_session_data(self.home)
        self.assertEqual(restored['source_stamp'], session['source_stamp'])
        self.assertNotEqual(restored['text_sha256'], session['text_sha256'])
        self.assertEqual(restored['text_sha256'], hashlib.sha256(output.path.read_bytes()).hexdigest())
        for name, content in before.items():
            self.assertEqual((self.result/name).read_bytes(), content)
        manifest = json.loads((self.result/'text-export.json').read_text(encoding='utf-8'))
        self.assertFalse(manifest['text_timestamps'])
        self.assertTrue(json.loads(before['transcript.json'])['text_timestamps'])

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_repeated_format_and_speaker_toggles_keep_one_export_and_restore_stored_ids(self):
        first = self.publish()
        hidden = self.publish(timestamps=True, speakers=False)
        self.assertEqual(hidden.text, '[00:00:00.000 --> 00:00:02.000] Здравствуйте, [ИМЯ_1].\n'
                                     '[00:00:02.000 --> 00:00:03.000] Добрый день.\n')
        restored = self.publish()
        self.assertEqual(first.path, hidden.path)
        self.assertEqual(restored.path, first.path)
        self.assertIn('Спикер 2:', restored.text)
        self.assertEqual(list(first.path.parent.glob('*.txt')), [first.path])

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_enabling_missing_speakers_never_invents_ids_or_blocks_timestamps(self):
        segments = [{k: v for k, v in segment.items() if k != 'speaker'} for segment in self.segments]
        write_outputs(self.result, segments, {**self.metadata, 'speakers': False})
        save_session(self.home, self.source, self.result)
        output = self.publish(speakers=True)
        self.assertFalse(output.speakers_available)
        self.assertNotIn('Спикер', output.text)
        self.assertEqual(output.text, 'Здравствуйте, [ИМЯ_1]. Добрый день.\n')

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_user_edited_local_copy_is_preserved_and_new_managed_copy_is_stable(self):
        first = self.publish()
        first.path.write_text('Мои исправления', encoding='utf-8')
        second = self.publish(timestamps=True)
        self.assertTrue(second.preserved_edit)
        self.assertNotEqual(first.path, second.path)
        self.assertEqual(first.path.read_text(encoding='utf-8'), 'Мои исправления')
        self.assertEqual(self.publish().path, second.path)
        self.assertEqual(len(list(first.path.parent.glob('*.txt'))), 2)

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_edit_after_ownership_check_is_not_adopted_or_overwritten(self):
        first = self.publish(timestamps=True)
        canonical = (self.result/'transcript.txt').read_bytes()
        original_read = result_exports._read
        edited = False
        def edit_after_read(path):
            nonlocal edited
            content = original_read(path)
            if path == first.path and not edited:
                first.path.write_text('Concurrent user edit', encoding='utf-8')
                edited = True
            return content
        with patch.object(result_exports, '_read', side_effect=edit_after_read):
            with self.assertRaises(ValueError):
                self.publish()
        self.assertEqual(first.path.read_text(encoding='utf-8'), 'Concurrent user edit')
        self.assertEqual((self.result/'transcript.txt').read_bytes(), canonical)
        self.assertIsNotNone(load_session_data(self.home))
        retried = self.publish()
        self.assertTrue(retried.preserved_edit)
        self.assertNotEqual(retried.path, first.path)

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_new_export_name_never_adopts_a_concurrently_created_file(self):
        original_unused = result_exports._unused_export
        appeared = []
        def create_after_selection(directory, stem):
            path = original_unused(directory, stem)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('Another user file', encoding='utf-8')
            appeared.append(path)
            return path
        with patch.object(result_exports, '_unused_export', side_effect=create_after_selection):
            with self.assertRaises(ValueError):
                self.publish()
        self.assertEqual(appeared[0].read_text(encoding='utf-8'), 'Another user file')
        self.assertIsNotNone(load_session_data(self.home))
        self.assertNotEqual(self.publish().path, appeared[0])

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_user_edited_canonical_text_is_never_overwritten_or_repaired_into_session(self):
        (self.result/'transcript.txt').write_text('Ручная правка', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual((self.result/'transcript.txt').read_text(encoding='utf-8'), 'Ручная правка')
        self.assertIsNone(load_session_data(self.home))
        self.assertFalse((self.home/'Транскрипции').exists())

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_changed_source_never_gets_new_frozen_association(self):
        original_session = (self.home/'state'/'last-session.json').read_bytes()
        self.source.write_bytes(b'replaced video')
        output = self.publish()
        self.assertFalse(output.paired)
        self.assertIsNone(load_session_data(self.home))
        self.assertEqual((self.home/'state'/'last-session.json').read_bytes(), original_session)

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_reformat_never_adopts_an_externally_replaced_session_snapshot(self):
        first = self.publish(timestamps=True)
        original_text = first.path.read_bytes()
        other_source = self.home/'other.mkv'
        other_source.write_bytes(b'other video')
        other_result = self.home/'results'/'other'
        other_result.mkdir()
        write_outputs(other_result, self.segments, self.metadata)
        save_session(self.home, other_source, other_result)
        newer_session = (self.home/'state'/'last-session.json').read_bytes()
        save_session(self.home, self.source, self.result)
        original_load = result_exports.load_session_data
        def save_newer_session(home):
            previous = original_load(home)
            # Simulate an external writer that does not follow the app's lock.
            (home/'state'/'last-session.json').write_bytes(newer_session)
            return previous
        with patch.object(result_exports, 'load_session_data', side_effect=save_newer_session):
            with self.assertRaises(ValueError):
                self.publish()
        self.assertEqual(first.path.read_bytes(), original_text)
        self.assertEqual(load_session_data(self.home)['result'], other_result)
        self.assertFalse(self.publish().paired)
        self.assertEqual(load_session_data(self.home)['result'], other_result)

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_other_window_saves_new_session_after_active_publication_without_stale_journal(self):
        self.publish(timestamps=True)
        other_source = self.home/'other.mkv'
        other_source.write_bytes(b'other video')
        other_result = self.home/'results'/'other'
        other_result.mkdir()
        write_outputs(other_result, self.segments, self.metadata)
        committed_text, saving_session, saved_session = (threading.Event() for _ in range(3))
        errors = []
        original_replace = result_exports.os.replace
        def save_other_session():
            try:
                if not committed_text.wait(5):
                    raise TimeoutError('test synchronization')
                saving_session.set()
                save_session(self.home, other_source, other_result)
            except Exception as error:
                errors.append(error)
            finally:
                saved_session.set()
        def pause_during_commit(source, destination):
            replaced = original_replace(source, destination)
            if Path(destination) == self.result/'transcript.txt':
                committed_text.set()
                if not saving_session.wait(5):
                    raise TimeoutError('test synchronization')
                # The old uncoordinated writer finishes here; a shared lock
                # makes it wait for this publication to release the lock.
                saved_session.wait(.25)
            return replaced
        with patch.object(result_exports.os, 'replace', side_effect=pause_during_commit):
            thread = threading.Thread(target=save_other_session)
            thread.start()
            try:
                self.publish()
            except Exception as error:
                errors.append(error)
            finally:
                thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(load_session_data(self.home)['result'], other_result)
        result_exports.recover_exports(self.home)
        output = result_exports.publish_result(self.home, other_source, other_result, text_timestamps=False)
        self.assertTrue(output.paired)
        self.assertEqual(load_session_data(self.home)['result'], other_result)
        self.assertEqual(list((self.home/'temp').glob('text-publish-*')), [])

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_new_session_cannot_invalidate_undo_state_after_interrupted_publication(self):
        first = self.publish(timestamps=True)
        other_source = self.home/'other.mkv'; other_source.write_bytes(b'other video')
        other_result = self.home/'results'/'other'; other_result.mkdir()
        write_outputs(other_result, self.segments, self.metadata)
        original_replace = result_exports.os.replace
        def interrupt_after_text(source, destination):
            if Path(destination) == first.path:
                raise KeyboardInterrupt()
            return original_replace(source, destination)
        with patch.object(result_exports.os, 'replace', side_effect=interrupt_after_text):
            with self.assertRaises(KeyboardInterrupt):
                self.publish()
        with self.assertRaises(OSError):
            save_session(self.home, other_source, other_result)
        result_exports.recover_exports(self.home)
        save_session(self.home, other_source, other_result)
        self.assertEqual(load_session_data(self.home)['result'], other_result)
        output = result_exports.publish_result(self.home, other_source, other_result, text_timestamps=False)
        self.assertTrue(output.paired)

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_invalid_raw_or_malformed_segments_publish_nothing(self):
        invalid = [[], {'status': 'complete', 'anonymized': False, 'segments': self.segments},
                   {**self.metadata, 'segments': [{'start': float('nan'), 'end': 2, 'text': 'text'}]},
                   {**self.metadata, 'segments': [{'start': 0, 'end': -1, 'text': 'text'}]},
                   {**self.metadata, 'segments': [{'start': 0, 'end': 1, 'text': 12}]},
                   {**self.metadata, 'segments': [{'start': 0, 'end': 1, 'text': 'text', 'speaker': 'Имя'}]}]
        original = (self.result/'transcript.txt').read_bytes()
        for payload in invalid:
            with self.subTest(payload=type(payload).__name__):
                (self.result/'transcript.json').write_text(json.dumps(payload), encoding='utf-8')
                with self.assertRaises(ValueError):
                    self.publish()
                self.assertEqual((self.result/'transcript.txt').read_bytes(), original)
                self.assertFalse((self.home/'Транскрипции').exists())

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_settings_write_failure_rolls_back_text_export_and_session(self):
        save_settings(self.home/'settings.json', {'text_timestamps': True, 'speakers': True})
        first = self.publish(timestamps=True)
        paths = [self.result/'transcript.txt', first.path, self.result/'text-export.json',
                 self.home/'state'/'last-session.json', self.home/'settings.json']
        before = {path: path.read_bytes() for path in paths}
        original_replace = result_exports.os.replace
        def fail_settings(source, destination):
            if Path(destination) == self.home/'settings.json':
                raise PermissionError('locked settings')
            return original_replace(source, destination)
        with patch.object(result_exports.os, 'replace', side_effect=fail_settings):
            with self.assertRaises(OSError):
                self.publish(settings={'text_timestamps': False, 'speakers': True, 'drive_folder': ''})
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        self.assertIsNotNone(load_session_data(self.home))
        self.assertTrue(load_settings(self.home/'settings.json')['text_timestamps'])

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_interrupted_publish_is_recovered_before_session_restore(self):
        first = self.publish(timestamps=True)
        original_replace = result_exports.os.replace
        def interrupt_after_text(source, destination):
            if Path(destination) == first.path:
                raise KeyboardInterrupt()
            return original_replace(source, destination)
        with patch.object(result_exports.os, 'replace', side_effect=interrupt_after_text):
            with self.assertRaises(KeyboardInterrupt):
                self.publish()
        result_exports.recover_exports(self.home)
        self.assertIsNotNone(load_session_data(self.home))
        self.assertEqual((self.result/'transcript.txt').read_bytes(), first.path.read_bytes())
        self.assertIn('[00:00:00.000', first.path.read_text(encoding='utf-8-sig'))
        self.assertEqual(list((self.home/'temp').glob('text-publish-*')), [])

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_recovery_preserves_local_edit_rolls_back_pair_and_retires_conflict_journal(self):
        first = self.publish(timestamps=True)
        original_text = (self.result/'transcript.txt').read_bytes()
        original_replace = result_exports.os.replace
        def interrupt_after_text(source, destination):
            if Path(destination) == first.path:
                raise KeyboardInterrupt()
            return original_replace(source, destination)
        with patch.object(result_exports.os, 'replace', side_effect=interrupt_after_text):
            with self.assertRaises(KeyboardInterrupt):
                self.publish()
        first.path.write_text('Моя правка после сбоя', encoding='utf-8')
        try:
            result_exports.recover_exports(self.home)
        except ValueError:
            self.fail('An edited local copy must not block rollback of the remaining files')
        self.assertEqual(first.path.read_text(encoding='utf-8'), 'Моя правка после сбоя')
        self.assertEqual((self.result/'transcript.txt').read_bytes(), original_text)
        self.assertIsNotNone(load_session_data(self.home))
        self.assertEqual(list((self.home/'temp').glob('text-publish-*')), [])
        archives = list((self.home/'temp'/'recovery-conflicts').glob('*/transaction.json'))
        self.assertEqual(len(archives), 1)
        self.assertTrue(any(path.read_bytes() == original_text for path in archives[0].parent.glob('*.old')))
        retried = self.publish()
        self.assertTrue(retried.preserved_edit)
        self.assertNotEqual(retried.path, first.path)
        self.assertIsNotNone(load_session_data(self.home))

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_recovery_preserves_canonical_edit_without_blocking_other_results(self):
        first = self.publish(timestamps=True)
        original_replace = result_exports.os.replace
        def interrupt_after_text(source, destination):
            if Path(destination) == first.path:
                raise KeyboardInterrupt()
            return original_replace(source, destination)
        with patch.object(result_exports.os, 'replace', side_effect=interrupt_after_text):
            with self.assertRaises(KeyboardInterrupt):
                self.publish()
        (self.result/'transcript.txt').write_text('Ручная правка служебного текста', encoding='utf-8')
        try:
            result_exports.recover_exports(self.home)
        except ValueError:
            self.fail('A canonical edit must be isolated to that result, not block every export')
        self.assertEqual((self.result/'transcript.txt').read_text(encoding='utf-8'), 'Ручная правка служебного текста')
        with self.assertRaisesRegex(ValueError, 'вручную'):
            self.publish()
        other_source = self.home/'other.mkv'; other_source.write_bytes(b'other video')
        other_result = self.home/'results'/'other'; other_result.mkdir()
        write_outputs(other_result, self.segments, self.metadata)
        save_session(self.home, other_source, other_result)
        output = result_exports.publish_result(self.home, other_source, other_result, text_timestamps=False)
        self.assertTrue(output.paired)
        self.assertEqual(load_session_data(self.home)['result'], other_result)
        self.assertEqual(list((self.home/'temp').glob('text-publish-*')), [])

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_recovery_preserves_settings_saved_by_another_window_after_interruption(self):
        save_settings(self.home/'settings.json', {'text_timestamps': True, 'speakers': True})
        first = self.publish(timestamps=True)
        original_replace = result_exports.os.replace
        def interrupt_after_text(source, destination):
            if Path(destination) == first.path:
                raise KeyboardInterrupt()
            return original_replace(source, destination)
        with patch.object(result_exports.os, 'replace', side_effect=interrupt_after_text):
            with self.assertRaises(KeyboardInterrupt):
                self.publish(settings={'text_timestamps': False, 'speakers': True, 'drive_folder': ''})
        save_settings(self.home/'settings.json', {'text_timestamps': True, 'speakers': False, 'drive_folder': ''})
        try:
            result_exports.recover_exports(self.home)
        except ValueError:
            self.fail('Concurrent settings must be preserved without leaving a blocking journal')
        self.assertFalse(load_settings(self.home/'settings.json')['speakers'])
        self.assertIsNotNone(load_session_data(self.home))
        self.assertEqual(list((self.home/'temp').glob('text-publish-*')), [])
        self.assertTrue(self.publish(speakers=False).paired)

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_interrupted_journal_write_leaves_previous_files_recoverable(self):
        first = self.publish(timestamps=True)
        paths = [self.result/'transcript.txt', first.path, self.result/'text-export.json',
                 self.home/'state'/'last-session.json']
        before = {path: path.read_bytes() for path in paths}
        original_write = result_exports._write
        def torn_journal(path, content):
            if path.name.startswith('transaction.'):
                path.write_bytes(b'{')
                raise KeyboardInterrupt()
            return original_write(path, content)
        with patch.object(result_exports, '_write', side_effect=torn_journal):
            with self.assertRaises(KeyboardInterrupt):
                self.publish()
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        try:
            result_exports.recover_exports(self.home)
        except ValueError:
            self.fail('Incomplete journal preparation must not block recovery')
        self.assertIsNotNone(load_session_data(self.home))
        self.assertEqual(list((self.home/'temp').glob('text-publish-*')), [])
        self.assertNotIn('[00:00:00.000', self.publish().text)

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_another_app_cannot_recover_an_active_publication(self):
        first = self.publish(timestamps=True)
        original_replace = result_exports.os.replace
        entered, release = threading.Event(), threading.Event()
        errors = []
        def wait_before_commit(source, destination):
            if Path(destination) == self.result/'transcript.txt':
                entered.set()
                if not release.wait(5):
                    raise TimeoutError('test synchronization')
            return original_replace(source, destination)
        def publish():
            try:
                self.publish()
            except Exception as error:
                errors.append(error)
        with patch.object(result_exports.os, 'replace', side_effect=wait_before_commit):
            thread = threading.Thread(target=publish)
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                with self.assertRaises(OSError):
                    result_exports.recover_exports(self.home)
            finally:
                release.set()
                thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertIsNotNone(load_session_data(self.home))
        self.assertNotIn('[00:00:00.000', first.path.read_text(encoding='utf-8-sig'))


if __name__ == '__main__':
    unittest.main()
