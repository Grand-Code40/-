"""Offline Drive handoff checks. Every byte written by tests stays on D:."""
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

if importlib.util.find_spec('drive_sync'):
    import drive_sync
else:
    drive_sync = None


TEST_ROOT = Path(r'D:\DrawingAI_runs\meeting-drive-2026-11-02\tests')


class DriveTransferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        TEST_ROOT.mkdir(parents=True, exist_ok=True)

    def setUp(self):
        self.assertIsNotNone(drive_sync, 'The manual Drive handoff module is missing.')
        self.scratch = tempfile.TemporaryDirectory(dir=TEST_ROOT, prefix='transfer-')
        self.addCleanup(self.scratch.cleanup)
        self.base = Path(self.scratch.name)
        self.drive = self.base/'My Drive'
        self.drive.mkdir()
        self.video = self.base/'Private meeting name.mkv'
        self.video.write_bytes(b'video sample\0'*1000)
        self.result = self.base/'results'/'meeting-123'
        self.result.mkdir(parents=True)
        self.text = '\ufeff[00:00:00.000 --> 00:00:02.000] Здравствуйте, [ИМЯ_1].\n'.encode('utf-8')
        (self.result/'transcript.txt').write_bytes(self.text)
        self.metadata = {'status': 'complete', 'anonymized': True, 'text_timestamps': True,
                         'segments': [{'start': 0, 'end': 2, 'text': 'Здравствуйте, [ИМЯ_1].'}]}
        self.write_metadata()
        (self.result/'transcript.srt').write_text('sanitized subtitles', encoding='utf-8')
        (self.result/'private-source.txt').write_text('MUST NEVER BE COPIED', encoding='utf-8')
        discovery = patch.object(drive_sync, 'discover_drive_folders', return_value=[self.drive])
        discovery.start()
        self.addCleanup(discovery.stop)
        cache = patch.object(drive_sync, '_content_cache_path', return_value=self.base/'cache')
        cache.start()
        self.addCleanup(cache.stop)
        local = patch.object(drive_sync, 'LOCAL_STATE_ROOT', self.base/'transfer-state')
        local.start()
        self.addCleanup(local.stop)

    def write_metadata(self):
        (self.result/'transcript.json').write_text(json.dumps(self.metadata), encoding='utf-8')

    def export(self, **kwargs):
        return drive_sync.export_meeting(self.video, self.result, self.drive, **kwargs)

    def test_only_video_and_anonymized_text_are_handed_off(self):
        original_video = self.video.read_bytes()
        events = []
        destination = self.export(emit=events.append)
        self.assertEqual({path.name for path in destination.iterdir()}, {'recording.mkv', 'transcript.txt'})
        self.assertEqual((destination/'recording.mkv').read_bytes(), original_video)
        self.assertEqual((destination/'transcript.txt').read_bytes(), self.text)
        self.assertEqual(self.video.read_bytes(), original_video)
        self.assertEqual((self.result/'transcript.txt').read_bytes(), self.text)
        self.assertNotIn('Private', destination.name)
        self.assertEqual(events[-1]['stage'], 'drive_complete')
        self.assertFalse(events[-1]['remote_verified'])

    def test_saved_pair_expectations_reject_changes_before_worker_starts(self):
        from session_store import source_stamp
        import hashlib
        stamp = source_stamp(self.video)
        digest = hashlib.sha256(self.text).hexdigest()
        self.video.write_bytes(b'a different video before upload worker starts')
        with self.assertRaises(ValueError):
            self.export(expected_source_stamp=stamp,expected_text_sha256=digest)
        self.assertEqual(list(self.drive.iterdir()), [])
        stamp = source_stamp(self.video)
        (self.result/'transcript.txt').write_bytes(b'a different transcript')
        with self.assertRaises(ValueError):
            self.export(expected_source_stamp=stamp,expected_text_sha256=digest)
        self.assertEqual(list(self.drive.iterdir()), [])

    def test_retry_reuses_matching_files_and_same_meeting_folder(self):
        destination = self.export()
        timestamp = (destination/'recording.mkv').stat().st_mtime_ns
        (destination/'transcript.txt').unlink()
        second = self.export()
        self.assertEqual(second, destination)
        self.assertEqual((destination/'recording.mkv').stat().st_mtime_ns, timestamp)
        self.assertEqual(len(list(self.drive.iterdir())), 1)
        self.assertEqual((destination/'transcript.txt').read_bytes(), self.text)

    def test_retry_recovers_a_matching_partial_video(self):
        destination = self.export()
        for path in destination.iterdir():
            path.unlink()
        (destination/'recording.mkv.part').write_bytes(self.video.read_bytes()[:79])
        self.assertEqual(self.export(), destination)
        self.assertEqual((destination/'recording.mkv').read_bytes(), self.video.read_bytes())
        self.assertEqual({p.name for p in destination.iterdir()}, {'recording.mkv', 'transcript.txt'})

    def test_existing_conflicting_file_is_never_replaced(self):
        destination = self.export()
        (destination/'recording.mkv').write_bytes(b'unrelated recording')
        with self.assertRaisesRegex(ValueError, 'совпада|друг|конфликт'):
            self.export()
        self.assertEqual((destination/'recording.mkv').read_bytes(), b'unrelated recording')

    def test_unrelated_extra_file_prevents_export_without_touching_it(self):
        destination = self.export()
        (destination/'notes.txt').write_bytes(b'unrelated notes')
        with self.assertRaises(ValueError):
            self.export()
        self.assertEqual((destination/'notes.txt').read_bytes(), b'unrelated notes')

    def test_mismatching_partial_is_never_overwritten(self):
        destination = self.export()
        (destination/'recording.mkv').unlink()
        (destination/'recording.mkv.part').write_bytes(b'unrelated partial')
        with self.assertRaises(ValueError):
            self.export()
        self.assertEqual((destination/'recording.mkv.part').read_bytes(), b'unrelated partial')

    def test_unfinished_or_not_anonymized_results_never_reach_drive(self):
        for status, anonymized in [('pending', True), ('complete', False), ('complete', 'true')]:
            with self.subTest(status=status, anonymized=anonymized):
                self.metadata.update(status=status, anonymized=anonymized)
                self.write_metadata()
                with self.assertRaises(ValueError):
                    self.export()
                self.assertEqual(list(self.drive.iterdir()), [])

    def test_missing_or_malformed_metadata_is_rejected(self):
        for raw in ['', '{broken', '[]', '{}']:
            with self.subTest(raw=raw):
                (self.result/'transcript.json').write_text(raw, encoding='utf-8')
                with self.assertRaises(ValueError):
                    self.export()
                self.assertEqual(list(self.drive.iterdir()), [])

    def test_plain_local_directory_cannot_be_reported_as_drive(self):
        ordinary = self.base/'ordinary'
        ordinary.mkdir()
        with self.assertRaises(ValueError):
            drive_sync.export_meeting(self.video, self.result, ordinary)
        self.assertEqual(list(ordinary.iterdir()), [])

    def test_drive_subfolder_can_be_selected(self):
        nested = self.drive/'Meetings'
        nested.mkdir()
        destination = drive_sync.export_meeting(self.video, self.result, nested)
        self.assertEqual(destination.parent, nested)

    def test_sources_under_drive_are_rejected_before_copy(self):
        inside = self.drive/'source.mkv'
        inside.write_bytes(b'existing source')
        with self.assertRaises(ValueError):
            drive_sync.export_meeting(inside, self.result, self.drive)
        self.assertEqual(list(self.drive.iterdir()), [inside])

    def test_results_under_drive_are_rejected_before_copy(self):
        inside = self.drive/'result'
        inside.mkdir()
        for name in ('transcript.txt', 'transcript.json'):
            (inside/name).write_bytes((self.result/name).read_bytes())
        with self.assertRaises(ValueError):
            drive_sync.export_meeting(self.video, inside, self.drive)
        self.assertEqual(list(self.drive.iterdir()), [inside])

    def test_audio_is_not_uploaded_when_video_was_requested(self):
        audio = self.base/'audio.wav'
        audio.write_bytes(b'only audio')
        with self.assertRaises(ValueError):
            drive_sync.export_meeting(audio, self.result, self.drive)
        self.assertEqual(list(self.drive.iterdir()), [])

    def test_cancel_before_start_creates_no_files(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(drive_sync.Cancelled):
            self.export(cancel=cancel)
        self.assertEqual(list(self.drive.iterdir()), [])

    def test_cancel_mid_copy_removes_own_partial_and_preserves_sources(self):
        self.video.write_bytes(b'frame'*700_000)
        video_size = self.video.stat().st_size
        cancel = threading.Event()
        def receive(event):
            if event.get('stage') == 'drive_copying' and event.get('copied_bytes', 0) > 0:
                cancel.set()
        with self.assertRaises(drive_sync.Cancelled):
            self.export(cancel=cancel, emit=receive)
        self.assertEqual(list(self.drive.iterdir()), [])
        self.assertEqual(self.video.stat().st_size, video_size)
        self.assertEqual((self.result/'transcript.txt').read_bytes(), self.text)

    def test_source_changed_during_copy_is_not_published(self):
        self.video.write_bytes(b'frame'*700_000)
        changed = False
        def receive(event):
            nonlocal changed
            if not changed and event.get('copied_bytes', 0):
                with self.video.open('ab') as stream:
                    stream.write(b'new data')
                changed = True
        with self.assertRaisesRegex(ValueError, 'измен'):
            self.export(emit=receive)
        self.assertTrue(changed)
        self.assertEqual(list(self.drive.iterdir()), [])

    def test_c_drive_content_cache_blocks_large_transfer(self):
        with patch.object(drive_sync, '_content_cache_path', return_value=Path(r'C:\cache')):
            with self.assertRaisesRegex(ValueError, '(?i)кеш|кэш'):
                self.export()
        self.assertEqual(list(self.drive.iterdir()), [])

    def test_second_simultaneous_transfer_cannot_write_the_same_folder(self):
        attempted = False
        def receive(event):
            nonlocal attempted
            if not attempted and event.get('copied_bytes', 0):
                attempted = True
                with self.assertRaisesRegex(ValueError, 'уже'):
                    self.export()
        destination = self.export(emit=receive)
        self.assertTrue(attempted)
        self.assertEqual((destination/'recording.mkv').read_bytes(), self.video.read_bytes())

    def test_job_control_rejects_cancellation_after_completed_handoff(self):
        control = drive_sync.JobControl()
        cancelled = []
        def receive(event):
            if event['stage'] == 'drive_complete':
                cancelled.append(control.set())
        self.export(cancel=control, emit=receive)
        self.assertEqual(cancelled, [False])


class DriveDiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        TEST_ROOT.mkdir(parents=True, exist_ok=True)

    def setUp(self):
        self.assertIsNotNone(drive_sync, 'The manual Drive handoff module is missing.')

    def test_only_google_volume_my_drive_is_discovered(self):
        with tempfile.TemporaryDirectory(dir=TEST_ROOT, prefix='discovery-') as scratch:
            base = Path(scratch)
            google = base/'google-volume'
            ordinary = base/'ordinary-volume'
            (google/'Мой диск').mkdir(parents=True)
            (ordinary/'My Drive').mkdir(parents=True)
            with patch.object(drive_sync, '_logical_drive_paths', return_value=[ordinary, google]), \
                    patch.object(drive_sync, '_configured_mount_points', return_value=[]), \
                    patch.object(drive_sync, '_volume_label', side_effect=lambda p: 'Google Drive' if p == google else 'Data'):
                self.assertEqual(drive_sync.discover_drive_folders(), [google/'Мой диск'])

    def test_connection_action_does_not_install_or_launch_anything(self):
        with patch.object(drive_sync, 'discover_drive_folders', return_value=[]), \
                patch.object(drive_sync, '_find_drive_executable', return_value=None):
            self.assertEqual(drive_sync.get_connection_action().kind, 'install')
        with patch.object(drive_sync, 'discover_drive_folders', return_value=[]), \
                patch.object(drive_sync, '_find_drive_executable', return_value=Path('GoogleDriveFS.exe')):
            self.assertEqual(drive_sync.get_connection_action().kind, 'sign_in')
        with patch.object(drive_sync, 'discover_drive_folders', return_value=[Path('G:/My Drive')]), \
                patch.object(drive_sync, '_content_cache_path', return_value=TEST_ROOT/'cache'):
            self.assertEqual(drive_sync.get_connection_action().kind, 'select_folder')

    def test_mounted_drive_with_c_cache_routes_back_to_setup(self):
        with patch.object(drive_sync, 'discover_drive_folders', return_value=[Path('G:/My Drive')]), \
                patch.object(drive_sync, '_content_cache_path', return_value=Path('C:/cache')):
            self.assertEqual(drive_sync.get_connection_action().kind, 'sign_in')

    def test_stale_configured_mount_is_not_treated_as_a_connected_drive(self):
        with tempfile.TemporaryDirectory(dir=TEST_ROOT, prefix='stale-mount-') as scratch:
            mount = Path(scratch)
            (mount/'My Drive').mkdir()
            with patch.object(drive_sync, '_logical_drive_paths', return_value=[]), \
                    patch.object(drive_sync, '_configured_mount_points', return_value=[mount]), \
                    patch.object(drive_sync, '_volume_label', return_value='Data'):
                self.assertEqual(drive_sync.discover_drive_folders(), [])


class DriveSetupTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(drive_sync, 'The manual Drive handoff module is missing.')
        TEST_ROOT.mkdir(parents=True, exist_ok=True)
        self.scratch = tempfile.TemporaryDirectory(dir=TEST_ROOT, prefix='setup-')
        self.addCleanup(self.scratch.cleanup)
        self.base = Path(self.scratch.name)

    def test_cancelling_preparation_stops_own_helper_promptly(self):
        helper = self.base/'wait.ps1'
        helper.write_text("param([switch]$Launch)\nWrite-Output '@@{\"stage\":\"ready\"}'\nStart-Sleep -Seconds 30\n", encoding='utf-8')
        cancel = threading.Event()
        def receive(event):
            if event['stage'] == 'ready':
                cancel.set()
        started = time.monotonic()
        with patch.object(drive_sync, 'SETUP_SCRIPT', helper, create=True):
            with self.assertRaises(drive_sync.Cancelled):
                drive_sync.launch_setup(cancel=cancel, emit=receive)
        self.assertLess(time.monotonic() - started, 8)

    def test_cancellation_after_interactive_launch_does_not_abort_helper_finish(self):
        helper = self.base/'finish.ps1'
        marker = self.base/'finished.txt'
        helper.write_text("param([switch]$Launch)\nWrite-Output '@@{\"stage\":\"drive_setup_launching\"}'\n"
                          "Start-Sleep -Milliseconds 300\n"
                          "Set-Content -LiteralPath (Join-Path $PSScriptRoot 'finished.txt') -Value 'complete'\n", encoding='utf-8')
        cancel = threading.Event()
        def receive(event):
            if event['stage'] == 'drive_setup_launching':
                cancel.set()
        with patch.object(drive_sync, 'SETUP_SCRIPT', helper, create=True):
            drive_sync.launch_setup(cancel=cancel, emit=receive)
        self.assertEqual(marker.read_text().strip(), 'complete')


if __name__ == '__main__':
    unittest.main()
