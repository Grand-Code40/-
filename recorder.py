"""Owned portable OBS recording. Importing this module never launches or captures anything."""
import configparser
import base64
import ctypes
from ctypes import wintypes
from datetime import datetime
import json
import hashlib
import math
import os
from pathlib import Path
import shutil
import secrets
import socket
import subprocess
import sys
import threading
import time
import uuid

HOME = Path(r'D:\DrawingAI_runs\transcriber-app-2026-11-01')
MIN_START_FREE = 512 * 1024 * 1024
MIN_RUNNING_FREE = 128 * 1024 * 1024


class RecorderError(RuntimeError):
    pass


def fit_video(width, height):
    """Even H.264 dimensions, aspect-fit within 1280x720 without upscaling."""
    if width < 2 or height < 2:
        raise RecorderError('Не удалось определить размер экрана.')
    scale = min(1, 1280 / width, 720 / height)
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)


def _json_write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def _ini_write(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read_dict(values)
    with path.open('w', encoding='utf-8', newline='\n') as stream:
        parser.write(stream, space_around_delimiters=False)


def check_installation(home=HOME):
    runtime = Path(home) / 'recorder' / 'obs-portable'
    required = ('bin/64bit/obs64.exe', 'obs-plugins/64bit/obs-websocket.dll',
                'data/obs-studio', 'portable_mode.txt', 'transcriber-runtime.txt')
    if (not all((runtime / item).exists() for item in required)
            or not (runtime.parent / 'deps/websocket/__init__.py').is_file()):
        raise RecorderError('Модуль записи не установлен. Запустите tools/setup_recorder.ps1 из папки программы.')
    return runtime


def write_configuration(runtime, output, size, encoder, port, password):
    """Write only the dedicated portable configuration; initially there are no capture sources."""
    config = Path(runtime) / 'config/obs-studio'
    width, height = size
    out_width, out_height = fit_video(width, height)
    common = {
        'General': {'FirstRun': 'true', 'LastVersion': str(31 << 24), 'EnableAutoUpdates': 'false'},
        'Basic': {'Profile': 'Meeting', 'ProfileDir': 'Meeting',
                  'SceneCollection': 'Meeting', 'SceneCollectionFile': 'Meeting'},
        'BasicWindow': {'PreviewEnabled': 'false', 'SysTrayEnabled': 'true',
                        'SysTrayWhenStarted': 'true', 'WarnBeforeStoppingRecord': 'false',
                        'RecordWhenStreaming': 'false', 'StudioMode': 'false'},
    }
    for name in ('global.ini', 'user.ini'):
        _ini_write(config / name, common)
    profile = config / 'basic/profiles/Meeting'
    _ini_write(profile / 'basic.ini', {
        'General': {'Name': 'Meeting'},
        'Output': {'Mode': 'Advanced', 'FilenameFormatting': output.stem,
                   'OverwriteIfExists': 'false'},
        # OBS's INI parser unescapes backslash-r and backslash-n, unlike ConfigParser.
        'AdvOut': {'RecType': 'Standard', 'RecFilePath': output.parent.as_posix(), 'RecFormat2': 'mkv',
                   'RecEncoder': encoder, 'Encoder': 'obs_x264',
                   'RecAudioEncoder': 'ffmpeg_aac', 'AudioEncoder': 'ffmpeg_aac',
                   'RecTracks': 1, 'Track1Bitrate': 96, 'TrackIndex': 1,
                   'RecUseRescale': 'false', 'RecRescaleFilter': 0, 'RecSplitFile': 'false'},
        'Video': {'BaseCX': width, 'BaseCY': height, 'OutputCX': out_width, 'OutputCY': out_height,
                  'FPSType': 2, 'FPSNum': 20, 'FPSDen': 1, 'ScaleType': 'bicubic',
                  'ColorFormat': 'NV12', 'ColorSpace': '709', 'ColorRange': 'Partial'},
        'Audio': {'SampleRate': 48000, 'ChannelSetup': 'Stereo'},
    })
    _json_write(profile / 'recordEncoder.json', {
        'rate_control': 'CBR', 'bitrate': 1200, 'max_bitrate': 1200, 'keyint_sec': 2,
        'profile': 'high', 'preset': 'veryfast', 'target_usage': 'TU4', 'latency': 'ultra-low',
        'bf': 2, '__ver': 2,
    })
    _json_write(config / 'basic/scenes/Meeting.json', {
        'name': 'Meeting', 'current_scene': 'Meeting', 'current_program_scene': 'Meeting',
        'scene_order': [{'name': 'Meeting'}],
        'sources': [{'name': 'Meeting', 'id': 'scene', 'versioned_id': 'scene',
                     'settings': {'items': []}}], 'groups': [], 'transitions': [],
    })
    _json_write(config / 'plugin_config/obs-websocket/config.json', {
        'first_load': False, 'server_enabled': True, 'server_port': port,
        'auth_required': True, 'server_password': password, 'alerts_enabled': False,
    })


def _free_bytes(path):
    return shutil.disk_usage(path).free


def _primary_monitor():
    """Read display geometry only; this does not read screen pixels."""
    class MonitorInfo(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT),
                    ('rcWork', wintypes.RECT), ('dwFlags', wintypes.DWORD),
                    ('szDevice', wintypes.WCHAR * 32)]
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user.MonitorFromPoint.restype = wintypes.HANDLE
    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    user.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    previous = user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    try:
        handle = user.MonitorFromPoint(wintypes.POINT(0, 0), 1)
        info = MonitorInfo(); info.cbSize = ctypes.sizeof(info)
        if not user.GetMonitorInfoW(handle, ctypes.byref(info)):
            raise RecorderError('Не удалось определить основной монитор Windows.')
        rect = info.rcMonitor
        return rect.right - rect.left, rect.bottom - rect.top, info.szDevice
    finally:
        if previous:
            user.SetThreadDpiAwarenessContext(previous)


class _Lease:
    """OS lock, released by Windows after a crash; never delete the lock file."""
    def __init__(self, path):
        import msvcrt
        path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = path.open('a+b')
        if path.stat().st_size == 0:
            self.stream.write(b'0'); self.stream.flush()
        self.stream.seek(0)
        try:
            msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            self.stream.close()
            raise RecorderError('Запись уже используется другим окном программы.') from exc

    def close(self):
        if self.stream.closed:
            return
        import msvcrt
        self.stream.seek(0)
        msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
        self.stream.close()


class _OBSClient:
    """Small synchronous obs-websocket v5 RPC wrapper, always authenticated."""
    def __init__(self, port, password, dependencies):
        if str(dependencies) not in sys.path:
            sys.path.insert(0, str(dependencies))
        import websocket
        self.socket = websocket.create_connection(
            f'ws://127.0.0.1:{port}', timeout=2, enable_multithread=True,
            http_no_proxy=['127.0.0.1'], subprotocols=['obswebsocket.json'])
        try:
            hello = json.loads(self.socket.recv())
            auth = hello.get('d', {}).get('authentication')
            if hello.get('op') != 0 or not auth:
                raise RecorderError('Не подтверждён защищённый локальный канал записи.')
            secret = base64.b64encode(hashlib.sha256((password + auth['salt']).encode()).digest()).decode()
            response = base64.b64encode(hashlib.sha256((secret + auth['challenge']).encode()).digest()).decode()
            self.socket.send(json.dumps({'op': 1, 'd': {'rpcVersion': 1, 'eventSubscriptions': 0,
                                                       'authentication': response}}))
            if json.loads(self.socket.recv()).get('op') != 2:
                raise RecorderError('OBS отклонил локальное подключение записи.')
        except Exception:
            self.socket.close()
            raise

    def call(self, request, **data):
        request_id = uuid.uuid4().hex
        self.socket.send(json.dumps({'op': 6, 'd': {'requestType': request, 'requestId': request_id,
                                                   'requestData': data}}))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            message = json.loads(self.socket.recv())
            value = message.get('d', {})
            if message.get('op') != 7 or value.get('requestId') != request_id:
                continue
            status = value.get('requestStatus', {})
            if not status.get('result'):
                raise RecorderError(f"OBS {request}: {status.get('comment', status.get('code', 'ошибка'))}")
            return value.get('responseData', {})
        raise RecorderError('OBS не ответил на команду записи.')

    def close(self):
        self.socket.close()


class _OBSBackend:
    """One owned OBS instance in a kill-on-close Windows Job Object."""
    def __init__(self, runtime, output, size, monitor, media_source, encoder):
        self.runtime, self.output, self.size = Path(runtime), Path(output), size
        self.monitor, self.media_source, self.encoder = monitor, media_source, encoder
        self.process = None
        self.job = None
        self.client = None

    def start(self):
        from windows_job import WindowsJob
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        password = secrets.token_urlsafe(36)
        write_configuration(self.runtime, self.output, self.size, self.encoder, port, password)
        temp = self.runtime.parent / 'temp'; temp.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy(); env.update({'TEMP': str(temp), 'TMP': str(temp)})
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        executable = self.runtime / 'bin/64bit/obs64.exe'
        # Empty scene at launch: capture starts only after ownership and authentication.
        command = [str(executable), '--portable', '--multi', '--minimize-to-tray',
                   '--disable-updater', '--disable-missing-files-check', '--only-bundled-plugins',
                   '--websocket_ipv4_only', '--profile', 'Meeting', '--collection', 'Meeting']
        self.job = WindowsJob()
        self.process = subprocess.Popen(command, cwd=executable.parent, env=env,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, startupinfo=startup,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            self.job.assign(self.process)
        except Exception:
            self.process.terminate(); self.process.wait(timeout=5)
            raise
        deadline = time.monotonic() + 25
        last_error = None
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RecorderError('Отдельный модуль OBS завершился при запуске.')
            try:
                self.client = _OBSClient(port, password, self.runtime.parent / 'deps')
                break
            except (OSError, ValueError, RecorderError) as exc:
                last_error = exc
                time.sleep(.2)
        if self.client is None:
            raise RecorderError(f'Не удалось подключиться к модулю записи OBS: {last_error}')
        if self.client.call('GetProfileList').get('currentProfileName') != 'Meeting':
            raise RecorderError('OBS загрузил неожиданный профиль. Запись не начата.')
        if self.client.call('GetSceneCollectionList').get('currentSceneCollectionName') != 'Meeting':
            raise RecorderError('OBS загрузил неожиданную сцену. Запись не начата.')
        if self.client.call('GetInputList').get('inputs'):
            raise RecorderError('В отдельном OBS обнаружены посторонние источники. Запись не начата.')
        self._configure_inputs()
        self.client.call('StartRecord')
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self.status().get('outputActive'):
                return
            time.sleep(.1)
        raise RecorderError('OBS не смог запустить кодировщик записи.')

    def _configure_inputs(self):
        if self.media_source:
            sources = [('Controlled media', 'ffmpeg_source', {
                'is_local_file': True, 'local_file': str(self.media_source), 'looping': True,
                'restart_on_activate': True, 'close_when_inactive': False,
                'clear_on_media_end': False, 'hw_decode': False,
            })]
        else:
            sources = [('Monitor', 'monitor_capture', {
                'monitor_id': self.monitor, 'capture_cursor': True, 'method': 0, 'force_sdr': True,
            }), ('System audio', 'wasapi_output_capture', {'device_id': 'default', 'use_device_timing': True}),
               ('Microphone', 'wasapi_input_capture', {'device_id': 'default', 'use_device_timing': True})]
        for name, kind, settings in sources:
            result = self.client.call('CreateInput', sceneName='Meeting', inputName=name,
                                      inputKind=kind, inputSettings=settings, sceneItemEnabled=True)
            if kind in ('monitor_capture', 'ffmpeg_source'):
                self.client.call('SetSceneItemTransform', sceneName='Meeting', sceneItemId=result['sceneItemId'],
                                 sceneItemTransform={'positionX': 0, 'positionY': 0, 'alignment': 5,
                                                     'boundsType': 'OBS_BOUNDS_SCALE_INNER',
                                                     'boundsAlignment': 5,
                                                     'boundsWidth': self.size[0], 'boundsHeight': self.size[1]})
            if kind != 'monitor_capture':
                if kind.startswith('wasapi_'):
                    devices = self.client.call('GetInputPropertiesListPropertyItems', inputName=name,
                                               propertyName='device_id')['propertyItems']
                    if not any(x.get('itemEnabled') and x.get('itemValue') != 'default' for x in devices):
                        label = 'микрофон' if kind == 'wasapi_input_capture' else 'устройство воспроизведения'
                        raise RecorderError(f'Не найден {label} Windows. Подключите устройство и повторите запись.')
                self.client.call('SetInputAudioTracks', inputName=name,
                                 inputAudioTracks={str(i): i == 1 for i in range(1, 7)})
                self.client.call('SetInputMute', inputName=name, inputMuted=False)
                self.client.call('SetInputVolume', inputName=name, inputVolumeMul=1.0)
                self.client.call('SetInputAudioMonitorType', inputName=name,
                                 monitorType='OBS_MONITORING_TYPE_NONE')

    def status(self):
        if self.process.poll() is not None:
            raise RecorderError('Модуль записи OBS неожиданно завершился; MKV сохранён на диске.')
        return self.client.call('GetRecordStatus')

    def stop(self):
        self.client.socket.settimeout(15)
        try:
            result = self.client.call('StopRecord')
            deadline = time.monotonic() + 15
            while self.status().get('outputActive'):
                if time.monotonic() > deadline:
                    raise RecorderError('OBS не завершил запись вовремя; MKV оставлен на диске.')
                time.sleep(.1)
            return Path(result['outputPath'])
        finally:
            self.client.socket.settimeout(2)

    def close(self):
        try:
            if self.client:
                try:
                    self.client.close()
                finally:
                    self.client = None
        finally:
            # No process name or global taskkill: only the job we created is terminated.
            if self.job:
                try:
                    self.job.close()
                finally:
                    self.job = None
            if self.process:
                self.process.wait(timeout=8)
                self.process = None


class Recorder:
    """Thread-safe recording lifecycle. Call start/stop/close in a worker thread.

    A local media_source can be supplied for controlled validation instead of live devices.
    The default captures the primary monitor and one copy of each default audio device.
    """
    def __init__(self, home=HOME, *, media_source=None):
        self.home = Path(home)
        self.directory = self.home / 'recordings'
        self.state_path = self.home / 'recorder/session.json'
        self.media_source = Path(media_source).resolve() if media_source else None
        self._mutex = threading.RLock()
        self._lease = None
        self._backend = None
        self._path = None
        self._active = False
        self._seconds = 0.0
        self._bytes = 0
        self._error = ''
        self._encoder = ''
        self._watch_stop = threading.Event()

    def _save(self, state):
        _json_write(self.state_path, {'state': state, 'path': str(self._path) if self._path else None,
                                     'seconds': self._seconds, 'bytes': self._bytes,
                                     'error': self._error, 'encoder': self._encoder})

    def _release(self):
        if self._lease:
            self._lease.close()
            self._lease = None

    def recover(self):
        """Return saved media after a crash without launching or resuming capture."""
        with self._mutex:
            if self._active:
                return self._path
            lease = _Lease(self.home / 'recorder/owner.lock')
            try:
                try:
                    state = json.loads(self.state_path.read_text(encoding='utf-8'))
                    if not isinstance(state, dict):
                        return None
                    path = Path(state.get('path') or '').resolve()
                    seconds = float(state.get('seconds', 0))
                    if not math.isfinite(seconds) or seconds < 0:
                        return None
                    if (path.parent != self.directory.resolve() or path.suffix.lower() != '.mkv'
                            or not path.is_file() or path.stat().st_size == 0):
                        return None
                except (OSError, ValueError, TypeError):
                    return None
                self._path = path
                self._seconds = seconds
                self._bytes = path.stat().st_size
                self._encoder = state.get('encoder', '')
                self._error = state.get('error', '')
                if state.get('state') in ('starting', 'recording', 'stopping'):
                    self._error = 'Предыдущая запись прервалась. Сохранённый MKV можно открыть и обработать.'
                    self._save('interrupted')
                return path
            finally:
                lease.close()

    def start(self):
        with self._mutex:
            if self._active:
                return self._path
            runtime = check_installation(self.home)
            self.directory.mkdir(parents=True, exist_ok=True)
            if _free_bytes(self.directory) < MIN_START_FREE:
                raise RecorderError('Недостаточно места для записи: нужно хотя бы 512 МБ на диске D:.')
            self._lease = _Lease(self.home / 'recorder/owner.lock')
            try:
                if self.media_source:
                    if not self.media_source.is_file():
                        raise RecorderError('Не найден исходный медиафайл для записи.')
                    size, monitor = (1280, 720), None
                else:
                    width, height, monitor = _primary_monitor()
                    size = (width, height)
                self._path = self.directory / (datetime.now().strftime('meeting_%Y-%m-%d_%H-%M-%S_') + uuid.uuid4().hex[:8] + '.mkv')
                self._seconds = 0.0; self._bytes = 0; self._error = ''
                for encoder in ('obs_qsv11_v2', 'obs_x264'):
                    self._encoder = encoder
                    self._save('starting')
                    self._backend = _OBSBackend(runtime, self._path, size, monitor, self.media_source, encoder)
                    try:
                        self._backend.start()
                        break
                    except Exception:
                        self._backend.close()
                        self._backend = None
                        if encoder == 'obs_x264':
                            raise
                        # A failed encoder may still have written a partial MKV: preserve it.
                        if self._path.exists():
                            self._path = self._path.with_stem(self._path.stem + '_cpu')
                self._active = True
                self._save('recording')
                self._watch_stop = threading.Event()
                threading.Thread(target=self._watch, args=(self._watch_stop,),
                                 daemon=True, name='recording-guard').start()
                return self._path
            except Exception as exc:
                self._error = str(exc)
                try:
                    if self._backend:
                        if self._active:
                            try:
                                self._backend.stop()
                            except Exception as stop_error:
                                self._error += f' Завершение MKV: {stop_error}'
                        self._backend.close()
                        self._backend = None
                finally:
                    self._active = False
                    self._watch_stop.set()
                    try:
                        self._save('interrupted')
                    except OSError:
                        # Preserve the original failure even when the disk cannot save metadata.
                        pass
                    finally:
                        self._release()
                if isinstance(exc, RecorderError):
                    raise
                raise RecorderError(f'Не удалось начать запись: {exc}') from exc

    def _watch(self, stop_event):
        while not stop_event.wait(.75):
            with self._mutex:
                if not self._active or stop_event.is_set():
                    return
                try:
                    status = self._backend.status()
                    self._seconds = float(status.get('outputDuration', 0)) / 1000
                    self._bytes = int(status.get('outputBytes', 0))
                    if not status.get('outputActive'):
                        raise RecorderError('Запись неожиданно остановилась. Сохранённый MKV оставлен на диске.')
                    if _free_bytes(self.directory) < MIN_RUNNING_FREE:
                        self._error = 'Запись остановлена: на диске осталось мало места. Видео сохранено.'
                        self.stop()
                        return
                    self._save('recording')
                except Exception as exc:
                    self._error = str(exc)
                    try:
                        self.stop()
                    except Exception:
                        pass
                    return

    def status(self):
        with self._mutex:
            return {'active': self._active, 'seconds': self._seconds, 'bytes': self._bytes,
                    'path': str(self._path) if self._path else None,
                    'error': self._error, 'encoder': self._encoder}

    def stop(self):
        with self._mutex:
            if not self._active:
                if self._path and self._path.is_file() and self._path.stat().st_size:
                    return self._path
                raise RecorderError('Запись ещё не началась.')
            self._watch_stop.set()
            error = None
            try:
                self._save('stopping')
                state = self._backend.status()
                self._seconds = float(state.get('outputDuration', 0)) / 1000
                if state.get('outputActive'):
                    result = self._backend.stop()
                    if result.resolve() != self._path.resolve():
                        raise RecorderError('OBS вернул неожиданный путь записи; исходные файлы сохранены.')
                if not self._path.is_file() or self._path.stat().st_size == 0:
                    raise RecorderError('OBS не сохранил видео. Проверьте свободное место и устройства записи.')
                self._bytes = self._path.stat().st_size
            except Exception as exc:
                error = exc
                self._error = f'Не удалось полностью завершить запись. Сохранённый MKV: {self._path}. {exc}'
            finally:
                self._active = False
                try:
                    if self._backend:
                        self._backend.close()
                        self._backend = None
                    self._save('interrupted' if error else 'complete')
                finally:
                    self._release()
            if error:
                raise RecorderError(self._error) from error
            return self._path if self._path and self._path.is_file() else None

    def close(self):
        with self._mutex:
            if self._active:
                return self.stop()
            self._watch_stop.set()
            try:
                if self._backend:
                    self._backend.close()
                    self._backend = None
            finally:
                self._release()
            return self._path if self._path and self._path.is_file() else None
