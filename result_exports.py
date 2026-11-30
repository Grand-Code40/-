"""Local presentation of completed anonymized segments; no inference or network.

transcript.json and SRT remain the original recognition record. text-export.json
is the authority for the current TXT presentation. A small undo journal keeps TXT,
the local copy, preferences and the frozen source pairing recoverable together.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile

from preferences import DEFAULTS
from session_store import checked_result, load_session_data, session_lock, source_stamp
from transcribe import format_text


@dataclass(frozen=True)
class TextExport:
    path: Path
    text: str
    changed: bool
    speakers_available: bool
    paired: bool
    preserved_edit: bool = False


def _digest(content):
    return hashlib.sha256(content).hexdigest() if content is not None else None


def _read(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _json(data):
    return json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')


def _write(path, content):
    with path.open('wb') as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


def _target(home, relative):
    """Restrict journal recovery to the exact kinds of files this module owns."""
    path = (home/relative).resolve()
    if not path.is_relative_to(home):
        raise ValueError('Некорректный путь сохранённого текста.')
    parts = path.relative_to(home).parts
    allowed = (parts == ('settings.json',) or parts == ('state', 'last-session.json') or
               (len(parts) == 2 and parts[0] == 'Транскрипции' and path.suffix == '.txt') or
               (len(parts) >= 3 and parts[0] == 'results' and
                parts[-1] in ('transcript.txt', 'text-export.json')))
    if not allowed:
        raise ValueError('Некорректный путь сохранённого текста.')
    return path


def _staging_path(home, staging):
    staging = staging.resolve()
    if staging.parent != (home/'temp').resolve() or not staging.name.startswith('text-publish-'):
        raise ValueError('Некорректная временная папка текста.')
    return staging


def _clean_staging(home, staging):
    shutil.rmtree(_staging_path(home, staging))


def _archive_conflicts(home, staging, conflicts):
    staging = _staging_path(home, staging)
    directory = (home/'temp'/'recovery-conflicts').resolve()
    if directory.parent != (home/'temp').resolve():
        raise ValueError('Некорректная папка восстановления текста.')
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory/staging.name
    suffix = 2
    while destination.exists():
        destination = directory/f'{staging.name}-{suffix}'
        suffix += 1
    if destination.resolve().parent != directory:
        raise ValueError('Некорректная папка восстановления текста.')
    _write(staging/'recovery.json', _json({'version': 1, 'preserved_files': conflicts}))
    # Move the whole validated directory: keep its journal and sanitized backups,
    # but remove it from the active recovery scan. Never replace an old archive.
    os.rename(staging, destination)


def _recover_one(home, staging):
    staging = _staging_path(home, staging)
    journal = staging/'transaction.json'
    if not journal.exists():
        _clean_staging(home, staging)
        return
    try:
        data = json.loads(journal.read_text(encoding='utf-8'))
        if data['version'] != 1 or not isinstance(data['files'], list):
            raise ValueError()
        entries, paths = [], set()
        for index, entry in enumerate(data['files']):
            path = _target(home, entry['path'])
            if path in paths or not isinstance(entry['after'], str) or not re.fullmatch(r'[0-9a-f]{64}', entry['after']):
                raise ValueError()
            paths.add(path)
            before = (staging/f'{index}.old').read_bytes() if entry['before'] is not None else None
            if _digest(before) != entry['before']:
                raise ValueError()
            entries.append((index, path, before, entry))
        conflicts = []
        for index, path, before, entry in reversed(entries):
            current = _digest(_read(path))
            if current == entry['before']:
                continue
            if current != entry['after']:
                conflicts.append(entry['path'])
                continue
            if before is None:
                path.unlink()
            else:
                rollback = staging/f'{index}.rollback'
                _write(rollback, before)
                os.replace(rollback, path)
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError('Не удалось восстановить сохранение текста. Файлы изменились; исходный результат сохранён.') from error
    if conflicts:
        _archive_conflicts(home, staging, conflicts)
        return
    journal.unlink()
    _clean_staging(home, staging)


def _recover_exports(home):
    for staging in sorted((home/'temp').glob('text-publish-*')):
        if staging.is_dir():
            _recover_one(home, staging)


def recover_exports(home):
    """Undo interrupted local publications before restoring the last session."""
    home = Path(home).resolve()
    with session_lock(home):
        _recover_exports(home)


def _publish(home, changes, guards, source_guard=None):
    changes = {path: value for path, value in changes.items() if _read(path) != value}
    if not changes:
        return
    temporary_root = home/'temp'
    temporary_root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='text-publish-', dir=temporary_root))
    journal = staging/'transaction.json'
    entries = []
    try:
        for index, (path, after) in enumerate(changes.items()):
            path = _target(home, str(path.relative_to(home)))
            before = _read(path)
            if before is not None:
                _write(staging/f'{index}.old', before)
            _write(staging/f'{index}.new', after)
            entries.append({'path': str(path.relative_to(home)),
                            'before': _digest(before), 'after': _digest(after)})
        # Targets are untouched until a complete, fsynced undo record is visible.
        # A crash while preparing it leaves only disposable staging data.
        pending_journal = staging/'transaction.pending'
        _write(pending_journal, _json({'version': 1, 'files': entries}))
        os.replace(pending_journal, journal)
        for path, expected in guards.items():
            if _digest(_read(path)) != expected:
                raise ValueError('Файлы изменились во время сохранения. Повторите выбор формата.')
        if source_guard and source_stamp(source_guard[0]) != source_guard[1]:
            raise ValueError('Исходный файл изменился во время сохранения. Формат не изменён.')
        for index, entry in enumerate(entries):
            path = _target(home, entry['path'])
            if _digest(_read(path)) != entry['before']:
                raise ValueError('Файлы изменились во время сохранения. Повторите выбор формата.')
            path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging/f'{index}.new', path)
    except Exception:
        _recover_one(home, staging)
        raise
    journal.unlink()
    _clean_staging(home, staging)


def _segments(payload):
    if (not isinstance(payload, dict) or payload.get('status') != 'complete' or
            payload.get('anonymized') is not True or not isinstance(payload.get('segments'), list)):
        raise ValueError('Для смены формата нужен завершённый обезличенный результат с сегментами.')
    segments = payload['segments']
    previous = 0
    for segment in segments:
        if not isinstance(segment, dict) or not isinstance(segment.get('text'), str):
            raise ValueError('Сохранённые сегменты текста повреждены.')
        start, end = segment.get('start'), segment.get('end')
        if (type(start) not in (int, float) or type(end) not in (int, float) or
                not math.isfinite(start) or not math.isfinite(end) or start < previous or end < start):
            raise ValueError('Сохранённые временные метки повреждены.')
        previous = start
        speaker = segment.get('speaker')
        if speaker is not None and (type(speaker) is not int or speaker < 1):
            raise ValueError('Сохранённые метки спикеров повреждены.')
    available = payload.get('speakers') is True and all('speaker' in segment for segment in segments)
    if payload.get('speakers') is True and not available:
        raise ValueError('Сохранённые метки спикеров неполны.')
    return segments, available


def _export_name(source, result, preview):
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', source.stem).strip(' .')[:80] or 'Запись'
    if re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])', stem):
        stem = '_'+stem
    match = re.search(r'_(\d{8})_(\d{6})_', result.name)
    moment = (datetime.strptime(''.join(match.groups()), '%Y%m%d%H%M%S') if match else
              datetime.fromtimestamp((result/'transcript.json').stat().st_mtime))
    return f'{stem} — {moment:%Y-%m-%d %H-%M-%S}'+(' — фрагмент' if preview else '')


def _unused_export(directory, stem):
    candidate = directory/f'{stem}.txt'
    index = 2
    while candidate.exists():
        candidate = directory/f'{stem} ({index}).txt'
        index += 1
    return candidate


def publish_result(home, source, result, *, text_timestamps=True, speakers=True, settings=None, preview=False):
    home, source = Path(home).resolve(), Path(source).resolve()
    with session_lock(home):
        return _publish_result(home, source, result, text_timestamps, speakers, settings, preview)


def _publish_result(home, source, result, text_timestamps, speakers, settings, preview):
    _recover_exports(home)
    result, _ = checked_result(home, result)
    metadata_path, text_path = result/'transcript.json', result/'transcript.txt'
    metadata = metadata_path.read_bytes()
    payload = json.loads(metadata)
    segments, available = _segments(payload)
    current = text_path.read_bytes()
    current_hash = _digest(current)
    current_text = current.decode('utf-8-sig').replace('\r\n', '\n')
    manifest_path = result/'text-export.json'
    manifest_bytes = _read(manifest_path)
    manifest = json.loads(manifest_bytes) if manifest_bytes is not None else None
    if manifest is not None:
        if (not isinstance(manifest, dict) or manifest.get('version') != 1 or
                manifest.get('json_sha256') != _digest(metadata) or manifest.get('text_sha256') != current_hash):
            raise ValueError('Сохранённый текст изменён вручную. Он оставлен без изменений; сохраните свои правки отдельно.')
    elif current_text != format_text(segments, text_timestamps=payload.get('text_timestamps', True)):
        raise ValueError('Сохранённый текст изменён вручную. Он оставлен без изменений; сохраните свои правки отдельно.')
    shown = segments if speakers and available else [{k: v for k, v in s.items() if k != 'speaker'} for s in segments]
    text = format_text(shown, text_timestamps=text_timestamps)
    content = current if text == current_text else text.encode('utf-8-sig')
    digest = _digest(content)
    export_directory = home/'Транскрипции'
    preserved = False
    export_path = None
    export_hash = None
    if manifest is not None:
        name = manifest.get('filename')
        if not isinstance(name, str) or Path(name).name != name or Path(name).suffix != '.txt':
            raise ValueError('Некорректное имя локальной копии текста.')
        export_path = _target(home, str(Path('Транскрипции')/name))
        existing_export = _read(export_path)
        if existing_export is not None and _digest(existing_export) != manifest.get('export_sha256'):
            preserved, export_path = True, None
        else:
            export_hash = _digest(existing_export)
    if export_path is None:
        export_path = _unused_export(export_directory, _export_name(source, result, preview))
    guards = {metadata_path: _digest(metadata), text_path: _digest(current),
              manifest_path: _digest(manifest_bytes), export_path: export_hash}
    session_path = home/'state'/'last-session.json'
    session_bytes = _read(session_path)
    session = load_session_data(home)
    text_only = bool(session and session.get('kind') == 'youtube')
    paired = bool(session and session['result'] == result and (
        (text_only and payload.get('source_kind') == 'youtube' and session['source_label'] == source.name)
        or (not text_only and session['source'] == source)))
    changes = {text_path: content, export_path: content,
               manifest_path: _json({'version': 1, 'json_sha256': _digest(metadata),
                                     'text_sha256': digest, 'export_sha256': digest,
                                     'filename': export_path.name, 'text_timestamps': bool(text_timestamps),
                                     'speakers': bool(speakers and available)})}
    source_guard = None
    if paired:
        guards[session_path] = _digest(session_bytes)
        if text_only:
            changes[session_path] = _json({'version':2,'kind':'youtube',
                'source_label':session['source_label'],'result':str(result),'text_sha256':digest})
        else:
            changes[session_path] = _json({**session, 'source': str(source), 'result': str(result),
                                           'text_sha256': digest})
            source_guard = (source, session['source_stamp'])
    if settings is not None:
        settings = {key: settings.get(key, default) for key, default in DEFAULTS.items()}
        if any(type(settings[key]) is not type(default) for key, default in DEFAULTS.items()):
            raise ValueError('Некорректные настройки программы.')
        settings_path = home/'settings.json'
        guards[settings_path] = _digest(_read(settings_path))
        changes[settings_path] = _json(settings)
    _publish(home, changes, guards, source_guard)
    return TextExport(export_path, text, digest != current_hash, available, paired, preserved)
