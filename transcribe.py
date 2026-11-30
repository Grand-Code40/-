"""Offline Windows audio/video transcription and shared timestamped output."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import wave

from gigaam_asr import (DEFAULT_HOME, MODEL_ID, MODEL_REVISION, SAMPLE_RATE,
                        Recognizer, model_files_present, prepare_runtime)

AUDIO_PATTERNS = ('*.wav', '*.mp3', '*.m4a', '*.aac', '*.flac', '*.ogg', '*.opus',
                  '*.wma', '*.m4b', '*.aif', '*.aiff', '*.amr', '*.oga')
VIDEO_PATTERNS = ('*.mp4', '*.mkv', '*.mov', '*.avi', '*.webm', '*.wmv', '*.m4v')
MEDIA_FILE_TYPES = (
    ('Аудио и видео', AUDIO_PATTERNS + VIDEO_PATTERNS),
    ('Аудиофайлы', AUDIO_PATTERNS),
    ('Видеофайлы', VIDEO_PATTERNS),
    ('Все файлы', '*.*'),
)


def parse_time(value: str) -> float:
    """Accept seconds, MM:SS or HH:MM:SS; never accept NaN/negative time."""
    parts = value.split(':')
    if not 1 <= len(parts) <= 3:
        raise ValueError('Время: секунды, ММ:СС или ЧЧ:ММ:СС')
    numbers = [float(part) for part in parts]
    if any(not math.isfinite(n) or n < 0 for n in numbers):
        raise ValueError('Время должно быть конечным неотрицательным числом')
    if len(parts) > 1 and (any(n != int(n) for n in numbers[:-1]) or any(n >= 60 for n in numbers[1:])):
        raise ValueError('Минуты и секунды после двоеточия должны быть меньше 60')
    total = 0.0
    for number in numbers:
        total = total * 60 + number
    return total


def timestamp(seconds: float, srt: bool = False) -> str:
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError('Invalid timestamp')
    milliseconds = round(seconds * 1000)
    seconds, ms = divmod(milliseconds, 1000)
    minutes, sec = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f'{hours:02}:{minute:02}:{sec:02}{"," if srt else "."}{ms:03}'


def normalize_chunks(chunks: list[dict], offset: float, duration: float, *, keep_zero_duration=False) -> list[dict]:
    """Convert clip-relative model timestamps to bounded source timestamps."""
    result = []
    for index, chunk in enumerate(chunks):
        text = ' '.join(chunk['text'].split())
        if not text:
            continue
        start = float(chunk['start'])
        end = chunk['end']
        if not math.isfinite(start):
            raise ValueError('Модель вернула некорректную временную метку')
        if end is None or float(end) < 0:
            end = chunks[index + 1]['start'] if index + 1 < len(chunks) else duration
        end = float(end)
        if not math.isfinite(end):
            raise ValueError('Модель вернула некорректную временную метку')
        start = max(0.0, min(start, duration))
        end = max(start, min(end, duration))
        if end > start or keep_zero_duration:
            result.append({'start': round(offset + start, 3), 'end': round(offset + end, 3), 'text': text})
    return result


def normalize_words(words, offset: float, duration: float) -> list[dict]:
    chunks = [{'start': word.start_ts, 'end': word.end_ts, 'text': word.word} for word in words]
    return normalize_chunks(chunks, offset, duration, keep_zero_duration=True)


def ffmpeg_command(executable: str, source: Path, target: Path, start: float,
                   duration: float | None, audio_track: int) -> list[str]:
    command = [executable, '-nostdin', '-hide_banner', '-loglevel', 'error']
    if start:
        command += ['-ss', f'{start:g}']
    command += ['-i', str(source)]
    if duration is not None:
        command += ['-t', f'{duration:g}']
    return command + ['-map', f'0:a:{audio_track}', '-vn', '-sn', '-dn', '-ac', '1',
                      '-ar', str(SAMPLE_RATE), '-c:a', 'pcm_s16le', '-f', 'wav', '-y', str(target)]


def decode_audio(executable: str, source: Path, target: Path, start: float,
                 duration: float | None, audio_track: int) -> None:
    process = subprocess.run(ffmpeg_command(executable, source, target, start, duration, audio_track),
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             text=True, encoding='utf-8', errors='replace',
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    if process.returncode:
        raise RuntimeError('FFmpeg: не удалось прочитать аудиодорожку.\n' + process.stderr[-3000:])


def create_run_dir(root: Path, source: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r'[^\w .-]', '_', source.stem, flags=re.UNICODE).strip(' .')[:70] or 'audio'
    prefix = f'{stem}_{datetime.now():%Y%m%d_%H%M%S}_'
    return Path(tempfile.mkdtemp(prefix=prefix, dir=root))


def format_text(segments: list[dict], *, text_timestamps=True) -> str:
    from text_output import segment_text
    if not text_timestamps:
        from text_output import paragraph_text
        return paragraph_text(segments)
    lines = [f'[{timestamp(s["start"])} --> {timestamp(s["end"])}] {segment_text(s)}' for s in segments]
    return '\n'.join(lines) + '\n' if lines else 'Речь не обнаружена.\n'


def write_outputs(folder: Path, segments: list[dict], metadata: dict) -> None:
    from text_output import segment_text
    text = format_text(segments,text_timestamps=metadata.get('text_timestamps',True))
    subtitles = '\n\n'.join(
        f'{i}\n{timestamp(s["start"], srt=True)} --> {timestamp(s["end"], srt=True)}\n{segment_text(s)}'
        for i, s in enumerate(segments, 1))
    (folder / 'transcript.txt').write_text(text, encoding='utf-8-sig')
    (folder / 'transcript.srt').write_text(subtitles + ('\n' if subtitles else ''), encoding='utf-8-sig')
    (folder / 'transcript.json').write_text(
        json.dumps({**metadata, 'segments': segments}, ensure_ascii=False, indent=2), encoding='utf-8')


def configure_environment(root: Path) -> None:
    for directory in ['temp', 'cache', 'models', 'results']:
        (root / directory).mkdir(parents=True, exist_ok=True)
    for variable, relative in [('TEMP', 'temp'), ('TMP', 'temp'), ('HF_HOME', 'cache/huggingface'),
                               ('XDG_CACHE_HOME', 'cache'), ('UV_CACHE_DIR', 'cache/uv')]:
        os.environ[variable] = str(root / relative)
    tempfile.tempdir = str(root / 'temp')
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    os.environ['DO_NOT_TRACK'] = '1'


def choose_files() -> list[Path]:
    import tkinter as tk
    from tkinter import filedialog
    window = tk.Tk()
    window.withdraw()
    window.attributes('-topmost', True)
    try:
        paths = filedialog.askopenfilenames(
            title='Выберите видео или аудио для транскрипции',
            filetypes=MEDIA_FILE_TYPES)
        return [Path(path) for path in paths]
    finally:
        window.destroy()


def transcribe_file(source: Path, args, recognizer: Recognizer, *, select_recognizer=None) -> Path:
    import imageio_ffmpeg
    import numpy as np
    if not source.is_file():
        raise ValueError(f'Файл не найден: {source}')
    source = source.resolve()
    emit = getattr(args, 'emit', lambda **event: None)
    speaker_mode = bool(getattr(args, 'speakers', False))
    vad_enabled = bool(getattr(args, 'vad_enabled', False))
    timeline, vad_seconds, speech_intervals = None, 0.0, []
    language = args.language
    speaker_turns, diarization_seconds, word_count = [], 0.0, 0
    started = time.perf_counter()
    print(f'\nФайл: {source}\nИзвлекаю выбранную аудиодорожку...', flush=True)
    with tempfile.TemporaryDirectory(prefix='audio-', dir=args.home / 'temp') as scratch:
        wav_path = Path(scratch) / 'audio.wav'
        decode_audio(imageio_ffmpeg.get_ffmpeg_exe(), source, wav_path,
                     args.start, args.duration, args.audio_track)
        with wave.open(str(wav_path), 'rb') as wav:
            if wav.getsampwidth() != 2 or wav.getnchannels() != 1 or wav.getframerate() != SAMPLE_RATE:
                raise RuntimeError('Неверный формат декодированного аудио')
            audio = np.frombuffer(wav.readframes(wav.getnframes()), dtype='<i2').astype(np.float32)
        audio /= 32768.0
        if not len(audio):
            raise ValueError('Фрагмент пуст: начало находится за концом записи или аудиодорожка пуста.')
        duration = len(audio) / SAMPLE_RATE
        decode_seconds = time.perf_counter() - started
        emit(stage='decoded', audio_seconds=duration)
        recognition_audio = audio
        if vad_enabled:
            from speech_activity import detect_speech, compact_speech
            emit(stage='speech_filtering')
            vad_started = time.perf_counter()
            options = {'model_path':args.vad_model_path} if getattr(args,'vad_model_path',None) else {}
            speech_intervals = detect_speech(audio,sample_rate=SAMPLE_RATE,emit=emit,**options)
            recognition_audio, timeline = compact_speech(audio,speech_intervals,sample_rate=SAMPLE_RATE)
            vad_seconds = time.perf_counter()-vad_started
        recognition_duration = len(recognition_audio)/SAMPLE_RATE
        has_speech = bool(len(recognition_audio) and np.any(recognition_audio))
        if select_recognizer is not None:
            language, recognizer = select_recognizer(recognition_audio if has_speech else None)
        if speaker_mode and has_speech:
            from diarization import diarize, DEFAULT_HOME as DIARIZATION_HOME
            emit(stage='diarizing')
            diarization_started = time.perf_counter()
            speaker_turns = diarize(wav_path, home=getattr(args, 'diarization_home', DIARIZATION_HOME))
            diarization_seconds = time.perf_counter() - diarization_started
    print(f'Длина фрагмента: {duration:.2f} с. Язык: {language}.', flush=True)
    load_before = recognizer.load_seconds
    inference_start = time.perf_counter()
    if not has_speech:
        segments = []
        emit(stage='text_preview', text='', replace=True, anonymized=False)
        emit(stage='transcribing', progress=1.0, estimated=False)
    else:
        result = recognizer.generate(recognition_audio, language, emit=emit)
        if speaker_mode:
            from diarization import align_words
            # chunks are segment timings. Word timings live in result.words.
            words = normalize_words(result.words, offset=0 if timeline else args.start, duration=recognition_duration)
            reference_text = ''.join(''.join(result.texts).split())
            if ''.join(''.join(word['text'] for word in words).split()) != reference_text:
                raise RuntimeError('Не все слова получили временные метки. Повторите обработку без разделения спикеров.')
            word_count = len(words)
            if timeline:
                words = timeline.restore_chunks(words,offset=args.start)
            emit(stage='aligning')
            segments = align_words(words, speaker_turns, offset=args.start, duration=duration)
        else:
            chunks = [{'start': c.start_ts, 'end': c.end_ts, 'text': c.text} for c in result.chunks]
            segments = normalize_chunks(chunks, offset=0 if timeline else args.start, duration=recognition_duration)
            if timeline:
                segments = timeline.restore_chunks(segments,offset=args.start)
        if not segments and any(t.strip() for t in result.texts):
            raise RuntimeError('Модель вернула текст без временных меток; результат не сохранён как успешный.')
    # The token stream has no speaker IDs. Replace it with the actual ordered,
    # time-aligned draft before the privacy worker starts; it is still RAM-only.
    emit(stage='text_preview',text=format_text(segments,text_timestamps=getattr(args,'text_timestamps',True)),
         replace=True,anonymized=False,speakers_ready=speaker_mode)
    load_seconds = recognizer.load_seconds - load_before
    recognition_seconds = time.perf_counter() - inference_start - load_seconds
    metadata = {
        'status': 'complete', 'source': str(source), 'model': getattr(recognizer, 'model_id', MODEL_ID),
        'model_revision': getattr(recognizer, 'model_revision', MODEL_REVISION),
        'device': recognizer.device or 'none (digital silence)', 'language': language,
        'audio_track': args.audio_track, 'start_seconds': args.start, 'audio_seconds': duration,
        'timestamps_relative_to': 'original source', 'decode_seconds': round(decode_seconds, 3),
        'model_load_seconds': round(load_seconds, 3), 'recognition_seconds': round(recognition_seconds, 3),
        'total_seconds': round(time.perf_counter() - started, 3),
        'created_at': datetime.now().astimezone().isoformat(),
        'speakers': speaker_mode, 'diarization_seconds': round(diarization_seconds, 3),
        'vad_enabled': vad_enabled, 'vad_seconds': round(vad_seconds,3),
        'speech_audio_seconds': round(recognition_duration,3), 'speech_intervals':len(speech_intervals),
    }
    if speaker_mode:
        metadata.update(diarization_model='Nemotron-3-Diarization-q8_0', diarization_device='cpu',
                        diarization_preset='v3-offline', word_count=word_count,
                        speaker_count=len({s['speaker'] for s in segments if s['speaker'] is not None}),
                        unassigned_segments=sum(s['speaker'] is None for s in segments))
    folder = create_run_dir(args.output_dir or args.home / 'results', source)
    try:
        write_outputs(folder, segments, metadata)
    except OSError:
        print(f'Не удалось полностью сохранить результат. Проверьте папку: {folder}', file=sys.stderr)
        raise
    print(f'Готово: {len(segments)} сегментов; распознавание {recognition_seconds:.1f} с, '
          f'всего {metadata["total_seconds"]:.1f} с.\nTXT: {folder / "transcript.txt"}', flush=True)
    return folder


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='Локальная бесплатная расшифровка видео и аудио в TXT/SRT.')
    parser.add_argument('files', nargs='*', type=Path, help='Файлы; без аргументов открывается выбор файлов')
    parser.add_argument('--start', type=parse_time, default=0.0, help='Начало: секунды или ЧЧ:ММ:СС')
    parser.add_argument('--duration', type=parse_time, help='Длительность; без параметра — до конца записи')
    parser.add_argument('--language', default='ru', choices=['ru','auto'], help='Русская речь')
    parser.add_argument('--device', choices=['auto', 'CPU'], default='auto')
    parser.add_argument('--audio-track', type=int, default=0, help='Номер аудиодорожки начиная с 0')
    parser.add_argument('--home', type=Path, default=Path(os.environ.get('TRANSCRIBE_HOME', DEFAULT_HOME)))
    parser.add_argument('--output-dir', type=Path, help='Папка результатов, по умолчанию на D:')
    parser.add_argument('--diagnose', action='store_true', help='Проверить окружение и доступные устройства')
    return parser


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    parser = make_parser()
    args = parser.parse_args()
    if args.duration is not None and args.duration <= 0:
        parser.error('--duration должен быть больше нуля')
    if args.audio_track < 0:
        parser.error('--audio-track должен быть неотрицательным')
    if args.language != 'auto' and not re.fullmatch(r'[a-z]{2,3}', args.language):
        parser.error('--language: используйте ru, en, auto или другой код языка')
    try:
        configure_environment(args.home)
        prepare_runtime(args.home)
        if args.diagnose:
            import imageio_ffmpeg
            print(json.dumps({
                'python': sys.version, 'home': str(args.home),
                'model': MODEL_ID, 'device': 'CPU',
                'ffmpeg': imageio_ffmpeg.get_ffmpeg_exe(),
                'model_installed': model_files_present(args.home/'models/gigaam'),
            }, ensure_ascii=False, indent=2))
            return 0
        files = args.files or choose_files()
        if not files:
            print('Файлы не выбраны.')
            return 0
        recognizer = Recognizer(args.home / 'models' / 'gigaam',
                                args.device, args.home / 'temp' / 'recognizer')
        failed = False
        for source in files:
            try:
                transcribe_file(source, args, recognizer)
            except (OSError, ValueError, RuntimeError, wave.Error) as error:
                print(f'ОШИБКА: {error}', file=sys.stderr, flush=True)
                failed = True
        return 1 if failed else 0
    except ImportError as error:
        print(f'Окружение не готово: {error}. Запустите Setup.cmd.', file=sys.stderr)
        return 1
    except (OSError, RuntimeError) as error:
        print(f'ОШИБКА: {error}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('\nОстановлено пользователем. Незавершённая расшифровка не сохранена.', file=sys.stderr)
        return 130


if __name__ == '__main__':
    raise SystemExit(main())
