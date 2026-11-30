"""Conservative offline speech selection and lossless source-time bookkeeping.

Silero VAD runs on one CPU thread using the existing ONNX Runtime installation.
Intervals always use samples in the input clip, with an exclusive end. The
recognizer and its text are untouched; only confidently long non-speech gaps
are removed before recognition. This module never downloads files at runtime.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from functools import cached_property
import hashlib
import math
from pathlib import Path

import numpy as np


SAMPLE_RATE = 16000
FRAME_SAMPLES = 512
DEFAULT_VAD_MODEL = Path(
    r'D:\DrawingAI_runs\gigaam-2026-11-02\models\silero-vad\silero_vad_openvino_16k.onnx')
VAD_REVISION = '066409f3d9db45a30d21dfcbf9147826ffdd7052'
VAD_MODEL_SHA256 = '7776b81ad1b0350c15d7f1555943b9232eb53e9ca5d989c6d0cea9ebc8664d87'


def _mono_float32(audio):
    data = np.asarray(audio, dtype=np.float32)
    if data.ndim != 1:
        raise ValueError('VAD expects mono audio as a one-dimensional array')
    if not np.isfinite(data).all():
        raise ValueError('VAD audio contains non-finite samples')
    return data


def speech_intervals_from_probabilities(probabilities, audio_samples: int,
                                        sample_rate: int = SAMPLE_RATE) -> list[dict]:
    """Turn 32 ms frame probabilities into padded, ordered sample intervals.

    A 0.45 onset threshold and 0.30 continuation threshold retain soft speech.
    Keep replies of at least 96 ms, wait for 0.5 s of non-speech before ending,
    then pad each side by 0.4 s and merge remaining gaps no longer than 0.5 s.
    No amplitude gate is applied to the recording.
    """
    if sample_rate != SAMPLE_RATE:
        raise ValueError('Silero VAD requires 16000 Hz audio')
    if not isinstance(audio_samples, (int, np.integer)) or audio_samples < 0:
        raise ValueError('Audio sample count must be a non-negative integer')
    probabilities = list(probabilities)
    if len(probabilities) != (audio_samples + FRAME_SAMPLES - 1) // FRAME_SAMPLES:
        raise ValueError('VAD probability count does not match the audio length')
    if any(not math.isfinite(float(p)) or not 0 <= float(p) <= 1 for p in probabilities):
        raise ValueError('VAD returned an invalid speech probability')

    speech_start = None
    silence_start = None
    last_speech_end = 0
    minimum_speech = 1536  # Three complete 32 ms frames, preserving short replies.
    minimum_silence = 8000
    padding = 6400
    maximum_gap = 8000
    raw_intervals = []
    for index, probability in enumerate(probabilities):
        frame_start = index * FRAME_SAMPLES
        frame_end = min(frame_start + FRAME_SAMPLES, audio_samples)
        if speech_start is None:
            if probability >= 0.45:
                speech_start = frame_start
                last_speech_end = frame_end
            continue
        if probability >= 0.30:
            silence_start = None
            last_speech_end = frame_end
        else:
            if silence_start is None:
                silence_start = frame_start
            if frame_end - silence_start >= minimum_silence:
                if last_speech_end - speech_start >= minimum_speech:
                    raw_intervals.append((speech_start, last_speech_end))
                speech_start = None
                silence_start = None
    if speech_start is not None and last_speech_end - speech_start >= minimum_speech:
        raw_intervals.append((speech_start, last_speech_end))

    intervals = []
    for start, end in raw_intervals:
        start, end = max(0, start - padding), min(audio_samples, end + padding)
        if intervals and start - intervals[-1]['end'] <= maximum_gap:
            intervals[-1]['end'] = max(intervals[-1]['end'], end)
        else:
            intervals.append({'start': start, 'end': end})
    return intervals


def _create_infer_request(model_path):
    """Validate the pinned artifact before compiling the CPU-only model."""
    model_path = Path(model_path)
    guidance = ('Установите проверенную модель командой: '
                f'python -B tools/setup_vad.py "{model_path.parent.parent.parent}"')
    try:
        if not model_path.is_file():
            raise FileNotFoundError(model_path)
        digest = hashlib.sha256(model_path.read_bytes()).hexdigest()
        if digest != VAD_MODEL_SHA256:
            raise ValueError('SHA-256 mismatch')
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        session = ort.InferenceSession(str(model_path), sess_options=options,
                                       providers=['CPUExecutionProvider'])
        class Request:
            def infer(self, inputs):
                values = session.run(['output', 'stateN'], inputs)
                return dict(zip(('output', 'stateN'), values))
        return Request()
    except Exception as error:
        raise RuntimeError(f'Модель определения речи отсутствует или повреждена: '
                           f'{model_path}. {guidance}') from error


def _infer_probabilities(audio, request):
    """Apply the upstream 64-context/512-new-samples recurrent I/O protocol."""
    state = np.zeros((2, 1, 128), dtype=np.float32)
    context = np.zeros((1, 64), dtype=np.float32)
    for start in range(0, len(audio), FRAME_SAMPLES):
        frame = audio[start:start + FRAME_SAMPLES]
        if len(frame) < FRAME_SAMPLES:
            frame = np.pad(frame, (0, FRAME_SAMPLES - len(frame)))
        inputs = np.concatenate((context, frame[np.newaxis, :]), axis=1)
        result = request.infer({'input': inputs, 'state': state})
        probability = float(result['output'][0, 0])
        # InferRequest owns output buffers: copy recurrent state before next inference.
        state = np.array(result['stateN'], dtype=np.float32, copy=True)
        context = inputs[:, -64:].copy()
        yield probability


def detect_speech(audio, sample_rate: int = SAMPLE_RATE,
                  model_path=DEFAULT_VAD_MODEL, emit=None) -> list[dict]:
    """Return padded speech intervals in clip samples; raise if VAD is unavailable.

    ``emit(**event)`` receives numeric progress counters only (no audio or text).
    The state and context are fresh for every input clip, including consecutive
    jobs in the same worker process.
    """
    if sample_rate != SAMPLE_RATE:
        raise ValueError('Silero VAD requires 16000 Hz audio')
    audio = _mono_float32(audio)
    total_samples = len(audio)

    def report(state, processed_samples, **extra):
        if emit is not None:
            emit(stage='speech_filtering', state=state, processed_samples=processed_samples,
                 total_samples=total_samples,
                 processed_seconds=processed_samples / sample_rate,
                 total_seconds=total_samples / sample_rate, **extra)

    report('running', 0)
    request = _create_infer_request(model_path)
    probabilities = []
    for index, probability in enumerate(_infer_probabilities(audio, request), start=1):
        probabilities.append(probability)
        if index % 250 == 0:
            report('running', min(index * FRAME_SAMPLES, total_samples))
    intervals = speech_intervals_from_probabilities(probabilities, total_samples, sample_rate)
    speech_samples = sum(interval['end'] - interval['start'] for interval in intervals)
    report('complete', total_samples, speech_intervals=len(intervals),
           speech_samples=speech_samples, removed_samples=total_samples - speech_samples)
    return intervals


@dataclass(frozen=True)
class SpeechSpan:
    compact_start: int
    compact_end: int
    source_start: int
    source_end: int


@dataclass(frozen=True)
class SpeechTimeline:
    """Map compact audio seconds back to the original input clip's timeline."""
    spans: tuple[SpeechSpan, ...]
    sample_rate: int
    original_samples: int

    @property
    def compact_duration(self) -> float:
        return self.spans[-1].compact_end / self.sample_rate if self.spans else 0.0

    @property
    def original_duration(self) -> float:
        return self.original_samples / self.sample_rate

    @cached_property
    def _compact_ends(self) -> tuple[int, ...]:
        return tuple(span.compact_end for span in self.spans)

    def restore_timestamp(self, seconds: float, *, end: bool = False,
                          offset: float = 0.0) -> float:
        """At a join, a start selects the next span and an end the previous span."""
        seconds, offset = float(seconds), float(offset)
        if not math.isfinite(seconds) or not math.isfinite(offset) or offset < 0:
            raise ValueError('Timestamps and crop offset must be finite; offset must be non-negative')
        if not self.spans:
            raise ValueError('Cannot restore timestamps for an empty speech timeline')
        position = min(max(seconds * self.sample_rate, 0.0), self.spans[-1].compact_end)
        # Floating multiplication can place an exact join one ULP on the wrong
        # side, shifting a word across seconds of removed silence.
        nearest_sample = round(position)
        if math.isclose(position, nearest_sample, rel_tol=0.0, abs_tol=1e-6):
            position = nearest_sample
        index = (bisect_left if end else bisect_right)(self._compact_ends, position)
        span = self.spans[min(index, len(self.spans) - 1)]
        restored = span.source_start + position - span.compact_start
        return offset + restored / self.sample_rate

    def restore_chunks(self, chunks: list[dict], offset: float = 0.0) -> list[dict]:
        """Restore normalized chunk or word dictionaries without altering text.

        Start/end are compact-audio seconds, as returned by normalize_chunks or
        normalize_words with offset zero. Non-timing fields remain unchanged.
        A chunk spanning a removed gap keeps bounds around its original speech;
        word-level input provides correspondingly precise word-level bounds.
        """
        result = []
        for chunk in chunks:
            start = self.restore_timestamp(chunk['start'], offset=offset)
            end = self.restore_timestamp(chunk['end'], end=True, offset=offset)
            result.append({**chunk, 'start': round(start, 3), 'end': round(max(start, end), 3)})
        return result


def compact_speech(audio, intervals: list[dict], sample_rate: int = SAMPLE_RATE):
    """Concatenate selected samples and return ``(audio_float32, timeline)``.

    Intervals must already be ordered, disjoint and bounded to the clip.
    Refuse invalid intervals rather than silently rearranging spoken content.
    """
    audio = _mono_float32(audio)
    if not isinstance(sample_rate, (int, np.integer)) or sample_rate <= 0:
        raise ValueError('Sample rate must be a positive integer')
    spans = []
    parts = []
    compact_position = 0
    previous_end = 0
    for interval in intervals:
        start, end = interval['start'], interval['end']
        if (not isinstance(start, (int, np.integer)) or
                not isinstance(end, (int, np.integer)) or
                start < previous_end or not 0 <= start < end <= len(audio)):
            raise ValueError('Speech intervals must be ordered, disjoint integer sample ranges')
        count = int(end - start)
        spans.append(SpeechSpan(compact_position, compact_position + count, int(start), int(end)))
        parts.append(audio[start:end])
        compact_position += count
        previous_end = end
    compact = np.concatenate(parts) if parts else np.empty(0, dtype=np.float32)
    return compact, SpeechTimeline(tuple(spans), int(sample_rate), len(audio))
