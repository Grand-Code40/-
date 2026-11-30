"""Explicit, resumable Drive REST uploads of an original video and sanitized TXT.

Explicit archive setup creates the root folder. Only upload_meeting sends content.
No Drive-wide searches, sync client,
or implicit uploads are used. Session URLs are bearer-like secrets and are kept
only in user-DPAPI protected state on D:. The transport never follows redirects.

Protocol references:
https://developers.google.com/workspace/drive/api/guides/manage-uploads
https://developers.google.com/workspace/drive/api/reference/rest/v3/files/generateIds
"""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import socket
import stat
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from google_auth import GoogleAuth, read_protected_json, write_protected_json
from pipeline import Cancelled, HOME, JobControl, RUNS

API = 'https://www.googleapis.com/drive/v3'
UPLOAD = 'https://www.googleapis.com/upload/drive/v3/files'
CHUNK_SIZE = 8 * 1024 * 1024  # Drive requires multiples of 256 KiB except the last chunk.
MAX_RETRIES = 4
MAX_RESPONSE = 1024 * 1024
REQUEST_TIMEOUT_SECONDS = 120
FOLDER_MIME = 'application/vnd.google-apps.folder'
FILE_FIELDS = 'id,name,mimeType,parents,trashed,appProperties,size,md5Checksum'
VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.mov', '.avi', '.webm', '.m4v', '.wmv',
                    '.mts', '.m2ts', '.mpg', '.mpeg', '.ts', '.3gp', '.ogv', '.flv'}
PROTOCOL_ERROR = 'Google Диск вернул некорректный ответ. Повторите отправку.'
RETRY_ERROR = 'Google Диск временно недоступен. Проверьте интернет и повторите отправку; прогресс сохранён.'


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict
    body: bytes


class _Transient(Exception):
    pass


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def _pause(cancel, attempt):
    deadline = time.monotonic() + min(2 ** attempt, 16)
    while time.monotonic() < deadline:
        _cancelled(cancel)
        time.sleep(min(0.1, max(0, deadline - time.monotonic())))
    _cancelled(cancel)


def _file_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', value):
        raise RuntimeError(PROTOCOL_ERROR)
    return value


def _validated_url(url, *, session=False):
    try:
        parsed = urlsplit(url)
        if (not isinstance(url, str) or len(url) > 8192 or parsed.scheme != 'https'
                or parsed.netloc != 'www.googleapis.com' or parsed.fragment
                or any(ord(char) < 33 or ord(char) > 126 for char in url)):
            raise ValueError()
        valid_path = (parsed.path in ('/drive/v3/about', '/drive/v3/files',
                                     '/drive/v3/files/generateIds', '/upload/drive/v3/files')
                      or re.fullmatch(r'/drive/v3/files/[A-Za-z0-9_-]{1,200}', parsed.path))
        if not valid_path:
            raise ValueError()
        if session:
            query = parse_qs(parsed.query, strict_parsing=True)
            if (parsed.path != '/upload/drive/v3/files' or query.get('uploadType') != ['resumable']
                    or len(query.get('upload_id', [])) != 1 or not query['upload_id'][0]):
                raise ValueError()
        return parsed
    except (ValueError, TypeError, AttributeError):
        raise RuntimeError(PROTOCOL_ERROR) from None


def _http_request(method, url, headers, body=b'', *, cancel=None):
    """Bound the entire attempt, including drip-fed headers/body and connect.

    A socket's idle timeout alone does not bound HTTPResponse's buffered reads.
    The supervisor shuts down the active socket on cancellation/deadline. DNS or
    TLS setup may finish later, so connect/send also check the shared boundary
    before any HTTP bytes can be sent by a late network worker.
    """
    _cancelled(cancel)
    parsed = _validated_url(url)
    deadline = time.monotonic() + REQUEST_TIMEOUT_SECONDS
    aborted, finished = threading.Event(), threading.Event()
    sockets, result = [], {}
    socket_lock = threading.Lock()

    def check_boundary():
        _cancelled(cancel)
        if aborted.is_set() or time.monotonic() >= deadline:
            raise TimeoutError('Превышено время запроса к Google Диску.')

    class BoundedConnection(http.client.HTTPSConnection):
        def connect(self):
            check_boundary()
            super().connect()
            # getresponse() can clear connection.sock for Connection: close
            # while HTTPResponse still owns the live socket through makefile().
            with socket_lock:
                sockets.append(self.sock)
            check_boundary()

        def send(self, data):
            check_boundary()
            super().send(data)
            check_boundary()

    connection = BoundedConnection('www.googleapis.com', timeout=min(20, REQUEST_TIMEOUT_SECONDS))

    def transfer():
        response = None
        try:
            check_boundary()
            target = parsed.path + ('?' + parsed.query if parsed.query else '')
            connection.request(method, target, body=body, headers=headers)
            check_boundary()
            response = connection.getresponse()
            check_boundary()
            payload = response.read(MAX_RESPONSE + 1)
            if len(payload) > MAX_RESPONSE:
                raise RuntimeError(PROTOCOL_ERROR)
            result['response'] = Response(response.status, {k.lower(): v for k, v in response.getheaders()}, payload)
        except BaseException as error:
            result['error'] = error
        finally:
            try:
                if response is not None:
                    response.close()
            finally:
                try:
                    connection.close()
                finally:
                    finished.set()

    worker = threading.Thread(target=transfer, name='drive-http', daemon=True)
    worker.start()
    try:
        while not finished.wait(0.05):
            check_boundary()
        if 'error' in result:
            raise result['error']
        return result['response']
    except BaseException:
        aborted.set()
        with socket_lock:
            active = [*sockets, connection.sock]
        for stream in active:
            if stream is not None:
                try:
                    stream.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    stream.close()
                except OSError:
                    pass
        raise


def _json(response):
    try:
        return _json_object(response.body)
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise RuntimeError(PROTOCOL_ERROR) from None


def _json_object(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError()
            result[key] = value
        return result
    def invalid_constant(value):
        raise ValueError()
    value = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_constant)
    if not isinstance(value, dict):
        raise ValueError()
    return value


class _Client:
    def __init__(self, auth, cancel, emit, check_inputs):
        self.auth, self.cancel, self.emit, self.check_inputs = auth, cancel, emit, check_inputs
        self.account_key = auth.status().get('account_key')

    def _check_account(self):
        if self.auth.status().get('account_key') != self.account_key:
            raise RuntimeError('Google аккаунт изменился во время отправки. Повторите отправку для выбранного аккаунта.')

    def request(self, method, url, *, body=b'', headers=None, allowed=(200,), retry=True):
        _validated_url(url)
        attempt, refresh_used, force_refresh = 0, False, False
        while True:
            _cancelled(self.cancel)
            self._check_account()
            token = self.auth.access_token(cancel=self.cancel, force_refresh=force_refresh)
            force_refresh = False
            self._check_account()
            request_headers = {'Authorization': 'Bearer ' + token, 'Content-Length': str(len(body)),
                               **(headers or {})}
            if method != 'GET':
                self.check_inputs()
            try:
                response = _http_request(method, url, request_headers, body, cancel=self.cancel)
            except (OSError, http.client.HTTPException):
                response = None
            if response is not None and response.status == 401:
                if refresh_used:
                    raise RuntimeError('Не удалось подтвердить вход в Google. Подключите Google Диск заново.')
                refresh_used, force_refresh = True, True
                continue
            transient = response is None or response.status in (408, 429, 500, 502, 503, 504)
            if response is not None and response.status == 403:
                try:
                    reasons = [e.get('reason') for e in _json(response).get('error', {}).get('errors', [])]
                except (RuntimeError, AttributeError, TypeError):
                    reasons = []
                transient = any(reason in ('rateLimitExceeded', 'userRateLimitExceeded') for reason in reasons)
            if transient:
                if not retry:
                    raise _Transient()
                if attempt >= MAX_RETRIES:
                    raise RuntimeError(RETRY_ERROR) from None
                attempt += 1
                self.emit({'stage': 'drive_retrying', 'attempt': attempt})
                _pause(self.cancel, attempt)
                continue
            if response.status in allowed:
                return response
            if response.status == 403:
                raise RuntimeError('Google Диск не разрешил отправку. Проверьте доступ приложения и свободное место в аккаунте.')
            raise RuntimeError(f'Google Диск отклонил запрос (HTTP {response.status}). Повторите отправку.')

    def ids(self, count):
        value = _json(self.request('GET', API + '/files/generateIds?' + urlencode({'count': count, 'space': 'drive'})))
        ids = value.get('ids')
        if not isinstance(ids, list) or len(ids) != count:
            raise RuntimeError(PROTOCOL_ERROR)
        checked = [_file_id(value) for value in ids]
        if len(set(checked)) != count:
            raise RuntimeError(PROTOCOL_ERROR)
        return checked

    def get(self, file_id):
        response = self.request('GET', API + '/files/' + _file_id(file_id) + '?' + urlencode({'fields': FILE_FIELDS}),
                                allowed=(200, 404))
        return None if response.status == 404 else _json(response)


def _state(path):
    item = path.stat()
    return item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns


@contextmanager
def _read_lease(path):
    """Keep Windows writers/deletion out while we hash and send the same file."""
    if os.name != 'nt':
        with path.open('rb') as stream:
            yield stream
        return
    import ctypes
    from ctypes import wintypes
    import msvcrt
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ValueError('Не удалось зафиксировать исходные файлы. Закройте программы, изменяющие запись или текст.')
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        kernel.CloseHandle(handle)
        raise ValueError('Не удалось открыть исходный файл для отправки.') from None
    with os.fdopen(descriptor, 'rb') as stream:
        yield stream


def _regular(path):
    try:
        return (not path.is_symlink() and stat.S_ISREG(path.stat().st_mode)
                and path.resolve().parent == path.parent.resolve())
    except OSError:
        return False


class _Inputs:
    def __init__(self, video, result, stack, cancel, expected_source_stamp, expected_text_sha256):
        video, result = Path(video).absolute(), Path(result).resolve()
        text, metadata = result/'transcript.txt', result/'transcript.json'
        if video.suffix.lower() not in VIDEO_EXTENSIONS or not _regular(video) or video.stat().st_size == 0:
            raise ValueError('Для отправки выберите существующий непустой видеофайл.')
        if not _regular(text) or not _regular(metadata):
            raise ValueError('Не найден завершённый обезличенный результат.')
        self.paths = (video.resolve(), text, metadata)
        self.streams = {path: stack.enter_context(_read_lease(path)) for path in self.paths}
        self.states = {path: _state(path) for path in self.paths}
        self.check()
        try:
            raw = self.streams[metadata].read(16 * 1024 * 1024 + 1)
            if len(raw) > 16 * 1024 * 1024:
                raise ValueError()
            payload = _json_object(raw)
        except (ValueError, OSError, UnicodeError, RecursionError):
            raise ValueError('Не удалось проверить обезличивание результата.') from None
        if not isinstance(payload, dict) or payload.get('status') != 'complete' or payload.get('anonymized') is not True:
            raise ValueError('Отправлять можно только завершённый обезличенный результат.')
        if payload.get('source_kind') == 'youtube':
            raise ValueError('Результат YouTube сохраняется локально и не отправляется на Google Диск.')
        before = self.states[self.paths[0]]
        stamp = {'size': before[2], 'mtime_ns': before[3], 'file_id': before[1]}
        if expected_source_stamp is not None and stamp != expected_source_stamp:
            raise ValueError('Видео изменилось после транскрипции. Обработайте его заново.')
        self.files = []
        for role, path, name, mime in (('video', self.paths[0], 'recording' + video.suffix.lower(), 'application/octet-stream'),
                                       ('text', text, 'transcript.txt', 'text/plain')):
            sha256, md5 = hashlib.sha256(), hashlib.md5()
            stream = self.streams[path]
            while True:
                _cancelled(cancel)
                chunk = stream.read(CHUNK_SIZE)
                if not chunk:
                    break
                sha256.update(chunk)
                md5.update(chunk)
            stream.seek(0)
            self.files.append({'role': role, 'path': path, 'name': name, 'mime': mime,
                               'size': self.states[path][2], 'sha256': sha256.hexdigest(),
                               'md5': md5.hexdigest(), 'stream': stream})
        if expected_text_sha256 is not None and self.files[1]['sha256'] != expected_text_sha256:
            raise ValueError('Текст изменился после транскрипции. Обработайте видео заново.')
        self.check()
        self.identity = hashlib.sha256(str(result).casefold().encode('utf-8')).hexdigest()[:32]
        self.fingerprint = {'source': str(self.paths[0]).casefold(), 'source_stamp': stamp,
                            'metadata_sha256': hashlib.sha256(raw).hexdigest(),
                            'files': [{key: file[key] for key in ('name', 'size', 'sha256', 'md5')} for file in self.files]}
        self.total = sum(file['size'] for file in self.files)

    def check(self):
        try:
            for path, before in self.states.items():
                item = os.fstat(self.streams[path].fileno())
                current = item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns
                if current != before or _state(path) != before:
                    raise ValueError()
        except (OSError, ValueError):
            raise ValueError('Исходный файл изменился во время отправки. Повторите обработку записи.') from None


@contextmanager
def _guard(home, account):
    root = (Path(home)/'drive-api-transfers').resolve()
    if not root.is_relative_to(RUNS.resolve()) or root == RUNS.resolve():
        raise ValueError('Состояние передачи должно храниться внутри D:\\DrawingAI_runs.')
    root.mkdir(parents=True, exist_ok=True)
    directory = root/hashlib.sha256(account.encode()).hexdigest()
    directory.mkdir(exist_ok=True)
    if directory.resolve().parent != root:
        raise ValueError('Небезопасная папка состояния передачи.')
    with (directory/'transfer.lock').open('a+b') as stream:
        stream.seek(0, os.SEEK_END)
        if not stream.tell():
            stream.write(b'\0')
            stream.flush()
        stream.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError('В этом аккаунте уже выполняется отправка. Дождитесь её завершения.') from None
        try:
            yield directory
        finally:
            stream.seek(0)
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def _read_state(path):
    if path.is_symlink():
        raise ValueError('Небезопасный файл состояния передачи.')
    data = read_protected_json(path)
    if path.exists() and data is None:
        raise ValueError('Не удалось прочитать сохранённую передачу. Состояние не перезаписано.')
    return data


def _properties(role, meeting=None):
    return {'app': 'local-transcriber', 'role': role, **({'meeting': meeting} if meeting else {})}


def _metadata(file_id, name, mime, properties, parent=None):
    return {'id': file_id, 'name': name, 'mimeType': mime, 'appProperties': properties,
            **({'parents': [parent]} if parent else {})}


def _matches_remote(remote, metadata, file=None):
    if (remote.get('id') != metadata['id'] or remote.get('name') != metadata['name']
            or remote.get('mimeType') != metadata['mimeType'] or remote.get('trashed') is not False
            or remote.get('appProperties') != metadata['appProperties']
            or ('parents' in metadata and remote.get('parents') != metadata['parents'])):
        raise ValueError('Файл или папка в Google Диске не совпадает с этой передачей; данные не перезаписаны.')
    if file is not None:
        if remote.get('size') != str(file['size']) or remote.get('md5Checksum') != file['md5']:
            raise ValueError('Размер или контрольная сумма файла в Google Диске не совпадает с исходным файлом.')


def _folder(client, metadata):
    remote = client.get(metadata['id'])
    if remote is None:
        response = client.request('POST', API + '/files?' + urlencode({'fields': 'id'}),
                                  headers={'Content-Type': 'application/json; charset=UTF-8'},
                                  body=json.dumps(metadata, ensure_ascii=False).encode(), allowed=(200, 201, 409))
        if response.status != 409 and _json(response).get('id') != metadata['id']:
            raise RuntimeError(PROTOCOL_ERROR)
        remote = client.get(metadata['id'])
    if remote is None:
        raise RuntimeError(PROTOCOL_ERROR)
    _matches_remote(remote, metadata)


def _transfer_home(home):
    home = Path(home).resolve()
    if not home.is_relative_to(RUNS.resolve()) or home == RUNS.resolve():
        raise ValueError('Состояние передачи должно храниться внутри D:\\DrawingAI_runs.')
    return home


def _drive_account(client):
    about = _json(client.request('GET', API + '/about?' + urlencode({'fields': 'user(permissionId)'})))
    user = about.get('user')
    account = user.get('permissionId') if isinstance(user, dict) else None
    if not isinstance(account, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', account):
        raise RuntimeError(PROTOCOL_ERROR)
    return account


def _read_archive_root(path, account):
    root = _read_state(path)
    if root is not None:
        if root.get('version') != 1 or root.get('account') != account:
            raise ValueError('Сохранённая передача принадлежит другому аккаунту.')
        _file_id(root.get('id'))
    return root


def _reserve_archive_root(client, path, account):
    root = {'version': 1, 'account': account, 'id': client.ids(1)[0]}
    write_protected_json(path, root)
    return root


def _ensure_archive_root(client, root):
    _folder(client, _metadata(root['id'], 'Транскрипция', FOLDER_MIME, _properties('root')))


def prepare_archive(*, home=HOME, cancel=None, emit=lambda event: None):
    """Prepare or verify the shared root without sending a recording."""
    _cancelled(cancel)
    home = _transfer_home(home)
    client = _Client(GoogleAuth(home), cancel, emit, lambda: None)
    account = _drive_account(client)
    with _guard(home, account) as directory:
        path = directory/'account.bin'
        root = _read_archive_root(path, account) or _reserve_archive_root(client, path, account)
        _ensure_archive_root(client, root)
        client._check_account()
        if isinstance(cancel, JobControl):
            cancel.publish(lambda: None)
        else:
            _cancelled(cancel)
        return {'folder_url': 'https://drive.google.com/drive/folders/' + root['id']}


def _offset(response, size, maximum=None):
    value = response.headers.get('range')
    if value is None:
        return 0
    match = re.fullmatch(r'bytes=0-([0-9]{1,20})', value) if isinstance(value, str) else None
    if match is None:
        raise RuntimeError(PROTOCOL_ERROR)
    offset = int(match.group(1)) + 1
    if offset > size or (maximum is not None and offset > maximum):
        raise RuntimeError(PROTOCOL_ERROR)
    return offset


def _upload_file(client, file, entry, metadata, save, progress):
    remote = client.get(entry['id'])
    if remote is not None:
        _matches_remote(remote, metadata, file)
        progress(file['size'])
        return
    restarts, failures = 0, 0
    while True:
        _cancelled(client.cancel)
        session = entry.get('session')
        if session:
            _validated_url(session, session=True)
            response = client.request('PUT', session, headers={'Content-Range': f"bytes */{file['size']}"},
                                      allowed=(200, 201, 308, 404, 410))
            if response.status in (200, 201):
                if _json(response).get('id') != entry['id']:
                    raise RuntimeError(PROTOCOL_ERROR)
                progress(file['size'])
                return
            if response.status in (404, 410):
                restarts += 1
                if restarts > 2:
                    raise RuntimeError(RETRY_ERROR)
                entry.pop('session', None)
                save()
                remote = client.get(entry['id'])
                if remote is not None:
                    _matches_remote(remote, metadata, file)
                    progress(file['size'])
                    return
                continue
            offset = _offset(response, file['size'])
        else:
            response = client.request('POST', UPLOAD + '?' + urlencode({'uploadType': 'resumable', 'fields': 'id'}),
                                      headers={'Content-Type': 'application/json; charset=UTF-8',
                                               'X-Upload-Content-Type': file['mime'],
                                               'X-Upload-Content-Length': str(file['size'])},
                                      body=json.dumps(metadata, ensure_ascii=False).encode(), allowed=(200, 201, 409))
            if response.status == 409:
                remote = client.get(entry['id'])
                if remote is None:
                    raise RuntimeError(PROTOCOL_ERROR)
                _matches_remote(remote, metadata, file)
                progress(file['size'])
                return
            session = response.headers.get('location')
            _validated_url(session, session=True)
            entry['session'] = session
            save()  # Durable before any data PUT, including when cancellation raced the POST.
            offset = 0
        while offset < file['size'] or file['size'] == 0:
            _cancelled(client.cancel)
            client.check_inputs()
            file['stream'].seek(offset)
            chunk = file['stream'].read(min(CHUNK_SIZE, file['size'] - offset))
            if len(chunk) != min(CHUNK_SIZE, file['size'] - offset):
                raise ValueError('Исходный файл изменился во время отправки.')
            end = offset + len(chunk)
            content_range = f"bytes {offset}-{end - 1}/{file['size']}" if chunk else 'bytes */0'
            try:
                response = client.request('PUT', session, body=chunk,
                                          headers={'Content-Type': file['mime'], 'Content-Range': content_range},
                                          allowed=(200, 201, 308, 404, 410), retry=False)
            except _Transient:
                failures += 1
                if failures > MAX_RETRIES:
                    raise RuntimeError(RETRY_ERROR) from None
                client.emit({'stage': 'drive_retrying', 'attempt': failures})
                _pause(client.cancel, failures)
                break  # Query the server before sending more: the chunk may already be accepted.
            if response.status in (404, 410):
                break  # Status probe handles expiry and preserves the preallocated file ID.
            if response.status in (200, 201):
                if _json(response).get('id') != entry['id']:
                    raise RuntimeError(PROTOCOL_ERROR)
                entry['acknowledged'] = file['size']
                save()
                progress(file['size'])
                return
            next_offset = _offset(response, file['size'], end)
            if next_offset <= offset:
                failures += 1
                if failures > MAX_RETRIES:
                    raise RuntimeError(RETRY_ERROR)
                _pause(client.cancel, failures)
                break
            failures = 0
            offset = next_offset
            entry['acknowledged'] = offset
            save()
            progress(offset)
        else:
            # A 308 claiming all bytes still requires a final 200/201 status response.
            failures += 1
            if failures > MAX_RETRIES:
                raise RuntimeError(PROTOCOL_ERROR)
            _pause(client.cancel, failures)


def upload_meeting(video, result_folder, *, home=HOME, cancel=None, emit=lambda event: None,
                   expected_source_stamp=None, expected_text_sha256=None) -> dict:
    """Upload only on an explicit user action; return only after both remote hashes match.

    Retrying this function resumes protected sessions, including after a process
    restart. Cancellation does not delete already accepted cloud data. The same
    preallocated IDs are reused and existing conflicting files are never changed.
    """
    _cancelled(cancel)
    home = _transfer_home(home)
    emit({'stage': 'drive_preparing'})
    with ExitStack() as stack:
        inputs = _Inputs(video, result_folder, stack, cancel, expected_source_stamp, expected_text_sha256)
        client = _Client(GoogleAuth(home), cancel, emit, inputs.check)
        account = _drive_account(client)
        directory = stack.enter_context(_guard(home, account))
        root_path, meeting_path = directory/'account.bin', directory/(inputs.identity + '.bin')
        root, meeting = _read_archive_root(root_path, account), _read_state(meeting_path)
        if meeting is not None:
            if (meeting.get('version') != 1 or meeting.get('account') != account
                    or meeting.get('fingerprint') != inputs.fingerprint or root is None
                    or meeting.get('root_id') != root['id']):
                raise ValueError('Исходные данные изменились после начала отправки. Обработайте запись заново.')
            _file_id(meeting.get('id'))
            entries = meeting.get('files')
            if not isinstance(entries, dict) or set(entries) != {'video', 'text'}:
                raise RuntimeError(PROTOCOL_ERROR)
            for entry in entries.values():
                if not isinstance(entry, dict):
                    raise RuntimeError(PROTOCOL_ERROR)
                _file_id(entry.get('id'))
                if 'session' in entry:
                    _validated_url(entry['session'], session=True)
        if root is None:
            root = _reserve_archive_root(client, root_path, account)
        if meeting is None:
            ids = client.ids(3)
            meeting = {'version': 1, 'account': account, 'root_id': root['id'], 'id': ids[0],
                       'fingerprint': inputs.fingerprint,
                       'files': {'video': {'id': ids[1]}, 'text': {'id': ids[2]}}}
            write_protected_json(meeting_path, meeting)
        save = lambda: write_protected_json(meeting_path, meeting)
        _ensure_archive_root(client, root)
        _folder(client, _metadata(meeting['id'], 'Встреча_' + inputs.identity[:20], FOLDER_MIME,
                                  _properties('meeting', inputs.identity), root['id']))
        completed = 0
        remote_files = []
        for file in inputs.files:
            entry = meeting['files'][file['role']]
            metadata = _metadata(entry['id'], file['name'], file['mime'],
                                 _properties(file['role'], inputs.identity), meeting['id'])
            def progress(offset):
                emit({'stage': 'drive_uploading', 'uploaded_bytes': completed + offset,
                      'total_bytes': inputs.total, 'file_name': file['name']})
            _upload_file(client, file, entry, metadata, save, progress)
            completed += file['size']
            remote_files.append((metadata, file))
        emit({'stage': 'drive_verifying'})
        for metadata, file in remote_files:
            remote = client.get(metadata['id'])
            if remote is None:
                raise RuntimeError('Не удалось проверить файл в Google Диске. Повторите отправку.')
            _matches_remote(remote, metadata, file)
        inputs.check()
        client._check_account()
        result = {'folder_url': 'https://drive.google.com/drive/folders/' + meeting['id'], 'remote_verified': True}
        def publish():
            emit({'stage': 'drive_complete', **result})
        if isinstance(cancel, JobControl):
            cancel.publish(publish)
        else:
            _cancelled(cancel)
            publish()
        return result
