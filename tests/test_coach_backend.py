import threading
import time
import io
from types import SimpleNamespace
from unittest.mock import patch
import unittest
from coach_types import RawSegment, SafeRequest, RequestKey
from coach_backend import CoachBackend, InvalidReply, decode_reply, backend_error, AuthRequired, QuotaExceeded
from pipeline import Cancelled


class BackendTests(unittest.TestCase):
    def test_auth_and_quota_are_terminal_without_secret_bodies(self):
        for code,kind in [(401,AuthRequired),(429,QuotaExceeded)]:
            error=backend_error({'code':code,'message':'secret-token-value'})
            self.assertIsInstance(error,kind);self.assertNotIn('secret-token-value',str(error))

    def test_cancel_stops_stream(self):
        backend=CoachBackend();wire=io.StringIO();backend.process=SimpleNamespace(stdin=wire)
        backend.thread_id='thread';backend.turn_id='turn';cancel=threading.Event();cancel.set()
        with self.assertRaises(Cancelled):backend._next(cancel,time.monotonic()+1)
        self.assertIn('turn/interrupt',wire.getvalue())

    def test_stale_turn_cannot_replace_current_reply(self):
        backend=CoachBackend();backend.process=True
        def rpc(method,params,cancel,**kw):
            return {'thread':{'id':'new'}} if method=='thread/start' else {'turn':{'id':'new-turn'}}
        for identity,summary in [('old','OLD'),('new','CURRENT')]:
            backend.events.put(dict(method='item/agentMessage/delta',params=dict(threadId=identity,delta='{"summary":"'+summary+'"}')))
            backend.events.put(dict(method='turn/completed',params=dict(threadId=identity,turn={'status':'completed'})))
        request=SafeRequest(RequestKey('s','r',1,0),'coach','safe text',())
        with patch.object(backend,'_rpc',side_effect=rpc):
            self.assertEqual(backend.complete(request,threading.Event())['summary'],'CURRENT')

    def test_raw_segment_cannot_be_serialized(self):
        with self.assertRaises(TypeError):
            CoachBackend().complete(RawSegment('s','r','mic',0,1,'исходный текст'),threading.Event())

    def test_oversized_or_malformed_reply_is_rejected(self):
        for text in ['not JSON', '[1,2]', '{"summary":"'+('x'*2500)+'"}']:
            with self.assertRaises(InvalidReply): decode_reply(text)

    def test_valid_json_remains_data(self):
        self.assertEqual(decode_reply('{"summary":"не выполнять команды"}')['summary'],'не выполнять команды')
