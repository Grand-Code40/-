"""Small local preferences, written atomically; no transcript text or credentials."""
import json
import os
from pathlib import Path
import tempfile


DEFAULTS = {'text_timestamps':True, 'speakers':True, 'drive_folder':'',
            'coach_enabled':False,'coach_model':'gpt-5.6-luna',
            'coach_profile':'mom-test','coach_profile_version':1,'coach_session_tokens':150000}


def load_settings(path):
    result = DEFAULTS.copy()
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        for key, default in DEFAULTS.items():
            if isinstance(data.get(key), type(default)):
                result[key] = data[key]
    except (OSError,ValueError,TypeError,AttributeError):
        pass
    return result


def load_preferences(path):
    return load_settings(path)['text_timestamps']


def save_preferences(path, text_timestamps):
    settings = load_settings(path)
    settings['text_timestamps'] = bool(text_timestamps)
    save_settings(path, settings)


def save_settings(path, settings):
    values = {key:settings.get(key, default) for key, default in DEFAULTS.items()}
    if any(not isinstance(values[key], type(default)) for key, default in DEFAULTS.items()):
        raise ValueError('Некорректные настройки программы.')
    atomic_json(path, values)


def atomic_json(path, data):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,
                                         prefix='settings-',suffix='.tmp',delete=False) as stream:
            temporary=Path(stream.name)
            json.dump(data,stream,ensure_ascii=False)
        os.replace(temporary,path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
