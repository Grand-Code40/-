"""Offline Drive REST fixtures; all file data and protected state stay on D:."""
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from pipeline import Cancelled, JobControl
from session_store import source_stamp

drive_api = __import__('drive_api') if importlib.util.find_spec('drive_api') else None
TEST_ROOT = Path(r'D:\DrawingAI_runs\browser-drive-2026-11-02\upload-tests')
CHUNK = 256 * 1024


class SlowPeer:
    """Real loopback peer whose bytes arrive faster than an idle socket timeout."""
    def __init__(self, phase):
        self.phase = phase
        self.started = threading.Event()
        self.closed = threading.Event()
        self.stop = threading.Event()
        self.received = b''
        self.connection = None

    def __enter__(self):
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(1)
        self.listener.settimeout(0.1)
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()
        return self

    def serve(self):
        try:
            while not self.stop.is_set():
                try:
                    self.connection, _ = self.listener.accept()
                    break
                except socket.timeout:
                    continue
            if self.connection is None:
                return
            with self.connection as connection:
                connection.settimeout(2)
                while b'\r\n\r\n' not in self.received:
                    chunk = connection.recv(4096)
                    if not chunk:
                        return
                    self.received += chunk
                self.started.set()
                if self.phase == 'headers':
                    connection.sendall(b'HTTP/1.1 200 OK\r\nX-Slow: ')
                    tail = b'\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}'
                else:
                    connection.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 82\r\nConnection: close\r\n\r\n')
                    tail = b'{}'
                for _ in range(80):
                    if self.stop.wait(0.02):
                        return
                    connection.sendall(b' ')
                connection.sendall(tail)
        except OSError:
            pass
        finally:
            self.closed.set()

    def __exit__(self, *args):
        self.stop.set()
        if self.connection is not None:
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.listener.close()
        self.thread.join(2)

    def local_connection_class(self):
        peer = self
        class LocalConnection(http.client.HTTPConnection):
            def __init__(self, host, timeout):
                if host != 'www.googleapis.com':
                    raise AssertionError('Production host pin was lost')
                super().__init__('127.0.0.1', peer.port, timeout=timeout)
        return LocalConnection


class DriveTransportTests(unittest.TestCase):
    def test_interrupted_response_closes_its_buffered_socket_file(self):
        with SlowPeer('body') as peer:
            closed = threading.Event()
            responses = []
            class ObservedResponse(http.client.HTTPResponse):
                def __init__(self, *args, **kwargs):
                    super().__init__(*args, **kwargs)
                    responses.append(self)

                def close(self):
                    super().close()
                    closed.set()
            class ObservedConnection(peer.local_connection_class()):
                response_class = ObservedResponse
            with patch.object(drive_api.http.client, 'HTTPSConnection', ObservedConnection), \
                    patch.object(drive_api, 'REQUEST_TIMEOUT_SECONDS', 0.15):
                try:
                    with self.assertRaises(TimeoutError):
                        drive_api._http_request('GET', drive_api.API + '/about', {})
                    self.assertTrue(closed.wait(0.5), 'HTTPResponse retained its buffered socket file')
                finally:
                    for response in responses:
                        response.close()

    def test_timed_out_connect_cannot_send_a_late_request(self):
        with SlowPeer('body') as peer:
            entered, release = threading.Event(), threading.Event()
            class DelayedConnection(peer.local_connection_class()):
                def connect(self):
                    entered.set()
                    release.wait(2)
                    super().connect()
            timer = threading.Timer(0.5, release.set)
            timer.start()
            try:
                with patch.object(drive_api.http.client, 'HTTPSConnection', DelayedConnection), \
                        patch.object(drive_api, 'REQUEST_TIMEOUT_SECONDS', 0.15, create=True):
                    started = time.monotonic()
                    with self.assertRaises(TimeoutError):
                        drive_api._http_request('POST', drive_api.API + '/files', {}, b'private payload')
                    self.assertLess(time.monotonic() - started, 0.8)
                    self.assertTrue(entered.is_set())
                    release.set()
                    self.assertTrue(peer.closed.wait(0.8))
                    self.assertEqual(peer.received, b'')
            finally:
                release.set()
                timer.cancel()
                timer.join(1)

    def test_total_deadline_stops_continuously_dripping_headers_and_body(self):
        for phase in ('headers', 'body'):
            with self.subTest(phase=phase), SlowPeer(phase) as peer:
                with patch.object(drive_api.http.client, 'HTTPSConnection', peer.local_connection_class()), \
                        patch.object(drive_api, 'REQUEST_TIMEOUT_SECONDS', 0.25, create=True):
                    started = time.monotonic()
                    with self.assertRaises(TimeoutError):
                        drive_api._http_request('GET', drive_api.API + '/about', {})
                    self.assertLess(time.monotonic() - started, 1)
                    self.assertTrue(peer.closed.wait(0.5), 'Timed out connection was left open')

    def test_client_cancellation_interrupts_pending_headers_and_body(self):
        for phase in ('headers', 'body'):
            with self.subTest(phase=phase), SlowPeer(phase) as peer:
                cancel = threading.Event()
                def stop_when_reading():
                    if peer.started.wait(2):
                        time.sleep(0.08)
                        cancel.set()
                stopper = threading.Thread(target=stop_when_reading, daemon=True)
                stopper.start()
                client = drive_api._Client(FakeAuth(), cancel, lambda e: None, lambda: None)
                with patch.object(drive_api.http.client, 'HTTPSConnection', peer.local_connection_class()):
                    started = time.monotonic()
                    with self.assertRaises(Cancelled):
                        client.request('GET', drive_api.API + '/about')
                    self.assertLess(time.monotonic() - started, 1)
                    self.assertTrue(peer.closed.wait(0.5), 'Cancelled connection was left open')
                stopper.join(1)


class FakeAuth:
    def __init__(self):
        self.account = 'account-A'
        self.refreshed = 0

    def status(self):
        return {'client_configured': True, 'connected': True, 'account_key': self.account}

    def access_token(self, *, cancel=None, force_refresh=False):
        if force_refresh:
            self.refreshed += 1
        return self.account + ('-fresh' if self.refreshed else '-token')


class DriveServer:
    """Small stateful server implementing only the documented endpoints we use."""
    def __init__(self, auth):
        self.auth = auth
        self.requests = []
        self.mutations = []
        self.files = {}
        self.sessions = {}
        self.next_id = 0
        self.hook = None
        self.location = None
        self.bad_checksum = False

    def response(self, status, data=None, headers=None):
        return drive_api.Response(status, headers or {},
                                  b'' if data is None else json.dumps(data).encode())

    def __call__(self, method, url, headers, body=b'', *, cancel=None):
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.netloc != 'www.googleapis.com':
            raise AssertionError('Untrusted network destination')
        self.requests.append((self.auth.account, method, url, dict(headers), body))
        if self.hook:
            response = self.hook(method, parsed, headers, body)
            if response is not None:
                return response
        query = parse_qs(parsed.query)
        account = self.auth.account
        if parsed.path == '/drive/v3/about' and method == 'GET':
            return self.response(200, {'user': {'permissionId': account}})
        if parsed.path == '/drive/v3/files/generateIds' and method == 'GET':
            count = int(query['count'][0])
            ids = []
            for _ in range(count):
                self.next_id += 1
                ids.append(f'file_{self.next_id}')
            return self.response(200, {'ids': ids, 'space': 'drive', 'kind': 'drive#generatedIds'})
        if parsed.path.startswith('/drive/v3/files/') and method == 'GET':
            file_id = parsed.path.rsplit('/', 1)[1]
            file = self.files.get((account, file_id))
            if file is None:
                return self.response(404)
            result = {key: value for key, value in file.items() if key != 'data'}
            if 'data' in file:
                result.update(size=str(len(file['data'])), md5Checksum=hashlib.md5(file['data']).hexdigest())
                if self.bad_checksum:
                    result['md5Checksum'] = '0' * 32
            return self.response(200, result)
        if parsed.path == '/drive/v3/files' and method == 'POST':
            data = json.loads(body)
            file_id = data['id']
            if (account, file_id) in self.files:
                return self.response(409)
            self.mutations.append((account, 'folder', data))
            self.files[account, file_id] = {**data, 'trashed': False}
            return self.response(200, self.files[account, file_id])
        if parsed.path == '/upload/drive/v3/files' and method == 'POST':
            data = json.loads(body)
            if (account, data['id']) in self.files:
                return self.response(409)
            session_id = f'session_{len(self.sessions) + 1}'
            self.sessions[session_id] = {'account': account, 'metadata': data,
                                         'size': int(headers['X-Upload-Content-Length']), 'data': b''}
            self.mutations.append((account, 'session', data))
            location = self.location or ('https://www.googleapis.com/upload/drive/v3/files'
                                         f'?uploadType=resumable&upload_id={session_id}')
            return self.response(200, headers={'location': location})
        if parsed.path == '/upload/drive/v3/files' and method == 'PUT':
            session = self.sessions.get(query['upload_id'][0])
            if session is None or session['account'] != account:
                return self.response(404)
            content_range = headers['Content-Range']
            if content_range.startswith('bytes */'):
                self.assert_total(session, content_range.split('/')[1])
                if len(session['data']) == session['size']:
                    return self.response(200, {'id': session['metadata']['id']})
                return self.response(308, headers=self.range_header(session))
            match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', content_range)
            if not match:
                raise AssertionError('Invalid Content-Range')
            start, end, total = map(int, match.groups())
            self.assert_total(session, total)
            if start != len(session['data']) or end - start + 1 != len(body):
                raise AssertionError('Resumed from an unacknowledged offset')
            if end + 1 < total and len(body) % (256 * 1024):
                raise AssertionError('Non-final chunks must be multiples of 256 KiB')
            session['data'] += body
            self.mutations.append((account, 'chunk', len(body)))
            if len(session['data']) == total:
                self.files[account, session['metadata']['id']] = {
                    **session['metadata'], 'trashed': False, 'data': session['data']}
                return self.response(201, {'id': session['metadata']['id']})
            return self.response(308, headers=self.range_header(session))
        raise AssertionError(f'Unexpected REST request {method} {parsed.path}')

    @staticmethod
    def assert_total(session, total):
        if int(total) != session['size']:
            raise AssertionError('Wrong total size')

    @staticmethod
    def range_header(session):
        return {'range': f"bytes=0-{len(session['data']) - 1}"} if session['data'] else {}


class DriveUploadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        TEST_ROOT.mkdir(parents=True, exist_ok=True)

    def setUp(self):
        self.assertIsNotNone(drive_api, 'Direct resumable Drive upload is missing.')
        self.scratch = tempfile.TemporaryDirectory(dir=TEST_ROOT, prefix='protocol-')
        self.addCleanup(self.scratch.cleanup)
        self.home = Path(self.scratch.name)
        self.video = self.home/'Private meeting name.mkv'
        self.video_bytes = b'video fixture\0' * 46000
        self.video.write_bytes(self.video_bytes)
        self.result = self.home/'results'/'meeting-123'
        self.result.mkdir(parents=True)
        self.text = '\ufeff[00:00:00.000] Здравствуйте, [ИМЯ_1].\n'.encode()
        (self.result/'transcript.txt').write_bytes(self.text)
        self.metadata = {'status': 'complete', 'anonymized': True,
                         'private_extra': 'MUST NEVER LEAVE THIS MACHINE'}
        self.write_metadata()
        (self.result/'raw.txt').write_text('PRIVATE RAW TRANSCRIPT', encoding='utf-8')
        self.stamp = source_stamp(self.video)
        self.digest = hashlib.sha256(self.text).hexdigest()
        self.auth = FakeAuth()
        self.server = DriveServer(self.auth)
        for context in (patch.object(drive_api, 'GoogleAuth', return_value=self.auth),
                        patch.object(drive_api, '_http_request', side_effect=self.server),
                        patch.object(drive_api, 'CHUNK_SIZE', CHUNK),
                        patch.object(drive_api, '_pause', side_effect=lambda cancel, attempt: drive_api._cancelled(cancel))):
            context.start()
            self.addCleanup(context.stop)

    def write_metadata(self):
        (self.result/'transcript.json').write_text(json.dumps(self.metadata), encoding='utf-8')

    def upload(self, **kwargs):
        return drive_api.upload_meeting(self.video, self.result, home=self.home,
                                       expected_source_stamp=self.stamp,
                                       expected_text_sha256=self.digest, **kwargs)

    def test_prepare_archive_only_creates_root_and_meeting_reuses_it(self):
        archive = drive_api.prepare_archive(home=self.home)
        root_id = archive['folder_url'].rsplit('/', 1)[1]
        self.assertEqual(list(self.server.files), [(self.auth.account, root_id)])
        self.assertEqual(self.server.files[self.auth.account, root_id]['name'], 'Транскрипция')
        self.assertEqual([mutation[1] for mutation in self.server.mutations], ['folder'])
        self.assertEqual(drive_api.prepare_archive(home=self.home), archive)
        self.assertEqual(len(self.server.mutations), 1)
        result = self.upload()
        meeting_id = result['folder_url'].rsplit('/', 1)[1]
        self.assertEqual(self.server.files[self.auth.account, meeting_id]['parents'], [root_id])

    def test_prepare_archive_cancelled_before_network(self):
        cancel = JobControl()
        cancel.set()
        with self.assertRaises(Cancelled):
            drive_api.prepare_archive(home=self.home, cancel=cancel)
        self.assertFalse(self.server.requests)

    def test_uploads_only_video_and_sanitized_text_and_verifies_both(self):
        events = []
        result = self.upload(emit=events.append)
        self.assertTrue(result['remote_verified'])
        self.assertRegex(result['folder_url'], r'^https://drive\.google\.com/drive/folders/file_\d+$')
        files = [f for f in self.server.files.values() if 'data' in f]
        self.assertEqual({f['name']: f['data'] for f in files},
                         {'recording.mkv': self.video_bytes, 'transcript.txt': self.text})
        self.assertEqual(len([f for f in self.server.files.values() if f['name'] == 'Транскрипция']), 1)
        self.assertEqual(self.video.read_bytes(), self.video_bytes)
        self.assertEqual((self.result/'transcript.txt').read_bytes(), self.text)
        outgoing = b''.join(request[4] for request in self.server.requests)
        self.assertNotIn(b'MUST NEVER', outgoing)
        self.assertNotIn(b'PRIVATE RAW', outgoing)
        self.assertNotIn(b'Private meeting', outgoing)
        self.assertEqual(events[-1], {'stage': 'drive_complete', **result})
        self.assertTrue(all(m[2] <= CHUNK for m in self.server.mutations if m[1] == 'chunk'))

    def test_repeated_upload_reuses_ids_and_performs_no_remote_mutation(self):
        first = self.upload()
        count = len(self.server.mutations)
        self.assertEqual(self.upload(), first)
        self.assertEqual(len(self.server.mutations), count)
        self.assertEqual(len(self.server.files), 4)

    def test_cancelled_chunk_resumes_in_a_new_call_and_keeps_state_protected(self):
        cancel = JobControl()
        events = []
        def emit(event):
            events.append(event)
            if event['stage'] == 'drive_uploading':
                cancel.set()
        with self.assertRaises(Cancelled):
            self.upload(cancel=cancel, emit=emit)
        self.assertNotIn('drive_complete', [e['stage'] for e in events])
        self.assertFalse(cancel.published)
        self.assertEqual(sum(m[2] for m in self.server.mutations if m[1] == 'chunk'), CHUNK)
        state_files = list((self.home/'drive-api-transfers').rglob('*.bin'))
        self.assertTrue(state_files)
        for file in state_files:
            self.assertNotIn(b'session_1', file.read_bytes())
            self.assertNotIn(b'googleapis.com', file.read_bytes())
        self.upload()
        self.assertEqual(sum(m[2] for m in self.server.mutations if m[1] == 'chunk'),
                         len(self.video_bytes) + len(self.text))
        self.assertEqual(len(self.server.files), 4)

    def test_preexisting_cancel_has_no_network_or_remote_side_effect(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            self.upload(cancel=cancel)
        self.assertFalse(self.server.requests)

    def test_jobcontrol_serializes_verified_completion(self):
        cancel = JobControl()
        self.upload(cancel=cancel)
        self.assertTrue(cancel.published)
        self.assertFalse(cancel.set())

    def test_cancel_at_verification_never_publishes_success(self):
        cancel = JobControl()
        events = []
        def emit(event):
            events.append(event)
            if event['stage'] == 'drive_verifying':
                cancel.set()
        with self.assertRaises(Cancelled):
            self.upload(cancel=cancel, emit=emit)
        self.assertFalse(cancel.published)
        self.assertNotIn('drive_complete', [e['stage'] for e in events])

    def test_changed_source_is_rejected_before_any_network(self):
        self.video.write_bytes(b'changed after transcription')
        with self.assertRaisesRegex(ValueError, 'изменил'):
            self.upload()
        self.assertFalse(self.server.requests)

    def test_changed_transcript_is_rejected_before_any_network(self):
        (self.result/'transcript.txt').write_text('changed after transcription')
        with self.assertRaisesRegex(ValueError, 'изменил'):
            self.upload()
        self.assertFalse(self.server.requests)

    def test_raw_or_incomplete_results_are_rejected_before_any_network(self):
        for data in ({'status': 'complete', 'anonymized': False},
                     {'status': 'processing', 'anonymized': True}, []):
            self.metadata = data
            self.write_metadata()
            with self.assertRaises(ValueError):
                self.upload()
        self.assertFalse(self.server.requests)

    def test_duplicate_privacy_flags_are_not_accepted_as_anonymized(self):
        (self.result/'transcript.json').write_text(
            '{"status":"complete","anonymized":false,"anonymized":true}', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.upload()
        self.assertFalse(self.server.requests)

    def test_wrong_remote_checksum_never_reports_success(self):
        self.server.bad_checksum = True
        events = []
        with self.assertRaisesRegex(ValueError, 'совпада'):
            self.upload(emit=events.append)
        self.assertNotIn('drive_complete', [e['stage'] for e in events])

    def test_401_refreshes_once_and_repeats_with_new_bearer(self):
        def hook(method, parsed, headers, body):
            if headers['Authorization'].endswith('-token'):
                return self.server.response(401, {'error': {'message': 'SECRET MUST NOT BE LOGGED'}})
        self.server.hook = hook
        self.upload()
        self.assertEqual(self.auth.refreshed, 1)

    def test_repeated_401_is_bounded_and_sanitized(self):
        self.server.hook = lambda *args: self.server.response(401, {'secret': 'DO NOT DISPLAY'})
        with self.assertRaises(RuntimeError) as error:
            self.upload()
        self.assertEqual(self.auth.refreshed, 1)
        self.assertEqual(len(self.server.requests), 2)
        self.assertNotIn('DO NOT DISPLAY', str(error.exception))

    def test_transient_failure_queries_acknowledged_offset_before_retry(self):
        injected = False
        def hook(method, parsed, headers, body):
            nonlocal injected
            if method == 'PUT' and body and not injected:
                injected = True
                self.server.hook = None
                self.server(method, parsed.geturl(), headers, body)
                self.server.hook = hook
                return self.server.response(503)
        self.server.hook = hook
        self.upload()
        self.assertTrue(injected)
        self.assertEqual(sum(m[2] for m in self.server.mutations if m[1] == 'chunk'),
                         len(self.video_bytes) + len(self.text))
        self.assertTrue(any(r[3].get('Content-Range', '').startswith('bytes */') for r in self.server.requests))

    def test_transient_api_errors_have_a_finite_retry_budget(self):
        self.server.hook = lambda *args: self.server.response(503)
        with self.assertRaises(RuntimeError):
            self.upload()
        self.assertLessEqual(len(self.server.requests), 6)
        self.assertFalse(self.server.mutations)

    def test_expired_session_restarts_with_the_same_file_id(self):
        cancel = threading.Event()
        with self.assertRaises(Cancelled):
            self.upload(cancel=cancel, emit=lambda e: cancel.set() if e['stage'] == 'drive_uploading' else None)
        old_ids = {s['metadata']['id'] for s in self.server.sessions.values()}
        self.server.sessions.clear()
        self.upload()
        uploaded_ids = {file_id for (_, file_id), file in self.server.files.items() if 'data' in file}
        self.assertTrue(old_ids.issubset(uploaded_ids))
        self.assertEqual(len(self.server.files), 4)

    def test_foreign_resume_location_is_rejected_before_sending_bytes(self):
        self.server.location = 'https://attacker.example/upload?upload_id=secret'
        with self.assertRaises(RuntimeError) as error:
            self.upload()
        self.assertFalse(any(m[1] == 'chunk' for m in self.server.mutations))
        self.assertNotIn('attacker', str(error.exception))

    def test_malformed_offset_never_sends_the_wrong_next_chunk(self):
        def hook(method, parsed, headers, body):
            if method == 'PUT':
                return self.server.response(308, headers={'range': 'bytes=0-999999999'})
        self.server.hook = hook
        with self.assertRaises(RuntimeError):
            self.upload()

    def test_oversized_numeric_offset_has_a_safe_protocol_error(self):
        def hook(method, parsed, headers, body):
            if method == 'PUT':
                return self.server.response(308, headers={'range': 'bytes=0-' + '9' * 5000})
        self.server.hook = hook
        with self.assertRaisesRegex(RuntimeError, 'некорректный ответ'):
            self.upload()

    def test_malformed_account_response_prevents_remote_mutation(self):
        def hook(method, parsed, headers, body):
            if parsed.path == '/drive/v3/about':
                return self.server.response(200, {'user': {}})
        self.server.hook = hook
        with self.assertRaises(RuntimeError):
            self.upload()
        self.assertFalse(self.server.mutations)

    def test_different_google_accounts_never_reuse_transfer_ids(self):
        first = self.upload()
        ids_a = {file_id for account, file_id in self.server.files if account == 'account-A'}
        self.auth.account = 'account-B'
        second = self.upload()
        ids_b = {file_id for account, file_id in self.server.files if account == 'account-B'}
        self.assertTrue(ids_a.isdisjoint(ids_b))
        self.assertNotEqual(first['folder_url'], second['folder_url'])
        self.assertEqual(len(ids_a), 4)
        self.assertEqual(len(ids_b), 4)

    def test_account_change_during_upload_stops_before_next_remote_mutation(self):
        def emit(event):
            if event['stage'] == 'drive_uploading':
                self.auth.account = 'account-B'
        with self.assertRaisesRegex(RuntimeError, 'аккаунт'):
            self.upload(emit=emit)
        self.assertFalse(any(m[0] == 'account-B' for m in self.server.mutations))

    def test_non_d_home_is_rejected_before_auth_or_network(self):
        with self.assertRaises(ValueError):
            drive_api.upload_meeting(self.video, self.result, home=Path(__file__).parent)
        self.assertFalse(self.server.requests)

    def test_cancel_during_session_creation_preserves_the_received_session(self):
        cancel = threading.Event()
        def hook(method, parsed, headers, body):
            if method == 'POST' and parsed.path.startswith('/upload/'):
                self.server.hook = None
                response = self.server(method, parsed.geturl(), headers, body)
                cancel.set()
                return response
        self.server.hook = hook
        with self.assertRaises(Cancelled):
            self.upload(cancel=cancel)
        self.assertEqual(len(self.server.sessions), 1)
        self.assertFalse(any(m[1] == 'chunk' for m in self.server.mutations))
        self.upload()
        self.assertEqual(len(self.server.sessions), 2)

    def test_changed_inputs_cannot_resume_an_old_transfer_even_with_new_expectations(self):
        cancel = threading.Event()
        with self.assertRaises(Cancelled):
            self.upload(cancel=cancel, emit=lambda e: cancel.set() if e['stage'] == 'drive_uploading' else None)
        count = len(self.server.mutations)
        self.video.write_bytes(b'reprocessed different source')
        self.stamp = source_stamp(self.video)
        with self.assertRaisesRegex(ValueError, 'изменил'):
            self.upload()
        self.assertEqual(len(self.server.mutations), count)

    @unittest.skipUnless(os.name == 'nt', 'Windows file-sharing lease')
    def test_source_and_result_are_locked_against_writes_until_upload_finishes(self):
        denied = []
        def emit(event):
            if event['stage'] == 'drive_uploading' and not denied:
                for file in (self.video, self.result/'transcript.txt', self.result/'transcript.json'):
                    try:
                        with file.open('r+b'):
                            pass
                    except PermissionError:
                        denied.append(file.name)
        self.upload(emit=emit)
        self.assertEqual(len(denied), 3)

    def test_no_progress_responses_have_a_finite_retry_budget(self):
        def hook(method, parsed, headers, body):
            if method == 'PUT':
                return self.server.response(308)
        self.server.hook = hook
        with self.assertRaises(RuntimeError):
            self.upload()
        self.assertLessEqual(len([r for r in self.server.requests if r[1] == 'PUT']), 12)

    def test_malformed_json_is_rejected_without_disclosing_response_content(self):
        for body in (b'{SECRET INVALID JSON', b'[]', b'{"user":{"permissionId":"account-A"},"user":{"permissionId":"account-B"}}'):
            with self.subTest(body=body):
                self.server.hook = lambda method, parsed, headers, data: (
                    drive_api.Response(200, {}, body) if parsed.path == '/drive/v3/about' else None)
                with self.assertRaises(RuntimeError) as error:
                    self.upload()
                self.assertNotIn('SECRET', str(error.exception))
                self.assertFalse(self.server.mutations)

    def test_remote_redirect_does_not_get_followed(self):
        self.server.hook = lambda *args: self.server.response(302, headers={'location': 'https://attacker.example'})
        with self.assertRaises(RuntimeError):
            self.upload()
        self.assertEqual(len(self.server.requests), 1)

    def test_lost_folder_creation_response_does_not_create_a_duplicate(self):
        injected = False
        def hook(method, parsed, headers, body):
            nonlocal injected
            if method == 'POST' and parsed.path == '/drive/v3/files' and not injected:
                injected = True
                self.server.hook = None
                self.server(method, parsed.geturl(), headers, body)
                self.server.hook = hook
                raise OSError('network lost with SECRET detail')
        self.server.hook = hook
        self.upload()
        self.assertTrue(injected)
        self.assertEqual(len(self.server.files), 4)

    def test_tampered_saved_session_is_checked_before_any_remote_mutation(self):
        cancel = threading.Event()
        with self.assertRaises(Cancelled):
            self.upload(cancel=cancel, emit=lambda e: cancel.set() if e['stage'] == 'drive_uploading' else None)
        from google_auth import read_protected_json, write_protected_json
        state_file = next(p for p in (self.home/'drive-api-transfers').rglob('*.bin') if p.name != 'account.bin')
        state = read_protected_json(state_file)
        state['files']['video']['session'] = 'https://www.googleapis.com/drive/v3/about?uploadType=resumable&upload_id=x'
        write_protected_json(state_file, state)
        count = len(self.server.mutations)
        with self.assertRaises(RuntimeError):
            self.upload()
        self.assertEqual(len(self.server.mutations), count)


if __name__ == '__main__':
    unittest.main()
