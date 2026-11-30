"""Offline OAuth checks: real loopback HTTP and Windows DPAPI, no Google requests."""
import base64
from contextlib import contextmanager
import hashlib
import http.client
import importlib.util
import io
import json
from pathlib import Path
import socket
import ssl
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit

from pipeline import Cancelled, JobControl

if importlib.util.find_spec('google_auth'):
    import google_auth
else:
    google_auth = None

TEST_ROOT = Path(r'D:\DrawingAI_runs\browser-drive-2026-11-02\auth-tests')
SCOPE = 'https://www.googleapis.com/auth/drive.file'
CLIENT = {'installed': {
    'client_id': '123456-test.apps.googleusercontent.com',
    'client_secret': 'test-client-secret',
    'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
    'token_uri': 'https://oauth2.googleapis.com/token',
    'redirect_uris': ['http://localhost'],
}}


class Response(io.BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.status = status


class PlainTLS:
    """Test-only TLS substitute; every byte still passes a real loopback socket."""
    def __init__(self, connection):
        self.connection = connection

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def do_handshake(self):
        pass

    def pending(self):
        return 0


def token_response(**changes):
    data = {'access_token': 'test-access-token', 'refresh_token': 'test-refresh-token',
            'token_type': 'Bearer', 'expires_in': 3600, 'scope': SCOPE}
    data.update(changes)
    return data


class GoogleAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        TEST_ROOT.mkdir(parents=True, exist_ok=True)

    def setUp(self):
        self.assertIsNotNone(google_auth, 'Browser OAuth implementation is missing.')
        self.scratch = tempfile.TemporaryDirectory(dir=TEST_ROOT, prefix='oauth-')
        self.addCleanup(self.scratch.cleanup)
        self.base = Path(self.scratch.name)
        self.auth = google_auth.GoogleAuth(home=self.base/'home')
        self.config = self.base/'desktop-client.json'
        self.config.write_text(json.dumps(CLIENT), encoding='utf-8')
        self.urls, self.requests, self.responses, self.callback_errors = [], [], [], []
        self.wire_requests, self.resolved_hosts = [], []
        self.threads = []
        self.addCleanup(self.join_callbacks)
        self.open_patch = patch.object(google_auth._TOKEN_OPENER, 'open', side_effect=self.open_google)
        self.open_patch.start()
        self.addCleanup(self.open_patch.stop)
        self.browser_patch = patch.object(google_auth.webbrowser, 'open', side_effect=self.open_browser)
        self.browser_patch.start()
        self.addCleanup(self.browser_patch.stop)
        self.google_response = token_response()
        self.callback_steps = None

    def join_callbacks(self):
        for thread in self.threads:
            thread.join(3)
            self.assertFalse(thread.is_alive(), 'Loopback callback remained blocked.')
        if self.callback_errors:
            raise self.callback_errors[0]

    def open_google(self, request, timeout, cancel=None):
        self.requests.append((request.full_url, parse_qs(request.data.decode()), timeout))
        if isinstance(self.google_response, Exception):
            raise self.google_response
        if callable(self.google_response):
            return self.google_response(request)
        return Response(self.google_response)

    @contextmanager
    def token_peer(self, part):
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.settimeout(3)
        address = listener.getsockname()
        stop = threading.Event()
        def serve():
            try:
                with listener.accept()[0] as connection:
                    connection.settimeout(2)
                    request = b''
                    while b'\r\n\r\n' not in request:
                        chunk = connection.recv(4096)
                        if not chunk:
                            return
                        request += chunk
                    headers, body = request.split(b'\r\n\r\n', 1)
                    length = int(next(line.split(b':', 1)[1] for line in headers.split(b'\r\n')
                                      if line.lower().startswith(b'content-length:')))
                    while len(body) < length:
                        chunk = connection.recv(4096)
                        if not chunk:
                            return
                        body += chunk
                    self.wire_requests.append((headers, body))
                    if isinstance(part, bytes):
                        connection.sendall(part)
                        return
                    if part == 'headers':
                        connection.sendall(b'HTTP/1.1 200 OK\r\nX-Slow: ')
                    elif part == 'chunked_body':
                        connection.sendall(b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n100000\r\n')
                    else:
                        status = b'400 Bad Request' if part == 'error_body' else b'200 OK'
                        connection.sendall(b'HTTP/1.1 '+status+b'\r\nContent-Length: 100000\r\n\r\n')
                    deadline = time.monotonic()+2
                    while time.monotonic() < deadline and not stop.is_set():
                        connection.sendall(b' ')
                        stop.wait(0.02)
            except OSError:
                pass
        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        original_lookup = socket.getaddrinfo
        def resolve(host, port, *args, **kwargs):
            self.resolved_hosts.append(host)
            if host != 'oauth2.googleapis.com':
                raise OSError('Offline test rejects non-Google target')
            return original_lookup(address[0], address[1], *args, **kwargs)
        self.open_patch.stop()
        try:
            with patch.object(socket, 'getaddrinfo', side_effect=resolve), \
                 patch.object(ssl.SSLContext, 'wrap_socket', side_effect=lambda sock, **kw: PlainTLS(sock)):
                yield
        finally:
            stop.set()
            listener.close()
            worker.join(3)
            self.assertFalse(worker.is_alive(), 'Slow token peer did not close.')
            self.open_patch.start()

    def callback(self, redirect, query, *, path=None, host=None):
        parsed = urlsplit(redirect)
        connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=2)
        try:
            headers = {} if host is None else {'Host': host}
            connection.request('GET', (path or parsed.path)+'?'+urlencode(query, doseq=True), headers=headers)
            result = connection.getresponse()
            body = result.read()
            self.responses.append((result.status, body, dict(result.headers)))
            return result.status
        finally:
            connection.close()

    def open_browser(self, url, **kwargs):
        self.urls.append(url)
        params = parse_qs(urlsplit(url).query)
        def run():
            try:
                redirect, state = params['redirect_uri'][0], params['state'][0]
                if self.callback_steps:
                    self.callback_steps(redirect, state)
                else:
                    self.callback(redirect, {'state': state, 'code': 'test-authorization-code'})
            except Exception as exc:
                self.callback_errors.append(exc)
        thread = threading.Thread(target=run, daemon=True)
        self.threads.append(thread)
        thread.start()
        return True

    def configure(self):
        self.auth.import_client_file(self.config)

    def connect(self, **kwargs):
        self.configure()
        return self.auth.connect(**kwargs)

    def test_missing_client_reports_first_setup_without_writes_or_browser(self):
        self.assertEqual(self.auth.status()['client_configured'], False)
        self.assertEqual(self.auth.status()['connected'], False)
        with self.assertRaisesRegex(google_auth.GoogleAuthError, 'OAuth|JSON'):
            self.auth.connect()
        self.assertFalse((self.base/'home').exists())
        self.assertEqual(self.urls, [])
        self.assertEqual(self.requests, [])

    def test_home_outside_install_root_cannot_store_google_credentials(self):
        target = Path(__file__).resolve().parent/'must-not-create-auth-state'
        with self.assertRaises(google_auth.GoogleAuthError):
            google_auth.GoogleAuth(home=target)
        self.assertFalse(target.exists())

    def test_protected_json_encrypts_roundtrips_and_rejects_corruption(self):
        target = self.base/'protected'/'state.bin'
        data = {'refresh_token': 'PLAINTEXT-TOKEN-MUST-NOT-APPEAR', 'nested': [1, 'Привет']}
        google_auth.write_protected_json(target, data)
        self.assertEqual(google_auth.read_protected_json(target), data)
        self.assertNotIn(b'PLAINTEXT-TOKEN', target.read_bytes())
        original = target.read_bytes()
        target.write_bytes(original[:-5]+b'xxxxx')
        self.assertIsNone(google_auth.read_protected_json(target))
        target.write_text(json.dumps(data), encoding='utf-8')
        self.assertIsNone(google_auth.read_protected_json(target))
        self.assertIsNone(google_auth.read_protected_json(self.base/'missing'))
        with self.assertRaises((ValueError, TypeError)):
            google_auth.write_protected_json(target, ['not an object'])

    def test_failed_atomic_write_keeps_old_state_and_cleans_encrypted_temporary(self):
        target = self.base/'state.bin'
        google_auth.write_protected_json(target, {'version': 1})
        with patch.object(google_auth.os, 'replace', side_effect=OSError('test disk failure')):
            with self.assertRaises(google_auth.GoogleAuthError):
                google_auth.write_protected_json(target, {'version': 2})
        self.assertEqual(google_auth.read_protected_json(target), {'version': 1})
        self.assertEqual({p.name for p in self.base.iterdir()}, {'desktop-client.json', 'state.bin'})

    def test_success_uses_system_browser_random_loopback_pkce_and_minimal_scope(self):
        events = []
        self.connect(emit=events.append)
        self.join_callbacks()
        status = google_auth.GoogleAuth(home=self.base/'home').status()
        self.assertTrue(status['connected'])
        self.assertTrue(status['client_configured'])
        self.assertTrue(status['account_key'])
        params = parse_qs(urlsplit(self.urls[0]).query)
        self.assertEqual(urlsplit(self.urls[0]).hostname, 'accounts.google.com')
        self.assertEqual(params['scope'], [SCOPE])
        self.assertEqual(params['response_type'], ['code'])
        self.assertEqual(params['access_type'], ['offline'])
        self.assertEqual(params['code_challenge_method'], ['S256'])
        self.assertGreaterEqual(len(params['state'][0]), 43)
        redirect = urlsplit(params['redirect_uri'][0])
        self.assertEqual((redirect.scheme, redirect.hostname), ('http', '127.0.0.1'))
        self.assertGreater(redirect.port, 0)
        self.assertGreaterEqual(len(redirect.path), 25)
        endpoint, form, timeout = self.requests[0]
        self.assertEqual(endpoint, 'https://oauth2.googleapis.com/token')
        self.assertEqual(form['grant_type'], ['authorization_code'])
        self.assertEqual(form['code'], ['test-authorization-code'])
        self.assertEqual(form['redirect_uri'], params['redirect_uri'])
        verifier = form['code_verifier'][0]
        self.assertGreaterEqual(len(verifier), 43)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        self.assertEqual(params['code_challenge'], [challenge])
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, 20)
        self.assertEqual(self.auth.access_token(), 'test-access-token')
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.responses[0][0], 200)
        self.assertNotIn(b'test-authorization-code', self.responses[0][1])
        self.assertNotIn(params['state'][0].encode(), self.responses[0][1])
        self.assertEqual(self.responses[0][2].get('Cache-Control'), 'no-store')
        self.assertNotIn('test-access-token', repr(events))
        self.assertNotIn('test-authorization-code', repr(events))
        for path in (self.base/'home').rglob('*'):
            if path.is_file():
                for secret in (b'test-client-secret', b'test-access-token', b'test-refresh-token'):
                    self.assertNotIn(secret, path.read_bytes())

    def test_reauthorization_changes_nonce_pkce_path_and_connection_identity(self):
        self.connect()
        first = self.auth.status()['account_key']
        self.auth.connect()
        self.join_callbacks()
        left, right = [parse_qs(urlsplit(url).query) for url in self.urls]
        for key in ('state', 'code_challenge', 'redirect_uri'):
            self.assertNotEqual(left[key], right[key])
        self.assertNotEqual(first, self.auth.status()['account_key'])

    def test_invalid_config_never_replaces_working_credentials(self):
        self.connect()
        before = self.auth.status()
        bad = [[], {'web': CLIENT['installed']}, {'installed': {}},
               {'installed': dict(CLIENT['installed'], auth_uri='https://accounts.google.com.evil.invalid/auth')},
               {'installed': dict(CLIENT['installed'], token_uri='https://evil.invalid/token')},
               {'installed': dict(CLIENT['installed'], token_uri='https://oauth2.googleapis.com/token?leak=1')},
               {'installed': dict(CLIENT['installed'], client_id=True)},
               {'installed': dict(CLIENT['installed'], client_secret=['bad'])},
               {'installed': dict(CLIENT['installed'], redirect_uris=['https://evil.invalid/callback'])}]
        for value in bad:
            with self.subTest(value=value):
                self.config.write_text(json.dumps(value), encoding='utf-8')
                with self.assertRaises(google_auth.GoogleAuthError):
                    self.auth.import_client_file(self.config)
                self.assertEqual(self.auth.status(), before)
                self.assertEqual(self.auth.access_token(), 'test-access-token')

    def test_valid_client_replacement_clears_previous_connection_atomically(self):
        self.connect()
        self.config.write_text(json.dumps({'installed': dict(CLIENT['installed'],
            client_id='9876-another.apps.googleusercontent.com')}), encoding='utf-8')
        self.auth.import_client_file(self.config)
        self.assertTrue(self.auth.status()['client_configured'])
        self.assertFalse(self.auth.status()['connected'])
        self.assertFalse(self.auth.status()['account_key'])
        with self.assertRaises(google_auth.GoogleAuthError):
            self.auth.access_token()

    def test_callback_rejects_wrong_state_path_host_duplicate_and_oversize(self):
        def steps(redirect, state):
            self.assertEqual(self.callback(redirect, {'state': 'wrong', 'code': 'bad'}), 400)
            self.assertEqual(self.callback(redirect, {'state': state, 'code': 'bad'}, path='/wrong'), 404)
            self.assertEqual(self.callback(redirect, {'state': state, 'code': 'bad'}, host='evil.invalid'), 400)
            self.assertEqual(self.callback(redirect, {'state': [state, state], 'code': 'bad'}), 400)
            self.assertEqual(self.callback(redirect, {'state': state, 'code': 'bad', 'error': 'access_denied'}), 400)
            self.assertEqual(self.callback(redirect, {'state': state, 'code': 'x'*9000}), 414)
            self.assertEqual(self.callback(redirect, {'state': state, 'code': 'test-authorization-code'}), 200)
        self.callback_steps = steps
        with patch('sys.stderr', new_callable=io.StringIO) as errors:
            self.connect()
        self.join_callbacks()
        self.assertEqual(errors.getvalue(), '')
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0][1]['code'], ['test-authorization-code'])

    def test_browser_open_failure_is_explicit_and_closes_callback_listener(self):
        self.configure()
        def fail(url, **kwargs):
            self.urls.append(url)
            return False
        with patch.object(google_auth.webbrowser, 'open', side_effect=fail):
            with self.assertRaisesRegex(google_auth.GoogleAuthError, 'браузер'):
                self.auth.connect()
        redirect = urlsplit(parse_qs(urlsplit(self.urls[-1]).query)['redirect_uri'][0])
        with socket.socket() as connection:
            self.assertNotEqual(connection.connect_ex(('127.0.0.1', redirect.port)), 0)
        self.assertFalse(self.auth.status()['connected'])

    def test_browser_wait_is_cancellable_and_timed_out(self):
        self.configure()
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            self.auth.connect(cancel=cancel)
        self.assertEqual(self.urls, [])
        cancel.clear()
        timer = threading.Timer(0.05, cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        with patch.object(google_auth.webbrowser, 'open', return_value=True):
            with self.assertRaises(Cancelled):
                self.auth.connect(cancel=cancel)
        self.assertLess(time.monotonic()-started, 1.5)
        with patch.object(google_auth.webbrowser, 'open', return_value=True), \
             patch.object(google_auth, 'AUTH_TIMEOUT_SECONDS', 0.1):
            with self.assertRaisesRegex(google_auth.GoogleAuthError, 'время|Время'):
                self.auth.connect()
        self.assertFalse(self.auth.status()['connected'])

    def test_denied_consent_never_exchanges_code_or_reflects_error_details(self):
        def steps(redirect, state):
            self.callback(redirect, {'state': state, 'error': 'access_denied',
                                    'error_description': '<script>test-private-detail</script>'})
        self.callback_steps = steps
        with self.assertRaisesRegex(google_auth.GoogleAuthError, 'отмен|разреш') as caught:
            self.connect()
        self.join_callbacks()
        self.assertEqual(self.requests, [])
        self.assertNotIn('test-private-detail', str(caught.exception))
        self.assertNotIn(b'test-private-detail', self.responses[0][1])

    def test_bad_tokens_do_not_replace_an_existing_account(self):
        self.connect()
        before = self.auth.status()
        invalid = [token_response(scope='https://www.googleapis.com/auth/drive'),
                   token_response(scope=SCOPE+' openid'), token_response(scope=None),
                   token_response(expires_in=True), token_response(expires_in=-1),
                   token_response(expires_in='3600'), token_response(expires_in=float('inf')),
                   token_response(token_type='MAC'), token_response(token_type=None),
                   token_response(token_type=['Bearer']), token_response(access_token='bad\r\nheader'),
                   token_response(refresh_token=None), [], b'not-json', b' '*100000]
        for value in invalid:
            with self.subTest(value=repr(value)[:80]):
                self.google_response = value
                with self.assertRaises(google_auth.GoogleAuthError):
                    self.auth.connect()
                self.assertEqual(self.auth.status(), before)
                self.assertEqual(self.auth.access_token(), 'test-access-token')

    def test_slow_callback_peer_cannot_block_cancellation(self):
        self.configure()
        cancel, stop = threading.Event(), threading.Event()
        timer = threading.Timer(0.05, cancel.set)
        self.addCleanup(timer.cancel)
        def browser(url, **kwargs):
            redirect = urlsplit(parse_qs(urlsplit(url).query)['redirect_uri'][0])
            def slow_peer():
                try:
                    with socket.create_connection(('127.0.0.1', redirect.port), timeout=2) as connection:
                        deadline = time.monotonic()+2
                        while time.monotonic() < deadline and not stop.is_set():
                            connection.sendall(b'G')
                            stop.wait(0.1)
                except OSError:
                    pass
            thread = threading.Thread(target=slow_peer, daemon=True)
            self.threads.append(thread)
            thread.start()
            timer.start()
            return True
        started = time.monotonic()
        try:
            with patch.object(google_auth.webbrowser, 'open', side_effect=browser):
                with self.assertRaises(Cancelled):
                    self.auth.connect(cancel=cancel)
            self.assertLess(time.monotonic()-started, 1.5)
        finally:
            stop.set()

    def test_bad_saved_expiry_and_corrupt_state_do_not_crash_status(self):
        self.connect()
        state_path = next((self.base/'home'/'google-auth').glob('*.bin'))
        data = google_auth.read_protected_json(state_path)
        for bad_expiry in (True, '3600', 10**1000):
            with self.subTest(expiry_type=type(bad_expiry).__name__):
                data['tokens']['expires_at'] = bad_expiry
                google_auth.write_protected_json(state_path, data)
                self.assertFalse(self.auth.status()['connected'])
        state_path.write_bytes(b'corrupt')
        self.assertFalse(self.auth.status()['client_configured'])

    def test_refresh_survives_expiry_restart_and_preserves_refresh_token(self):
        instant = time.time()
        with patch.object(google_auth.time, 'time', return_value=instant):
            self.connect()
        key = self.auth.status()['account_key']
        self.google_response = {'access_token': 'test-refreshed-access', 'token_type': 'Bearer', 'expires_in': 3600}
        restarted = google_auth.GoogleAuth(home=self.base/'home')
        with patch.object(google_auth.time, 'time', return_value=instant+4000):
            self.assertEqual(restarted.access_token(), 'test-refreshed-access')
            self.assertEqual(restarted.status()['account_key'], key)
            self.assertEqual(restarted.access_token(), 'test-refreshed-access')
        self.assertEqual(self.requests[-1][1]['grant_type'], ['refresh_token'])
        self.assertEqual(self.requests[-1][1]['refresh_token'], ['test-refresh-token'])
        with patch.object(google_auth.time, 'time', return_value=instant+8000):
            restarted.access_token()
        self.assertEqual(self.requests[-1][1]['refresh_token'], ['test-refresh-token'])

    def test_force_refresh_replaces_unexpired_access_token(self):
        self.connect()
        self.google_response = token_response(access_token='test-forced-access')
        self.assertEqual(self.auth.access_token(force_refresh=True), 'test-forced-access')
        self.assertEqual(self.requests[-1][1]['grant_type'], ['refresh_token'])

    def test_invalid_grant_clears_only_connection_and_sanitizes_errors(self):
        self.connect()
        body = json.dumps({'error': 'invalid_grant', 'error_description': 'test-private-server-detail'}).encode()
        self.google_response = HTTPError('https://oauth2.googleapis.com/token?private', 400,
                                        'test-private-reason', {}, io.BytesIO(body))
        with self.assertRaisesRegex(google_auth.GoogleAuthError, 'войд|Войд') as caught:
            self.auth.access_token(force_refresh=True)
        self.assertNotIn('private', str(caught.exception))
        self.assertTrue(self.auth.status()['client_configured'])
        self.assertFalse(self.auth.status()['connected'])

    def test_transient_failure_keeps_credentials_and_never_echoes_network_details(self):
        self.connect()
        before = self.auth.status()
        self.google_response = URLError('test-private-server-detail')
        with self.assertRaises(google_auth.GoogleAuthError) as caught:
            self.auth.access_token(force_refresh=True)
        self.assertNotIn('test-private', str(caught.exception))
        self.assertEqual(self.auth.status(), before)

    def test_token_request_has_an_absolute_deadline_for_headers_and_bodies(self):
        for part in ('headers', 'body', 'error_body', 'chunked_body'):
            with self.subTest(part=part), self.token_peer(part), \
                 patch.object(google_auth, 'NETWORK_TIMEOUT_SECONDS', 0.25):
                started = time.monotonic()
                with self.assertRaises(google_auth.GoogleAuthError):
                    google_auth._request_token({'test': 'private-token-must-not-leak'}, None)
                self.assertLess(time.monotonic()-started, 1.0)

    def test_token_request_can_be_cancelled_during_headers_and_bodies(self):
        for part in ('headers', 'body', 'error_body', 'chunked_body'):
            cancel = threading.Event()
            timer = threading.Timer(0.1, cancel.set)
            with self.subTest(part=part), self.token_peer(part):
                started = time.monotonic()
                timer.start()
                try:
                    with self.assertRaises(Cancelled):
                        google_auth._request_token({'test': 'private-token-must-not-leak'}, cancel)
                    self.assertLess(time.monotonic()-started, 1.0)
                finally:
                    timer.cancel()

    def test_token_transport_reads_success_after_connection_close_and_pins_post_target(self):
        payload = json.dumps(token_response()).encode()
        wire = (b'HTTP/1.1 200 OK\r\nContent-Length: '+str(len(payload)).encode()+
                b'\r\nConnection: close\r\n\r\n'+payload)
        fields = {'grant_type': 'refresh_token', 'refresh_token': 'test-refresh-token',
                  'client_id': CLIENT['installed']['client_id']}
        with self.token_peer(wire):
            self.assertEqual(google_auth._request_token(fields, None), token_response())
        self.assertEqual(len(self.wire_requests), 1)
        headers, body = self.wire_requests[0]
        self.assertTrue(headers.startswith(b'POST /token HTTP/1.1\r\n'))
        self.assertIn(b'Host: oauth2.googleapis.com', headers)
        self.assertEqual(parse_qs(body.decode()), {key: [value] for key, value in fields.items()})

    def test_refused_tcp_address_falls_back_to_next_local_address(self):
        with socket.socket() as refused, socket.socket() as listener:
            # Reserve an unlistening port so no unrelated process can claim it.
            refused.bind(('127.0.0.1', 0))
            listener.bind(('127.0.0.1', 0))
            listener.listen(1)
            listener.settimeout(1)
            addresses = [
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', refused.getsockname()),
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', listener.getsockname()),
            ]
            connection = google_auth._DeadlineHTTPSConnection(
                'oauth2.googleapis.com', google_auth._NetworkBudget(4, None))
            try:
                with patch.object(google_auth, '_resolve_addresses', return_value=addresses), \
                     patch.object(ssl.SSLContext, 'wrap_socket', side_effect=lambda sock, **kw: PlainTLS(sock)):
                    connection.connect()
                self.assertEqual(connection.sock.getpeername(), listener.getsockname())
                with listener.accept()[0] as accepted:
                    self.assertEqual(accepted.getpeername(), connection.sock.getsockname())
            finally:
                connection.close()

    def test_token_transport_handles_google_error_and_never_follows_redirect(self):
        payload = b'{"error":"invalid_grant","error_description":"test-private-detail"}'
        wire = (b'HTTP/1.1 400 Bad Request\r\nContent-Length: '+str(len(payload)).encode()+
                b'\r\nConnection: close\r\n\r\n'+payload)
        with self.token_peer(wire):
            with self.assertRaises(google_auth._InvalidGrant) as caught:
                google_auth._request_token({'test': 'fixture'}, None)
        self.assertNotIn('private-detail', str(caught.exception))
        redirect = (b'HTTP/1.1 302 Found\r\nLocation: https://evil.invalid/private-token\r\n'
                    b'Content-Length: 0\r\nConnection: close\r\n\r\n')
        with self.token_peer(redirect):
            with self.assertRaises(google_auth.GoogleAuthError) as caught:
                google_auth._request_token({'test': 'fixture'}, None)
        self.assertNotIn('private-token', str(caught.exception))
        self.assertEqual(self.resolved_hosts, ['oauth2.googleapis.com', 'oauth2.googleapis.com'])

    def test_token_deadline_and_cancellation_include_dns_wait(self):
        for cancelled in (False, True):
            release, finished, cancel = threading.Event(), threading.Event(), threading.Event()
            def resolve(*args, **kwargs):
                try:
                    release.wait(2)
                    return []
                finally:
                    finished.set()
            self.open_patch.stop()
            timer = threading.Timer(0.1, cancel.set)
            try:
                with self.subTest(cancelled=cancelled), patch.object(socket, 'getaddrinfo', side_effect=resolve), \
                     patch.object(google_auth, 'NETWORK_TIMEOUT_SECONDS', 0.25):
                    if cancelled:
                        timer.start()
                    started = time.monotonic()
                    with self.assertRaises(Cancelled if cancelled else google_auth.GoogleAuthError):
                        google_auth._request_token({'test': 'fixture'}, cancel)
                    self.assertLess(time.monotonic()-started, 1.0)
            finally:
                timer.cancel()
                release.set()
                self.assertTrue(finished.wait(1), 'DNS-only worker did not finish after release.')
                self.open_patch.start()

    def test_disconnect_is_local_and_inflight_authorization_cannot_restore_it(self):
        self.connect()
        self.auth.disconnect()
        self.assertTrue(self.auth.status()['client_configured'])
        self.assertFalse(self.auth.status()['connected'])
        count = len(self.requests)
        self.auth.disconnect()
        self.assertEqual(len(self.requests), count)
        def changed(request):
            google_auth.GoogleAuth(home=self.base/'home').disconnect()
            return Response(token_response())
        self.google_response = changed
        with self.assertRaises(google_auth.GoogleAuthError):
            self.auth.connect()
        self.assertFalse(self.auth.status()['connected'])

    def test_cancellation_at_token_response_cannot_publish_credentials(self):
        control = JobControl()
        def cancelled(request):
            control.set()
            return Response(token_response())
        self.google_response = cancelled
        with self.assertRaises(Cancelled):
            self.connect(cancel=control)
        self.assertFalse(self.auth.status()['connected'])


if __name__ == '__main__':
    unittest.main()
