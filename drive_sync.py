"""Explicit handoff to the official Drive client; never verifies a cloud upload.

The caller must verify the saved session's video/result association before export.
Importing this module, discovery and transcription never start Drive or copy files.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import ctypes
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time

from pipeline import Cancelled, HOME, JobControl, NO_WINDOW, RUNS

LOCAL_STATE_ROOT = HOME/'drive-transfers'
CONTENT_CACHE = HOME/'cache'/'google-drive'
SETUP_SCRIPT = Path(__file__).with_name('tools')/'setup_drive.ps1'
MY_DRIVE_NAMES = ('My Drive', 'Мой диск')
VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.mov', '.avi', '.webm', '.m4v', '.wmv',
                    '.mts', '.m2ts', '.mpg', '.mpeg', '.ts', '.3gp', '.ogv', '.flv'}
CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class ConnectionAction:
    kind: str
    message: str
    folders: tuple[Path, ...] = ()


def _registry_values(name):
    if os.name != 'nt':
        return []
    import winreg
    values = []
    # Documented precedence: administrative override, current user, host default.
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r'Software\Policies\Google\DriveFS'),
                      (winreg.HKEY_CURRENT_USER, r'Software\Google\DriveFS'),
                      (winreg.HKEY_LOCAL_MACHINE, r'Software\Google\DriveFS')):
        try:
            with winreg.OpenKey(root, key) as handle:
                value, _ = winreg.QueryValueEx(handle, name)
                if isinstance(value, str) and value.strip():
                    values.append(os.path.expandvars(value))
        except OSError:
            pass
    return values


def _content_cache_path():
    configured = _registry_values('ContentCachePath')
    return Path(configured[0]) if configured else None


def _cache_is_local(cache):
    return cache is not None and cache.resolve().is_relative_to(RUNS.resolve()) and cache.resolve() != RUNS.resolve()


def _configured_mount_points():
    return [Path(value + '\\' if len(value) == 2 and value[1] == ':' else value)
            for value in _registry_values('DefaultMountPoint')]


def _logical_drive_paths():
    if os.name != 'nt':
        return []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return [Path(f'{chr(65 + index)}:/') for index in range(26) if mask & (1 << index)]


def _volume_label(path):
    if os.name != 'nt':
        return ''
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    from ctypes import wintypes
    kernel.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                                            ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetVolumeInformationW.restype = wintypes.BOOL
    label = ctypes.create_unicode_buffer(261)
    filesystem = ctypes.create_unicode_buffer(261)
    if kernel.GetVolumeInformationW(str(path).rstrip('\\/') + '\\', label, len(label), None, None, None,
                                    filesystem, len(filesystem)):
        return label.value
    return ''


def discover_drive_folders() -> list[Path]:
    """Find mounted My Drive roots without reading accounts, tokens or databases."""
    candidates = []
    for volume in [*_configured_mount_points(), *_logical_drive_paths()]:
        if _volume_label(volume).casefold().startswith(('google drive', 'google диск')):
            candidates.append(volume)
    found = set()
    for mount in candidates:
        for name in MY_DRIVE_NAMES:
            candidate = mount/name
            try:
                if candidate.is_dir():
                    found.add(candidate.resolve(strict=True))
            except OSError:
                continue
    return sorted(found, key=lambda path: str(path).casefold())


def _find_drive_executable():
    roots = []
    for variable in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        value = os.environ.get(variable)
        if value:
            roots.extend(Path(value)/'Google'/folder for folder in ('Drive File Stream', 'DriveFS'))
    for root in roots:
        if not root.is_dir():
            continue
        versions = sorted((p for p in root.iterdir() if p.is_dir()),
                          key=lambda p: tuple(int(part) if part.isdigit() else -1
                                              for part in p.name.split('.')), reverse=True)
        for folder in [*versions, root]:
            candidate = folder/'GoogleDriveFS.exe'
            if candidate.is_file():
                return candidate
    return None


def get_connection_action() -> ConnectionAction:
    folders = tuple(discover_drive_folders())
    if folders:
        if not _cache_is_local(_content_cache_path()):
            return ConnectionAction('sign_in', 'Кеш Google Диска нужно перенести на D:. '
                                    'Закройте Google Диск через его меню и повторите подключение.')
        return ConnectionAction('select_folder', 'Выберите папку внутри «Мой диск».', folders)
    if _find_drive_executable():
        return ConnectionAction('sign_in', 'Откройте Google Диск и войдите в аккаунт. Затем выберите «Мой диск».')
    return ConnectionAction('install', 'Установите Google Диск для компьютера и войдите в аккаунт.')


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def launch_setup(*, emit=lambda event: None, cancel=None) -> None:
    """Run only after Connect is clicked; call in a worker, never on the UI thread.

    Cancelling preparation stops only our PowerShell helper. Once the interactive
    installer/client opens, it belongs to the user and is not terminated here.
    """
    _cancelled(cancel)
    script = SETUP_SCRIPT
    if not script.is_file():
        raise RuntimeError('Не найден помощник подключения Google Диска. Переустановите приложение.')
    command = ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
               '-File', str(script), '-Launch']
    emit({'stage': 'drive_setup_preparing'})
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               encoding='utf-8', errors='replace', creationflags=NO_WINDOW)
    lines = queue.Queue()
    def read_output():
        for line in process.stdout:
            lines.put(line)
    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    launched = False
    errors = []
    deadline = time.monotonic() + 180
    try:
        while True:
            if not launched:
                _cancelled(cancel)
            if time.monotonic() > deadline:
                raise TimeoutError('Подключение Google Диска заняло слишком много времени. Попробуйте снова.')
            try:
                line = lines.get(timeout=0.1)
            except queue.Empty:
                line = ''
            if line.startswith('@@'):
                event = json.loads(line[2:])
                if event.get('stage') == 'drive_setup_launching':
                    launched = True
                emit(event)
            elif line.strip():
                errors.append(line.strip())
                errors = errors[-8:]
            if process.poll() is not None:
                reader.join(timeout=2)
                while not lines.empty():
                    line = lines.get_nowait()
                    if line.startswith('@@'):
                        emit(json.loads(line[2:]))
                    elif line.strip():
                        errors.append(line.strip())
                if process.returncode:
                    raise RuntimeError('\n'.join(errors[-8:]) or 'Не удалось подключить Google Диск.')
                return
    finally:
        if process.poll() is None:
            process.terminate()  # Only our helper, not a pre-existing Drive process.
        process.wait(timeout=10)
        reader.join(timeout=2)
        process.stdout.close()


def _state(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _assert_unchanged(path, before):
    if _state(path) != before:
        raise ValueError('Исходный файл изменился во время передачи. Повторите обработку записи.')


def _regular_file(path):
    # Links in a result/target directory could redirect a write or copy private data.
    return path.is_file() and not path.is_symlink() and path.resolve().parent == path.parent.resolve()


@contextmanager
def _transfer_guard(destination):
    """An OS lock in local D: state serializes even two application processes."""
    root = LOCAL_STATE_ROOT.resolve()
    if not root.is_relative_to(RUNS.resolve()) or root == RUNS.resolve():
        raise ValueError('Состояние передачи должно храниться внутри D:\\DrawingAI_runs.')
    root.mkdir(parents=True, exist_ok=True)
    identity = hashlib.sha256(str(destination).casefold().encode('utf-8')).hexdigest()
    with (root/f'{identity}.lock').open('a+b') as stream:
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
        except OSError as error:
            raise ValueError('Эта запись уже передаётся в Google Диск.') from error
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def _matches(source, existing, cancel, *, partial=False):
    if not _regular_file(existing):
        raise ValueError('В папке передачи найден другой файл или ссылка.')
    before = _state(existing)
    size = source.stat().st_size
    if before[2] > size or (not partial and before[2] != size):
        raise ValueError('Файл в Google Диске не совпадает с этой записью; он не перезаписан.')
    with source.open('rb') as original, existing.open('rb') as prior:
        while True:
            _cancelled(cancel)
            chunk = prior.read(CHUNK_SIZE)
            if not chunk:
                break
            if original.read(len(chunk)) != chunk:
                raise ValueError('Файл в Google Диске не совпадает с этой записью; он не перезаписан.')
    _assert_unchanged(existing, before)
    return before


def export_meeting(video: Path, result_folder: Path, drive_folder: Path,
                   cancel=None, emit=lambda event: None, *,
                   expected_source_stamp=None, expected_text_sha256=None) -> Path:
    """Copy only a video and completed anonymized TXT after an explicit user action.

    Reuse matching files, resume matching partials and never replace conflicting
    files. Success means local handoff; check cloud completion in the Drive client.
    Use JobControl for serialized UI cancellation at the final completion boundary.
    """
    _cancelled(cancel)
    video, result, drive = (Path(path).resolve() for path in (video, result_folder, drive_folder))
    roots = [path.resolve() for path in discover_drive_folders()]
    if not drive.is_dir() or not any(drive.is_relative_to(root) for root in roots):
        raise ValueError('Выберите подключённую папку «Мой диск» Google Диска.')
    if any(path.is_relative_to(root) for path in (video, result) for root in roots):
        raise ValueError('Исходная запись и локальные результаты должны находиться вне Google Диска.')
    cache = _content_cache_path()
    if not _cache_is_local(cache):
        raise ValueError('Кеш Google Диска должен находиться на D:. Нажмите «Подключить Google Диск».')
    if video.suffix.lower() not in VIDEO_EXTENSIONS or not _regular_file(video) or video.stat().st_size == 0:
        raise ValueError('Для передачи видео и текста выберите существующий непустой видеофайл.')
    text, metadata = result/'transcript.txt', result/'transcript.json'
    if not _regular_file(text) or not _regular_file(metadata):
        raise ValueError('Не найден завершённый обезличенный результат.')
    metadata_state = _state(metadata)
    try:
        payload = json.loads(metadata.read_text(encoding='utf-8'))
    except (ValueError, OSError) as error:
        raise ValueError('Не удалось проверить обезличивание результата.') from error
    if not isinstance(payload, dict) or payload.get('status') != 'complete' or payload.get('anonymized') is not True:
        raise ValueError('Передавать можно только завершённый обезличенный результат.')
    _assert_unchanged(metadata, metadata_state)
    sources = {f'recording{video.suffix.lower()}': video, 'transcript.txt': text}
    states = {source: _state(source) for source in sources.values()}
    # Expectations come from the completed session, not a fresh UI-thread stat.
    # Check after freezing transfer states so a change across either check fails.
    if expected_source_stamp is not None:
        from session_store import source_stamp
        if source_stamp(video) != expected_source_stamp:
            raise ValueError('Видео изменилось после транскрипции. Обработайте его заново.')
    if expected_text_sha256 is not None and hashlib.sha256(text.read_bytes()).hexdigest() != expected_text_sha256:
        raise ValueError('Текст изменился после транскрипции. Обработайте видео заново.')
    for source, before in states.items():
        _assert_unchanged(source, before)
    identity = hashlib.sha256(str(result).casefold().encode('utf-8')).hexdigest()[:20]
    destination = drive/f'Встреча_{identity}'
    expected = set(sources)
    expected.update(name+'.part' for name in sources)
    total = sum(value[2] for value in states.values())
    copied = 0
    created = set()
    new_directory = False
    with _transfer_guard(destination):
        try:
            _cancelled(cancel)
            if destination.exists():
                if not destination.is_dir() or destination.is_symlink() or destination.resolve().parent != drive:
                    raise ValueError('Папка передачи конфликтует с существующим файлом или ссылкой.')
                if any(path.name not in expected for path in destination.iterdir()):
                    raise ValueError('В папке передачи есть другие файлы. Они не изменены.')
            else:
                destination.mkdir()
                new_directory = True
            # Check every pre-existing file before writing either of the two files.
            existing = {}
            for name, source in sources.items():
                target, part = destination/name, destination/(name+'.part')
                if target.exists() and part.exists():
                    raise ValueError('В папке передачи конфликт готового и временного файла.')
                if target.exists():
                    existing[target] = _matches(source, target, cancel)
                if part.exists():
                    existing[part] = _matches(source, part, cancel, partial=True)
                _assert_unchanged(source, states[source])
            for name, source in sources.items():
                _cancelled(cancel)
                target, part = destination/name, destination/(name+'.part')
                if target in existing:
                    _assert_unchanged(target, existing[target])
                    copied += states[source][2]
                    continue
                offset = existing[part][2] if part in existing else 0
                if part in existing:
                    _assert_unchanged(part, existing[part])
                mode = 'r+b' if part in existing else 'xb'
                with source.open('rb') as original, part.open(mode) as output:
                    if part not in existing:
                        created.add(part)
                    original.seek(offset)
                    output.seek(offset)
                    copied += offset
                    while True:
                        _cancelled(cancel)
                        chunk = original.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        output.write(chunk)
                        copied += len(chunk)
                        emit({'stage': 'drive_copying', 'copied_bytes': copied, 'total_bytes': total})
                    output.flush()
                    os.fsync(output.fileno())
                _assert_unchanged(source, states[source])
                _assert_unchanged(metadata, metadata_state)
                _cancelled(cancel)
                if os.name == 'nt':
                    part.rename(target)  # On Windows rename fails if target exists.
                else:
                    os.link(part, target)  # Do not replace a concurrently created file.
                    part.unlink()
                if part in created:
                    created.remove(part)
                    created.add(target)
            for source, before in states.items():
                _assert_unchanged(source, before)
            _assert_unchanged(metadata, metadata_state)
            if isinstance(cancel, JobControl):
                cancel.publish(lambda: None)
            else:
                _cancelled(cancel)
        except BaseException:
            # Never delete pre-existing files. Only files created by this attempt.
            for path in created:
                try:
                    path.unlink()
                except OSError:
                    pass
            if new_directory:
                try:
                    destination.rmdir()
                except OSError:
                    pass
            raise
    emit({'stage': 'drive_complete', 'folder': str(destination), 'remote_verified': False,
          'message': 'Передано в Google Диск. Состояние загрузки — в приложении Google Диск.'})
    return destination
