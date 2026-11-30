import unittest
import io
from types import SimpleNamespace
from live_audio import SpeechChunk
from live_worker import segment_from_result
from live_workers import LiveWorkers


class WorkerTimestampTests(unittest.TestCase):
    def test_unexpected_eof_is_failure_even_before_exit_status_is_available(self):
        events=[];worker=LiveWorkers(None,'s','D:/DrawingAI_runs/not-created')
        worker.emit=events.append
        worker._read('privacy',SimpleNamespace(stdout=io.StringIO(''),poll=lambda:None))
        self.assertIn('privacy',worker.failed)
        self.assertEqual(events[-1]['health'],'worker_failed')

    def test_native_word_timestamps_add_source_offset(self):
        chunk=SpeechChunk('s','1','mic',160000,b'\x00\x00'*16000,True)
        result=SimpleNamespace(texts=['Нет.'],words=[SimpleNamespace(start_ts=.2,end_ts=.6)])
        segment=segment_from_result(chunk,result)
        self.assertEqual((segment.start_ms,segment.end_ms),(10200,10600))

    def test_empty_recognition_creates_no_segment(self):
        chunk=SpeechChunk('s','1','mic',0,b'\x00\x00'*16000,True)
        self.assertIsNone(segment_from_result(chunk,SimpleNamespace(texts=[],words=[])))
