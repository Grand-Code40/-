"""Local pairing of one source with its completed sanitized result, never transcript text."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re

from preferences import atomic_json


@contextmanager
def session_lock(home, *, wait=False):
    """One OS lock for completed-session writes, TXT publication and recovery."""
    state = Path(home).resolve()/'state'
    state.mkdir(parents=True, exist_ok=True)
    with (state/'text-export.lock').open('a+b') as stream:
        if stream.tell() == 0:
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            # LK_LOCK retries for up to ten seconds. Only the background
            # completion writer waits; UI publication/recovery stays immediate.
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def source_stamp(path):
    stat = Path(path).stat()
    return {'size':stat.st_size, 'mtime_ns':stat.st_mtime_ns, 'file_id':stat.st_ino}


def checked_result(home, folder):
    folder = Path(folder).resolve()
    if not folder.is_relative_to((Path(home)/'results').resolve()):
        raise ValueError('Результат должен находиться в папке results программы.')
    data = json.loads((folder/'transcript.json').read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('status') != 'complete' or data.get('anonymized') is not True:
        raise ValueError('Для отправки нужен завершённый обезличенный текст.')
    digest = hashlib.sha256((folder/'transcript.txt').read_bytes()).hexdigest()
    return folder, digest


def save_session(home, source, result, expected_stamp=None):
    home = Path(home).resolve()
    with session_lock(home, wait=True):
        # A crashed publisher has released its OS lock but still owns this undo
        # state. Let export recovery finish before replacing the association.
        if any((home/'temp').glob('text-publish-*/transaction.json')):
            raise OSError('Сначала нужно восстановить прерванное сохранение текста.')
        source = Path(source).resolve()
        folder, digest = checked_result(home, result)
        if json.loads((folder/'transcript.json').read_text(encoding='utf-8')).get('source_kind') == 'youtube':
            raise ValueError('Для YouTube сохраняется только локальный текст, без пары для отправки.')
        stamp = source_stamp(source)
        if expected_stamp is not None and stamp != expected_stamp:
            raise ValueError('Содержимое исходного файла изменилось во время обработки. Повторите транскрипцию.')
        data = {'version':1, 'source':str(source), 'source_stamp':stamp,
                'result':str(folder), 'text_sha256':digest}
        atomic_json(home/'state'/'last-session.json', data)


def save_text_session(home, source_label, result):
    """A YouTube transcript survives deletion of its temporary audio."""
    if not isinstance(source_label,str) or not re.fullmatch(r'YouTube_[A-Za-z0-9_-]{11}',source_label):
        raise ValueError('Некорректная подпись результата YouTube.')
    home = Path(home).resolve()
    with session_lock(home,wait=True):
        if any((home/'temp').glob('text-publish-*/transaction.json')):
            raise OSError('Сначала нужно восстановить прерванное сохранение текста.')
        folder,digest = checked_result(home,result)
        payload = json.loads((folder/'transcript.json').read_text(encoding='utf-8'))
        if payload.get('source_kind') != 'youtube':
            raise ValueError('Ожидался локальный текст YouTube.')
        atomic_json(home/'state'/'last-session.json',{
            'version':2,'kind':'youtube','source_label':source_label,
            'result':str(folder),'text_sha256':digest})


def load_session_data(home):
    try:
        data = json.loads((Path(home)/'state'/'last-session.json').read_text(encoding='utf-8'))
        if not isinstance(data,dict):
            return None
        if data.get('version') == 2:
            label = data.get('source_label')
            if data.get('kind') != 'youtube' or not isinstance(label,str) or not re.fullmatch(r'YouTube_[A-Za-z0-9_-]{11}',label):
                return None
            result,digest = checked_result(home,data['result'])
            payload = json.loads((result/'transcript.json').read_text(encoding='utf-8'))
            if data['text_sha256'] != digest or payload.get('source_kind') != 'youtube':
                return None
            return {**data,'source':Path(label),'result':result}
        source = Path(data['source']).resolve()
        result, digest = checked_result(home, data['result'])
        if data.get('version') != 1 or data['source_stamp'] != source_stamp(source) or data['text_sha256'] != digest:
            return None
        return {**data, 'source':source, 'result':result}
    except (OSError, ValueError, TypeError, KeyError):
        return None


def load_session(home):
    data = load_session_data(home)
    return (data['source'], data['result']) if data else None
