"""GUI-independent local job control, cancellation and atomic result publication."""
from dataclasses import dataclass
from datetime import datetime
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
import uuid

RUNS = Path(r'D:\DrawingAI_runs')
HOME = RUNS/'transcriber-app-2026-11-01'
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


class Cancelled(Exception):
    pass


class JobControl:
    def __init__(self):
        self.event = threading.Event()
        self.lock = threading.Lock()
        self.published = False

    def is_set(self):
        return self.event.is_set()

    def set(self):
        with self.lock:
            if self.published:
                return False
            self.event.set()
            return True

    def publish(self, action):
        with self.lock:
            if self.event.is_set():
                raise Cancelled()
            action()
            self.published = True


@dataclass
class Settings:
    home: Path = HOME
    asr_home: Path = RUNS/'gigaam-2026-11-02'
    pii_home: Path = RUNS/'pii-comparison-2026-11-01'
    diarization_home: Path = RUNS/'diarization-2026-11-01'
    vad_enabled: bool = True
    english_home: Path = RUNS/'transcriber-english-2026-11-13'


def check_installation(settings, *, speakers=False, language='ru', fast_english=False):
    from transcribe import model_files_present
    for runtime in (settings.pii_home,):
        if not (runtime/'.venv/Scripts/python.exe').is_file():
            raise RuntimeError(f'Не найдено установленное окружение: {runtime}')
    if language != 'en' and not model_files_present(settings.asr_home/'models/gigaam'):
        raise RuntimeError('Не найдена модель GigaAM v3. Запустите Setup.cmd для восстановления.')
    components = ('deps/imageio_ffmpeg/__init__.py', 'bin/ffmpeg.exe')
    if language != 'en':
        components += ('runtime/GigaAM/gigaam/model.py', 'deps/sentencepiece/__init__.py',
                       'audio_deps/torchaudio/__init__.py')
    for relative in components:
        if not (settings.asr_home/relative).is_file():
            raise RuntimeError('Не установлены компоненты распознавания. Запустите Setup.cmd для восстановления.')
    if language != 'ru':
        from whisper_asr import check_installation as check_english
        check_english(settings.english_home, detect=language == 'auto', fast=fast_english)
    if language != 'en':
        for relative in ('model.safetensors', 'config.json', 'tokenizer.json', 'encoder_config/config.json'):
            path = settings.pii_home/'models/metrika'/relative
            if not path.is_file() or path.stat().st_size == 0:
                raise RuntimeError('Не найдены файлы Metrika. Восстановите папку models/metrika в окружении обезличивания.')
    if speakers:
        from diarization import check_installation as check_diarization
        check_diarization(settings.diarization_home)


def run_stage(command, env, cancel, emit):
    from windows_job import WindowsJob
    if cancel.is_set():
        raise Cancelled()
    ownership = WindowsJob()
    process = None
    lines = queue.Queue()
    reader = None
    def read_output():
        try:
            for line in process.stdout:
                lines.put(line)
        finally:
            lines.put(None)
    error_message = 'Этап обработки завершился с ошибкой.'
    try:
        bootstrap = Path(__file__).with_name('process_bootstrap.py')
        process = subprocess.Popen([command[0], '-B', str(bootstrap)], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   encoding='utf-8', errors='replace', env=env, creationflags=NO_WINDOW)
        ownership.assign(process)
        process.stdin.write(json.dumps(command, ensure_ascii=False)+'\n')
        process.stdin.close()
        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        def receive(line):
            nonlocal error_message
            if line and line.startswith('@@'):
                event = json.loads(line[2:])
                if event.get('stage') == 'error':
                    error_message = event.get('message', error_message)
                emit(event)
        while True:
            if cancel.is_set():
                raise Cancelled()
            try:
                line = lines.get(timeout=0.15)
            except queue.Empty:
                line = None
            receive(line)
            if process.poll() is not None:
                ownership.close()
                reader.join(timeout=2)
                while not lines.empty():
                    receive(lines.get_nowait())
                break
        if process.wait() != 0:
            raise RuntimeError(error_message)
        if cancel.is_set():
            raise Cancelled()
    finally:
        try:
            ownership.close()
        finally:
            if process is not None:
                if process.poll() is None:
                    process.kill()  # Assignment failure: bootstrap has not received a command.
                process.wait(timeout=10)
                if reader:
                    reader.join(timeout=2)
                if process.stdin and not process.stdin.closed:
                    process.stdin.close()
                process.stdout.close()


def run_pipeline(source, *, settings=None, start=0.0, duration=None, text_timestamps=True, speakers=False,
                 cancel=None, emit=lambda event: None, source_kind='file', on_transcribed=None, language='ru'):
    settings = settings or Settings()
    cancel = cancel or JobControl()
    if not isinstance(cancel, JobControl):
        raise TypeError('run_pipeline requires JobControl for synchronized cancellation.')
    if source_kind not in ('file','youtube'):
        raise ValueError('Неизвестный источник транскрипции.')
    if language not in ('ru', 'en', 'auto'):
        raise ValueError('Неизвестный режим определения языка речи.')
    source = Path(source).resolve()
    if not source.is_file():
        raise ValueError('Выберите существующий аудио- или видеофайл.')
    if not math.isfinite(start) or start < 0 or (duration is not None and (not math.isfinite(duration) or duration <= 0)):
        raise ValueError('Проверьте начало и длительность фрагмента.')
    home = settings.home.resolve()
    if not home.is_relative_to(RUNS.resolve()) or home == RUNS.resolve():
        raise ValueError('Рабочая папка должна находиться внутри D:\\DrawingAI_runs.')
    asr_python = settings.pii_home/'.venv'/'Scripts'/'python.exe'
    pii_python = settings.pii_home/'.venv'/'Scripts'/'python.exe'
    captions = source_kind == 'youtube' and source.suffix == '.json'
    if captions:
        speakers = False
    else:
        check_installation(settings, speakers=speakers, language=language, fast_english=source_kind == 'youtube')
    for folder in ('temp', 'results', 'cache'):
        (home/folder).mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.pop('PYTHONDONTWRITEBYTECODE', None)
    env.update(PYTHONUTF8='1', PYTHONPYCACHEPREFIX=str(home/'cache'/'python'), HF_HUB_OFFLINE='1',
               TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', DO_NOT_TRACK='1',
               TEMP=str(home/'temp'), TMP=str(home/'temp'), HF_HOME=str(home/'cache'/'huggingface'),
               XDG_CACHE_HOME=str(home/'cache'))
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='job-', dir=home/'temp') as temporary:
        job = Path(temporary).resolve()
        request = dict(home=str(home), source=str(source), asr_home=str(settings.asr_home),
                       pii_home=str(settings.pii_home), start=start, duration=duration,
                       text_timestamps=bool(text_timestamps), speakers=bool(speakers),
                       source_kind=source_kind, language=language, english_home=str(settings.english_home),
                       vad_enabled=settings.vad_enabled,
                       diarization_home=str(settings.diarization_home))
        (job/'request.json').write_text(json.dumps(request, ensure_ascii=False), encoding='utf-8')
        worker = Path(__file__).with_name('worker.py')
        if cancel.is_set():
            raise Cancelled()
        if captions:
            import shutil
            raw = job/'captions.json'
            shutil.copyfile(source, raw)
            (job/'recognition-result.json').write_text(json.dumps({'file':str(raw)}), encoding='utf-8')
        else:
            run_stage([str(asr_python), str(worker), 'transcribe', str(job)], env, cancel, emit)
        if on_transcribed is not None:
            on_transcribed()
        run_stage([str(pii_python), str(worker), 'anonymize', str(job)], env, cancel, emit)
        if cancel.is_set():
            raise Cancelled()
        final = (job/'final').resolve()
        payload = json.loads((final/'transcript.json').read_text(encoding='utf-8'))
        if payload.get('status') != 'complete' or payload.get('anonymized') is not True:
            raise RuntimeError('Не получен завершённый обезличенный результат.')
        if payload.get('source_kind','file') != source_kind:
            raise RuntimeError('Не подтверждён тип источника транскрипции.')
        result_language = payload.get('language', 'ru' if language == 'ru' else None)
        valid_languages = ('ru', 'en') if language == 'auto' else (language,)
        if language == 'auto' and payload.get('segments') == []:
            valid_languages += ('und',)
        if result_language not in valid_languages:
            raise RuntimeError('Не применён выбранный язык речи.')
        if payload.get('text_timestamps', True) != bool(text_timestamps):
            raise RuntimeError('Не применён выбранный формат текста.')
        if payload.get('speakers', False) != bool(speakers):
            raise RuntimeError('Не применён выбранный режим спикеров.')
        if payload.get('vad_enabled', False) != (settings.vad_enabled and not captions):
            raise RuntimeError('Не применена фильтрация пауз. Обновите компоненты программы.')
        for filename in ('transcript.txt', 'transcript.srt'):
            if not (final/filename).is_file():
                raise RuntimeError('Не все файлы результата сохранены.')
        destination = (home/'results'/f'Запись_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}').resolve()
        if not final.is_relative_to(job) or not destination.is_relative_to(home/'results'):
            raise RuntimeError('Некорректный путь публикации результата.')
        cancel.publish(lambda: final.replace(destination))
    emit({'stage': 'complete', 'folder': str(destination), 'replacements': payload['replacements'],
          'seconds': round(time.perf_counter()-started, 2)})
    return destination
