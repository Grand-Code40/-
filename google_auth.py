"""Google Desktop OAuth: system browser, PKCE, loopback callback and user DPAPI.

Only drive.file is requested. This module never creates or uploads Drive files.
Tokens, client credentials and authorization URLs must not be logged.
"""
import base64
import ctypes
from ctypes import wintypes
import errno
import hashlib
import http.client
from http.server import HTTPServer
import io
import json
import math
import os
from pathlib import Path
import re
import secrets
import select
import socket
from socketserver import StreamRequestHandler
import ssl
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request
import webbrowser

from pipeline import Cancelled, HOME, JobControl, RUNS


DRIVE_SCOPE = 'https://www.googleapis.com/auth/drive.file'
AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
AUTH_TIMEOUT_SECONDS = 180
NETWORK_TIMEOUT_SECONDS = 15
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_OAUTH_BYTES = 64 * 1024
_MAGIC = b'LTPROTECTED\x01'
_LOCKS = {}
_LOCKS_GUARD = threading.Lock()
_RELOGIN = 'Доступ к Google истёк или отозван. Войдите в Google снова.'


class GoogleAuthError(RuntimeError):
    """A safe user-facing error; never includes remote descriptions or secrets."""


class AuthCancelled(Cancelled):
    pass


class _InvalidGrant(GoogleAuthError):
    pass


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise AuthCancelled()


def _json_object(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate JSON key')
            result[key] = value
        return result
    def invalid_constant(value):
        raise ValueError('Non-finite JSON number')
    data = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_constant)
    if not isinstance(data, dict):
        raise ValueError('Expected JSON object')
    return data


def _dpapi(data, *, protect):
    if os.name != 'nt':
        raise GoogleAuthError('Защищённое хранение Google поддерживается только в Windows.')
    class Blob(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    function = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob),
                        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, destination = Blob(len(data), buffer), Blob()
    # CRYPTPROTECT_UI_FORBIDDEN, deliberately without CRYPTPROTECT_LOCAL_MACHINE.
    try:
        if not function(ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(destination)):
            raise GoogleAuthError('Windows не смог защитить или прочитать данные Google.')
        return ctypes.string_at(destination.pbData, destination.cbData)
    finally:
        ctypes.memset(buffer, 0, len(data))
        if destination.pbData:
            ctypes.memset(destination.pbData, 0, destination.cbData)
            kernel.LocalFree(destination.pbData)


def write_protected_json(path, data):
    """Atomically replace a user-DPAPI JSON object; plaintext never touches disk."""
    if not isinstance(data, dict):
        raise ValueError('Protected state must be a JSON object.')
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError('Protected state is too large.')
    encrypted = _MAGIC + _dpapi(raw, protect=True)
    target, temporary = Path(path), None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='protected-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encrypted)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except OSError:
        raise GoogleAuthError('Не удалось сохранить защищённые данные Google на диске.') from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass  # A remaining temporary file contains only DPAPI ciphertext.


def read_protected_json(path):
    """Return None for absent, corrupt or another Windows user's protected data."""
    try:
        with Path(path).open('rb') as stream:
            raw = stream.read(MAX_JSON_BYTES + 65537)
        if len(raw) > MAX_JSON_BYTES + 65536 or not raw.startswith(_MAGIC):
            return None
        clear = _dpapi(raw[len(_MAGIC):], protect=False)
        if len(clear) > MAX_JSON_BYTES:
            return None
        return _json_object(clear)
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError, GoogleAuthError):
        return None


def _text(value, limit=16384):
    return isinstance(value, str) and 0 < len(value) <= limit and all(33 <= ord(c) <= 126 for c in value)


def _validate_client(document):
    failure = 'Нужен JSON OAuth-клиента типа Desktop app из Google Cloud.'
    if not isinstance(document, dict) or 'web' in document:
        raise GoogleAuthError(failure)
    client = document.get('installed')
    if not isinstance(client, dict):
        raise GoogleAuthError(failure)
    client_id, secret = client.get('client_id'), client.get('client_secret', '')
    if (not _text(client_id, 255) or not re.fullmatch(r'[A-Za-z0-9._-]+\.apps\.googleusercontent\.com', client_id)
            or not isinstance(secret, str) or (secret and not _text(secret, 4096))):
        raise GoogleAuthError(failure)
    if (client.get('auth_uri') not in (AUTH_URL, 'https://accounts.google.com/o/oauth2/auth')
            or client.get('token_uri') != TOKEN_URL):
        raise GoogleAuthError('OAuth JSON содержит неподдерживаемые адреса. Скачайте Desktop app JSON из Google Cloud.')
    redirects = client.get('redirect_uris')
    if not isinstance(redirects, list) or not 1 <= len(redirects) <= 10:
        raise GoogleAuthError(failure)
    try:
        for redirect in redirects:
            if not isinstance(redirect, str) or len(redirect) > 512:
                raise ValueError()
            parsed = urlsplit(redirect)
            if (parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1', '::1')
                    or parsed.username is not None or parsed.password is not None
                    or parsed.query or parsed.fragment or parsed.path not in ('', '/')
                    or (parsed.port is not None and not 0 < parsed.port <= 65535)):
                raise ValueError()
    except ValueError:
        raise GoogleAuthError(failure) from None
    return {'client_id': client_id, 'client_secret': secret, 'auth_uri': AUTH_URL,
            'token_uri': TOKEN_URL, 'redirect_uris': ['http://localhost']}


def _finite_number(value):
    return type(value) in (int, float) and 0 < value < 1e15 and math.isfinite(value)


def _validate_saved_tokens(value):
    if (not isinstance(value, dict) or not _text(value.get('access_token'))
            or not _text(value.get('refresh_token')) or value.get('scope') != DRIVE_SCOPE
            or not _finite_number(value.get('expires_at'))
            or not isinstance(value.get('account_key'), str)
            or not re.fullmatch('[0-9a-f]{64}', value['account_key'])
            or ('refresh_expires_at' in value and not _finite_number(value['refresh_expires_at']))):
        raise GoogleAuthError(_RELOGIN)
    return value


def _tokens_from_response(response, *, previous=None):
    if not isinstance(response, dict):
        raise GoogleAuthError('Google вернул некорректный ответ авторизации. Повторите вход.')
    scope = response.get('scope', previous.get('scope') if previous else None)
    seconds = response.get('expires_in')
    refresh = response.get('refresh_token', previous.get('refresh_token') if previous else None)
    if (not _text(response.get('access_token')) or not _text(refresh)
            or not isinstance(response.get('token_type'), str) or response['token_type'].lower() != 'bearer'
            or not isinstance(scope, str) or scope.split() != [DRIVE_SCOPE]
            or type(seconds) is not int or not 0 < seconds <= 7 * 86400):
        raise GoogleAuthError('Google не предоставил нужный доступ. Повторите вход и разрешите работу с файлами программы.')
    result = {'access_token': response['access_token'], 'refresh_token': refresh,
              'scope': DRIVE_SCOPE, 'expires_at': time.time()+seconds,
              'account_key': previous['account_key'] if previous else secrets.token_hex(32)}
    if 'refresh_token_expires_in' in response:
        duration = response['refresh_token_expires_in']
        if type(duration) is not int or not 0 < duration <= 10 * 365 * 86400:
            raise GoogleAuthError('Google вернул некорректный срок доступа. Повторите вход.')
        result['refresh_expires_at'] = time.time()+duration
    elif previous and 'refresh_expires_at' in previous:
        result['refresh_expires_at'] = previous['refresh_expires_at']
    return result


class _NetworkBudget:
    """One wall-clock deadline shared by DNS, TCP, TLS, headers and body."""
    def __init__(self, seconds, cancel):
        self.deadline, self.cancel = time.monotonic()+seconds, cancel

    def remaining(self):
        _cancelled(self.cancel)
        seconds = self.deadline-time.monotonic()
        if seconds <= 0:
            raise TimeoutError()
        return seconds

    def wait(self, connection, *, writing=False):
        while True:
            timeout = min(0.1, self.remaining())
            # Windows reports a refused nonblocking connect through exceptfds,
            # without marking it writable. Let the caller inspect SO_ERROR.
            readable, writable, exceptional = select.select([] if writing else [connection],
                [connection] if writing else [], [connection], timeout)
            self.remaining()
            if readable or writable or exceptional:
                return


def _resolve_addresses(host, port, budget):
    # getaddrinfo has no cancellable stdlib interface. Its worker does DNS only:
    # it never receives credentials and cannot send a late token request.
    finished, result = threading.Event(), []
    def resolve():
        try:
            result.append(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except OSError:
            result.append(None)
        finally:
            finished.set()
    threading.Thread(target=resolve, name='google-oauth-dns', daemon=True).start()
    while not finished.wait(min(0.05, budget.remaining())):
        pass
    budget.remaining()
    if not result or not result[0]:
        raise OSError('Google address resolution failed')
    return result[0]


class _DeadlineReader(io.RawIOBase):
    def __init__(self, owner):
        self.owner = owner

    def readable(self):
        return True

    def readinto(self, buffer):
        return self.owner.recv_into(buffer)

    def close(self):
        if not self.closed:
            super().close()
            self.owner.release_file()


class _DeadlineSocket:
    """Keep HTTPResponse buffering, but bound every underlying nonblocking read."""
    def __init__(self, connection, budget):
        self.connection, self.budget = connection, budget
        self.files, self.closing = 0, False

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def recv_into(self, buffer):
        while True:
            self.budget.remaining()
            try:
                return self.connection.recv_into(buffer)
            except (BlockingIOError, ssl.SSLWantReadError):
                self.budget.wait(self.connection)
            except ssl.SSLWantWriteError:
                self.budget.wait(self.connection, writing=True)

    def sendall(self, data):
        pending = memoryview(data)
        while pending:
            self.budget.remaining()
            try:
                sent = self.connection.send(pending)
                if not sent:
                    raise OSError('Google connection closed')
                pending = pending[sent:]
            except (BlockingIOError, ssl.SSLWantWriteError):
                self.budget.wait(self.connection, writing=True)
            except ssl.SSLWantReadError:
                self.budget.wait(self.connection)

    def makefile(self, mode):
        if mode != 'rb':
            raise ValueError('Only binary response reading is supported')
        self.files += 1
        return io.BufferedReader(_DeadlineReader(self))

    def release_file(self):
        self.files -= 1
        if self.closing and not self.files:
            self.connection.close()

    def close(self):
        # HTTPConnection closes its socket early for Connection: close, while
        # HTTPResponse still owns a file. Preserve normal socket.makefile life.
        self.closing = True
        if not self.files:
            self.connection.close()


class _DeadlineHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, budget):
        super().__init__(host, timeout=budget.remaining())
        self.budget = budget

    def connect(self):
        raw, secure = None, None
        pending = {errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, 10035, 10036, 10037}
        try:
            for family, kind, protocol, _, address in _resolve_addresses(self.host, self.port, self.budget):
                self.budget.remaining()
                raw = socket.socket(family, kind, protocol)
                raw.setblocking(False)
                code = raw.connect_ex(address)
                while code in pending:
                    self.budget.wait(raw, writing=True)
                    code = raw.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if code in (0, errno.EISCONN, 10056):
                    break
                raw.close()
                raw = None
            if raw is None:
                raise OSError('Google connection failed')
            # HTTPSConnection's default context verifies Google's certificate
            # and hostname. No proxy, redirect or arbitrary host is accepted.
            secure = self._context.wrap_socket(raw, server_hostname=self.host, do_handshake_on_connect=False)
            while True:
                self.budget.remaining()
                try:
                    secure.do_handshake()
                    break
                except ssl.SSLWantReadError:
                    self.budget.wait(secure)
                except ssl.SSLWantWriteError:
                    self.budget.wait(secure, writing=True)
            self.sock = _DeadlineSocket(secure, self.budget)
            secure = raw = None
        finally:
            if secure is not None:
                secure.close()
            elif raw is not None:
                raw.close()


class _TokenResponse:
    def __init__(self, connection, response):
        self.connection, self.response = connection, response
        self.status = response.status

    def read(self, maximum):
        return self.response.read(maximum)

    def close(self):
        try:
            self.response.close()
        finally:
            self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class _TokenTransport:
    def open(self, request, *, timeout, cancel=None):
        if request.full_url != TOKEN_URL:
            raise GoogleAuthError('Неподдерживаемый адрес авторизации Google.')
        connection = _DeadlineHTTPSConnection('oauth2.googleapis.com', _NetworkBudget(timeout, cancel))
        try:
            connection.request('POST', '/token', body=request.data, headers=dict(request.header_items()))
            response = connection.getresponse()
        except BaseException:
            connection.close()
            raise
        wrapped = _TokenResponse(connection, response)
        if response.status >= 400:
            raise HTTPError(TOKEN_URL, response.status, 'OAuth request rejected', response.headers, wrapped)
        return wrapped


_TOKEN_OPENER = _TokenTransport()


def _request_token(fields, cancel):
    _cancelled(cancel)
    request = Request(TOKEN_URL, data=urlencode(fields).encode('ascii'), method='POST',
                      headers={'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'})
    try:
        with _TOKEN_OPENER.open(request, timeout=NETWORK_TIMEOUT_SECONDS, cancel=cancel) as response:
            if response.status != 200:
                raise GoogleAuthError('Google не смог завершить авторизацию. Повторите попытку.')
            raw = response.read(MAX_OAUTH_BYTES+1)
    except HTTPError as exc:
        try:
            raw = exc.read(MAX_OAUTH_BYTES+1)
            payload = _json_object(raw) if len(raw) <= MAX_OAUTH_BYTES else {}
        except (ValueError, TypeError, OSError, RecursionError, http.client.HTTPException):
            payload = {}
        finally:
            exc.close()
        _cancelled(cancel)
        if payload.get('error') == 'invalid_grant':
            raise _InvalidGrant(_RELOGIN) from None
        if payload.get('error') in ('invalid_client', 'unauthorized_client'):
            raise GoogleAuthError('OAuth-клиент Google недействителен. Импортируйте новый Desktop app JSON.') from None
        raise GoogleAuthError('Google не смог завершить авторизацию. Повторите попытку.') from None
    except (URLError, OSError, http.client.HTTPException):
        _cancelled(cancel)
        raise GoogleAuthError('Не удалось связаться с Google. Проверьте подключение и повторите попытку.') from None
    _cancelled(cancel)
    try:
        if len(raw) > MAX_OAUTH_BYTES:
            raise ValueError()
        return _json_object(raw)
    except (ValueError, TypeError, RecursionError):
        raise GoogleAuthError('Google вернул некорректный ответ авторизации. Повторите попытку.') from None


class _CallbackHandler(StreamRequestHandler):
    """Small bounded HTTP parser; no request logging or reflected HTML."""
    def reply(self, status):
        body = ('<!doctype html><meta charset="utf-8"><title>Google — Транскрипция</title>'
                '<p>Вернитесь в программу «Транскрипция». Эту вкладку можно закрыть.</p>').encode('utf-8')
        reasons = {200: 'OK', 400: 'Bad Request', 404: 'Not Found', 405: 'Method Not Allowed',
                   414: 'URI Too Long', 431: 'Request Header Fields Too Large'}
        headers = (f'HTTP/1.1 {status} {reasons[status]}\r\nContent-Type: text/html; charset=utf-8\r\n'
                   f'Content-Length: {len(body)}\r\nCache-Control: no-store\r\n'
                   "Content-Security-Policy: default-src 'none'; frame-ancestors 'none'\r\n"
                   'Referrer-Policy: no-referrer\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n')
        self.wfile.write(headers.encode('ascii')+body)

    def handle(self):
        self._pending = b''
        self._request_deadline = time.monotonic()+1.0
        try:
            self._handle_request()
        except (OSError, ValueError, UnicodeError):
            pass

    def _readline(self, maximum):
        # A socket idle timeout alone lets a peer drip bytes forever. Bound the
        # entire request, including all headers, independently of peer activity.
        while b'\n' not in self._pending and len(self._pending) < maximum:
            remaining = self._request_deadline-time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            self.connection.settimeout(remaining)
            chunk = self.connection.recv(min(4096, maximum-len(self._pending)))
            if not chunk:
                break
            self._pending += chunk
        end = self._pending.find(b'\n')
        length = min(end+1 if end >= 0 else len(self._pending), maximum)
        line, self._pending = self._pending[:length], self._pending[length:]
        return line

    def _handle_request(self):
        first = self._readline(8193)
        if len(first) > 8192:
            return self.reply(414)
        parts = first.decode('ascii').strip().split(' ')
        if len(parts) != 3 or parts[2] not in ('HTTP/1.0', 'HTTP/1.1'):
            return self.reply(400)
        if parts[0] != 'GET':
            return self.reply(405)
        headers, total = {}, len(first)
        for _ in range(33):
            line = self._readline(8193)
            total += len(line)
            if len(line) > 8192 or total > 16384:
                return self.reply(431)
            if line in (b'\r\n', b'\n'):
                break
            if not line or b':' not in line:
                return self.reply(400)
            name, value = line.decode('ascii').split(':', 1)
            name = name.strip().lower()
            if name in headers:
                return self.reply(400)
            headers[name] = value.strip()
        else:
            return self.reply(431)
        if (headers.get('host') != self.server.expected_host or 'transfer-encoding' in headers
                or headers.get('content-length', '0') != '0'):
            return self.reply(400)
        parsed = urlsplit(parts[1])
        if parsed.scheme or parsed.netloc or parsed.fragment:
            return self.reply(400)
        if parsed.path != self.server.callback_path:
            return self.reply(404)
        try:
            query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=16)
        except ValueError:
            return self.reply(400)
        if any(len(values) != 1 for values in query.values()):
            return self.reply(400)
        state = query.get('state', [''])[0]
        if not state.isascii() or not secrets.compare_digest(state, self.server.expected_state):
            return self.reply(400)
        if ('code' in query) == ('error' in query):
            return self.reply(400)
        if 'code' in query:
            code = query['code'][0]
            if not _text(code, 4096):
                return self.reply(400)
            self.server.result = ('code', code)
        else:
            self.server.result = ('error', None)
        self.reply(200)


class _CallbackServer(HTTPServer):
    allow_reuse_address = False

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(0.5)
        return connection, address

    def handle_error(self, request, client_address):
        pass  # Never emit a request path, authorization code or query to stderr.


class GoogleAuth:
    def __init__(self, home=HOME):
        self.home = Path(home).resolve()
        root = RUNS.resolve()
        if self.home == root or not self.home.is_relative_to(root):
            raise GoogleAuthError(f'Данные Google должны храниться внутри {RUNS}.')
        self.path = self.home/'google-auth'/'state.bin'
        with _LOCKS_GUARD:
            self._lock = _LOCKS.setdefault(os.path.normcase(str(self.path.resolve())), threading.RLock())

    def _load(self):
        data = read_protected_json(self.path)
        if (not data or data.get('schema') != 1 or not isinstance(data.get('revision'), str)
                or not re.fullmatch('[0-9a-f]{64}', data['revision'])):
            return None
        try:
            client = _validate_client({'installed': data.get('client')})
        except GoogleAuthError:
            return None
        try:
            tokens = _validate_saved_tokens(data.get('tokens'))
        except GoogleAuthError:
            tokens = None
        return {'schema': 1, 'revision': data['revision'], 'client': client, 'tokens': tokens}

    def _configured(self):
        data = self._load()
        if data is None:
            raise GoogleAuthError('Сначала импортируйте JSON OAuth-клиента Desktop app из Google Cloud.')
        return data

    def status(self):
        data = self._load()
        tokens = data.get('tokens') if data else None
        connected = bool(tokens and tokens.get('refresh_expires_at', float('inf')) > time.time())
        return {'client_configured': data is not None, 'connected': connected,
                'account_key': tokens['account_key'] if connected else ''}

    def import_client_file(self, path):
        try:
            with Path(path).open('rb') as stream:
                raw = stream.read(MAX_OAUTH_BYTES+1)
            if len(raw) > MAX_OAUTH_BYTES:
                raise ValueError()
            client = _validate_client(_json_object(raw))
        except (OSError, ValueError, TypeError, RecursionError):
            raise GoogleAuthError('Не удалось прочитать Desktop app JSON. Выберите файл, скачанный из Google Cloud.') from None
        with self._lock:
            write_protected_json(self.path, {'schema': 1, 'revision': secrets.token_hex(32),
                                            'client': client, 'tokens': None})
        return self.status()

    def connect(self, cancel=None, emit=lambda event: None):
        _cancelled(cancel)
        with self._lock:
            data = self._configured()
        verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')
        try:
            server = _CallbackServer(('127.0.0.1', 0), _CallbackHandler)
        except OSError:
            raise GoogleAuthError('Не удалось открыть локальное окно входа Google. Повторите попытку.') from None
        with server:
            server.timeout = 0.1
            server.expected_state, server.callback_path = state, '/oauth/'+secrets.token_urlsafe(24)
            server.expected_host = f'127.0.0.1:{server.server_port}'
            server.result = None
            redirect = 'http://'+server.expected_host+server.callback_path
            url = AUTH_URL+'?'+urlencode({'client_id': data['client']['client_id'], 'redirect_uri': redirect,
                'response_type': 'code', 'scope': DRIVE_SCOPE, 'state': state,
                'code_challenge': challenge, 'code_challenge_method': 'S256',
                'access_type': 'offline', 'prompt': 'consent select_account'})
            _cancelled(cancel)
            emit({'stage': 'drive_auth_waiting'})
            deadline = time.monotonic()+AUTH_TIMEOUT_SECONDS
            try:
                opened = webbrowser.open(url, new=1, autoraise=True)
            except (OSError, webbrowser.Error):
                opened = False
            if not opened:
                raise GoogleAuthError('Не удалось открыть системный браузер. Настройте браузер по умолчанию и повторите вход.')
            while server.result is None:
                _cancelled(cancel)
                if time.monotonic() >= deadline:
                    raise GoogleAuthError('Время ожидания входа Google истекло. Нажмите «Войти в Google» снова.')
                server.handle_request()
            _cancelled(cancel)
            kind, code = server.result
        if kind != 'code':
            raise GoogleAuthError('Вход в Google отменён или разрешение не предоставлено. Повторите вход, когда будете готовы.')
        fields = {'client_id': data['client']['client_id'], 'code': code, 'code_verifier': verifier,
                  'redirect_uri': redirect, 'grant_type': 'authorization_code'}
        if data['client']['client_secret']:
            fields['client_secret'] = data['client']['client_secret']
        tokens = _tokens_from_response(_request_token(fields, cancel))
        def commit():
            current = self._configured()
            if current['revision'] != data['revision']:
                raise GoogleAuthError('Настройки Google изменились во время входа. Повторите вход.')
            write_protected_json(self.path, dict(data, revision=secrets.token_hex(32), tokens=tokens))
        with self._lock:
            if isinstance(cancel, JobControl):
                cancel.publish(commit)
            else:
                _cancelled(cancel)
                commit()
        emit({'stage': 'drive_auth_complete'})
        return self.status()

    def access_token(self, cancel=None, force_refresh=False):
        _cancelled(cancel)
        with self._lock:
            data = self._configured()
            tokens = data['tokens']
            if not tokens:
                raise GoogleAuthError(_RELOGIN)
            if tokens.get('refresh_expires_at', float('inf')) <= time.time():
                self.disconnect()
                raise GoogleAuthError(_RELOGIN)
            if not force_refresh and tokens['expires_at'] > time.time()+60:
                return tokens['access_token']
            fields = {'client_id': data['client']['client_id'], 'refresh_token': tokens['refresh_token'],
                      'grant_type': 'refresh_token'}
            if data['client']['client_secret']:
                fields['client_secret'] = data['client']['client_secret']
            try:
                response = _request_token(fields, cancel)
            except _InvalidGrant:
                self.disconnect()
                raise GoogleAuthError(_RELOGIN) from None
            refreshed = _tokens_from_response(response, previous=tokens)
            _cancelled(cancel)
            current = self._configured()
            if current['revision'] != data['revision']:
                raise GoogleAuthError('Подключение Google изменилось. Повторите отправку.')
            write_protected_json(self.path, dict(data, tokens=refreshed))
            return refreshed['access_token']

    def disconnect(self):
        """Forget local tokens. Does not revoke the entire Cloud project's grant."""
        with self._lock:
            data = self._load()
            if data is not None:
                write_protected_json(self.path, dict(data, revision=secrets.token_hex(32), tokens=None))
