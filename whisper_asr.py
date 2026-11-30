"""Offline Whisper language detection and English speech recognition."""
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

from gigaam_asr import SAMPLE_RATE


MODEL_ID = 'Systran/faster-whisper-large-v3'
MODEL_REVISION = 'edaa852ec7e145841d8ffdb056a99866b5f0a478'
DETECTOR_ID = 'Systran/faster-whisper-base'
DETECTOR_REVISION = 'ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66'
PRIVACY_ID = 'fastino/gliner2-privacy-filter-PII-multi'
PRIVACY_REVISION = '1cb4166094dc58fa8d836429f060d6c95f62b495'

MODEL_FILES = {
    'whisper-large-v3': {'config.json':2394, 'preprocessor_config.json':340,
                         'tokenizer.json':2480617, 'vocabulary.json':1068114, 'model.bin':3087284237},
    'whisper-base': {'config.json':2309, 'tokenizer.json':2203239, 'vocabulary.txt':459861,
                     'model.bin':145217532},
    'pii': {'config.json':252, 'encoder_config/config.json':895, 'model.safetensors':1228421964,
            'tokenizer.json':16020604, 'tokenizer_config.json':711},
}
PACKAGES = {'faster-whisper':'1.2.1', 'ctranslate2':'4.6.3', 'av':'16.1.0'}


def check_installation(home, *, detect=True, fast=False):
    from importlib.metadata import distributions
    installed = {d.metadata['Name'].lower().replace('_', '-'):d.version
                 for d in distributions(path=[str(home/'deps')])}
    models = ('whisper-large-v3', 'whisper-base', 'pii') if detect else ('whisper-large-v3', 'pii')
    if fast:
        models = ('whisper-base', 'pii')
    for name in models:
        for filename, size in MODEL_FILES[name].items():
            path = home/'models'/name/filename
            if not path.is_file() or path.stat().st_size != size:
                raise RuntimeError('Не найдены модели английского режима. Запустите Setup.cmd.')
    if any(installed.get(name) != version for name, version in PACKAGES.items()):
        raise RuntimeError('Не установлено окружение Whisper. Запустите Setup.cmd.')


def load_model(home, name):
    deps = str(home/'deps')
    if deps not in sys.path:
        sys.path.insert(0, deps)
    from faster_whisper import WhisperModel
    return WhisperModel(str(home/'models'/name), device='cpu', compute_type='int8',
                        cpu_threads=min(8, os.cpu_count() or 1), local_files_only=True)


def detect_language(audio, home, english):
    # The first 90 seconds of detected speech provide up to three language samples.
    options = {'audio':audio, 'language_detection_segments':3, 'language_detection_threshold':0.85}
    if english.fast:
        english.load()
        language, _, _ = english.model.detect_language(**options)
        if language in ('en', 'ru'):
            return language
        raise RuntimeError('Поддерживаются русский и английский языки.')
    detector = load_model(home, 'whisper-base')
    language, confidence, _ = detector.detect_language(**options)
    del detector
    if language in ('en', 'ru') and confidence >= 0.85:
        return language
    # Use the stronger encoder for short or ambiguous samples and reuse it for ASR.
    english.load()
    language, _, _ = english.model.detect_language(**options)
    if language in ('en', 'ru'):
        return language
    raise RuntimeError('Поддерживаются русский и английский языки. Запись с речью на одном из них не распознана.')


class Recognizer:
    model_id = MODEL_ID
    model_revision = MODEL_REVISION

    def __init__(self, home: Path, *, word_timestamps=False, fast=False):
        self.home = home
        self.fast = fast
        if fast:
            self.model_id, self.model_revision = DETECTOR_ID, DETECTOR_REVISION
        self.word_timestamps = word_timestamps
        self.model = None
        self.device = None
        self.load_seconds = 0.0

    def load(self):
        if self.model is None:
            started = time.perf_counter()
            self.model = load_model(self.home, 'whisper-base' if self.fast else 'whisper-large-v3')
            self.device = 'CPU'
            self.load_seconds = time.perf_counter() - started

    def generate(self, audio, language, *, emit):
        if self.model is None:
            emit(stage='asr_loading')
            self.load()
        emit(stage='text_preview', text='', replace=True, anonymized=False)
        emit(stage='transcribing', progress=0.0, estimated=False)
        duration = len(audio) / SAMPLE_RATE
        segments, _ = self.model.transcribe(audio, language=language, task='transcribe', beam_size=1 if self.fast else 5,
                                            vad_filter=False, word_timestamps=self.word_timestamps)
        chunks, words = [], []
        processed = 0.0
        for segment in segments:
            text = segment.text.strip()
            if not text:
                continue
            chunks.append(SimpleNamespace(text=text, start_ts=segment.start, end_ts=segment.end))
            for word in segment.words or ():
                words.append(SimpleNamespace(word=word.word, start_ts=word.start, end_ts=word.end))
            emit(stage='text_preview', text=text+'\n\n', replace=False, anonymized=False)
            processed = max(processed, min(segment.end, duration))
            emit(stage='transcribing', progress=processed/duration, estimated=False)
        emit(stage='transcribing', progress=1.0, estimated=False)
        return SimpleNamespace(texts=[chunk.text for chunk in chunks], chunks=chunks, words=words)
