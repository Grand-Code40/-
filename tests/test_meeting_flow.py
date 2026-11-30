import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.find_spec('meeting_flow')
if SPEC:
    from meeting_flow import finalize_recording


class Recorder:
    def __init__(self, fail=False):
        self.calls = []; self.fail = fail
    def stop(self):
        self.calls.append('stop')
        if self.fail:
            raise RuntimeError('Не удалось сохранить запись')
        return Path('D:/meeting.mkv')
    def close(self):
        self.calls.append('close')


class MeetingFlowTests(unittest.TestCase):
    def test_flow_available(self):
        self.assertIsNotNone(SPEC, 'Recording finalization flow is missing')

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_transcribes_only_after_recording_is_closed(self):
        recorder = Recorder()
        def convert(source):
            self.assertEqual(recorder.calls, ['stop','close'])
            self.assertEqual(source, Path('D:/meeting.mkv'))
            recorder.calls.append('convert')
        finalize_recording(recorder, convert)
        self.assertEqual(recorder.calls, ['stop','close','convert'])

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_close_saves_media_without_starting_conversion(self):
        recorder = Recorder()
        self.assertEqual(finalize_recording(recorder), Path('D:/meeting.mkv'))
        self.assertEqual(recorder.calls, ['stop','close'])

    @unittest.skipUnless(SPEC, 'not implemented')
    def test_failed_recording_never_enters_pipeline(self):
        recorder = Recorder(fail=True)
        converted=[]
        with self.assertRaisesRegex(RuntimeError,'сохранить'):
            finalize_recording(recorder, converted.append)
        self.assertEqual(converted, [])
        self.assertEqual(recorder.calls, ['stop','close'])
