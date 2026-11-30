"""Local Nemotron voice turns and conservative alignment to ASR word timings."""
from bisect import bisect_left, bisect_right
import json
import math
import os
from pathlib import Path
import subprocess

from runtime_paths import DIARIZATION_HOME as DEFAULT_HOME

RUNTIME = 'runtime/nemo-speech-0.3.0-windows-x86_64-vulkan/bin/nemo-speech.exe'
CPU_RUNTIME = 'runtime/nemo-speech-0.3.0-windows-x86_64-cpu/bin/nemo-speech.exe'
UTF8_EXECUTABLE = 'nemo-speech-utf8.exe'
MODEL = 'downloads/Nemotron-3-Diarization.q8_0.gguf'
MODEL_BYTES = 107012128


def safe_speaker(value):
    """Only anonymous bounded integer IDs may enter a public transcript."""
    return value if type(value) is int and 1 <= value <= 8 else None


def runtime_executable(home):
    for relative in (CPU_RUNTIME, RUNTIME):
        original = home / relative
        utf8 = original.with_name(UTF8_EXECUTABLE)
        if utf8.is_file():
            return utf8
        if original.is_file():
            return original
    return home / CPU_RUNTIME


def check_installation(home=DEFAULT_HOME):
    home = Path(home)
    model = home / MODEL
    if not runtime_executable(home).is_file() or not model.is_file() or model.stat().st_size != MODEL_BYTES:
        raise RuntimeError('Не установлена модель разделения голосов. Выключите спикеров в настройках или восстановите Nemotron.')


def diarize(wav_path, *, home=DEFAULT_HOME):
    """The WAV and native JSON stay beside each other in the owned job temp."""
    home, wav_path = Path(home).resolve(), Path(wav_path).resolve()
    check_installation(home)
    output = wav_path.with_name('speaker-turns.json')
    # v3-offline chunks long recordings; the short-only preset must not be used.
    # NeMo's narrow Windows arguments cannot represent every profile name. The
    # worker's generated filenames and model path relative to its job are ASCII.
    model = home / MODEL
    try:
        model_argument = os.path.relpath(model, wav_path.parent)
    except ValueError:  # Custom callers may keep models on a different drive.
        model_argument = str(model)
    command = [str(runtime_executable(home)), 'diarize', wav_path.name, '--model', model_argument,
               '--device', 'cpu', '--preset', 'v3-offline', '--format', 'json', '--output', output.name]
    process = subprocess.run(command, cwd=wav_path.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.PIPE,
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    if process.returncode or not output.is_file():
        # Native diagnostics can contain the private media path; keep them out of UI/logs.
        raise RuntimeError('Не удалось разделить голоса. Повторите обработку или выключите спикеров в настройках.')
    payload = json.loads(output.read_text(encoding='utf-8'))
    if not isinstance(payload, dict) or not isinstance(payload.get('segments'), list):
        raise ValueError('Модель голосов вернула некорректный результат.')
    return payload['segments']


def _voice_index(turns, offset, duration):
    grouped = {}
    for turn in turns:
        start, end = float(turn['start']), float(turn['end'])
        if not math.isfinite(start) or not math.isfinite(end):
            raise ValueError('Модель голосов вернула некорректную временную метку.')
        start, end = max(0, min(duration, start)), max(0, min(duration, end))
        if end > start:
            grouped.setdefault(safe_speaker(turn.get('speaker')), []).append((offset + start, offset + end))
    index = {}
    for speaker, intervals in grouped.items():
        merged = []
        for start, end in sorted(intervals):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        index[speaker] = ([a for a, _ in merged], [b for _, b in merged])
    return index


def _word_speaker(start, end, voices):
    midpoint = (start + end) / 2
    active, scores, distances = [], {}, {}
    for speaker, (starts, ends) in voices.items():
        at = bisect_right(starts, midpoint) - 1
        if at >= 0 and midpoint < ends[at]:
            active.append(speaker)
        first, last = bisect_right(ends, start), bisect_left(starts, end)
        scores[speaker] = sum(max(0.0, min(end, ends[i]) - max(start, starts[i]))
                              for i in range(first, last))
        next_at = bisect_left(starts, midpoint)
        near = []
        if next_at < len(starts):
            near.append(max(0, starts[next_at] - midpoint))
        if next_at:
            near.append(max(0, midpoint - ends[next_at - 1]))
        distances[speaker] = min(near)
    # Overlapping voices cannot be attributed reliably from a single ASR stream.
    if active:
        return active[0] if len(active) == 1 else None
    if scores and max(scores.values()) > 0:
        best = max(scores.values())
        winners = [speaker for speaker, score in scores.items() if abs(score - best) < 1e-6]
        return winners[0] if len(winners) == 1 else None
    if distances and min(distances.values()) <= .6:
        best = min(distances.values())
        winners = [speaker for speaker, distance in distances.items() if abs(distance - best) < 1e-6]
        return winners[0] if len(winners) == 1 else None
    return None


def align_words(words, turns, offset, duration):
    """Retain every nonblank word, including zero-length timestamps, in original order."""
    if not math.isfinite(offset) or offset < 0 or not math.isfinite(duration) or duration <= 0:
        raise ValueError('Некорректные границы аудио.')
    voices = _voice_index(turns, offset, duration)
    result = []
    for word in words:
        text = ' '.join(word['text'].split())
        if not text:
            continue
        start, end = float(word['start']), float(word['end'])
        if not math.isfinite(start) or not math.isfinite(end):
            raise ValueError('Некорректная временная метка слова.')
        start = max(offset, min(offset + duration, start))
        end = max(start, min(offset + duration, end))
        speaker = _word_speaker(start, end, voices)
        if (result and result[-1]['speaker'] == speaker and start - result[-1]['end'] <= 1.6
                and end - result[-1]['start'] <= 15 and len(result[-1]['text']) + len(text) < 220):
            result[-1]['text'] += ' ' + text
            result[-1]['end'] = max(result[-1]['end'], end)
        else:
            result.append({'start': start, 'end': end, 'text': text, 'speaker': speaker})
    for segment in result:
        # A point word at a turn boundary still needs a visible subtitle interval.
        if segment['end'] <= segment['start']:
            segment['start'] = max(offset, min(segment['start'], offset + duration - .001))
            segment['end'] = min(offset + duration, segment['start'] + .001)
        segment['start'], segment['end'] = round(segment['start'], 3), round(segment['end'], 3)
    return result
