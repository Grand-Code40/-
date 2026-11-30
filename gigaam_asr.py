"""Pinned offline GigaAM v3 adapter with bounded audio and native word timing."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import time
from types import MethodType, SimpleNamespace
import wave


DEFAULT_HOME = Path(r'D:\DrawingAI_runs\gigaam-2026-11-02')
MODEL_ID = 'GigaAM-v3-e2e-rnnt'
MODEL_REVISION = '7447938d791c4f3e643386ee22c33777004293a5'
MODEL_MD5 = '2730de7545ac43ad256485a462b0a27a'
SAMPLE_RATE = 16000


def prepare_runtime(home=DEFAULT_HOME):
    home = Path(home)
    for directory in reversed([home/'runtime/GigaAM', home/'deps', home/'audio_deps']):
        if str(directory) not in sys.path:
            sys.path.insert(0, str(directory))
    executable = home/'bin/ffmpeg.exe'
    if executable.is_file():
        os.environ['PATH'] = str(executable.parent) + os.pathsep + os.environ.get('PATH', '')
        os.environ['IMAGEIO_FFMPEG_EXE'] = str(executable)


def model_files_present(model: Path) -> bool:
    return all((Path(model)/name).is_file() and (Path(model)/name).stat().st_size > 0
               for name in ('v3_e2e_rnnt.ckpt', 'v3_e2e_rnnt_tokenizer.model'))


def prepare_pcm_wave(model, wav_file):
    """Use our PCM directly; upstream FFmpeg would flash a console per chunk."""
    import numpy as np
    import torch
    with wave.open(str(wav_file), 'rb') as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1,2,SAMPLE_RATE):
            raise ValueError('GigaAM ожидает WAV PCM16, моно, 16000 Гц.')
        audio = np.frombuffer(source.readframes(source.getnframes()),dtype='<i2').astype(np.float32)
    audio /= 32768.
    wav = torch.from_numpy(audio).to(device=model._device,dtype=model._dtype).unsqueeze(0)
    return wav, torch.full([1],wav.shape[-1],device=model._device)


def chunk_ranges(audio):
    """Partition every input sample exactly once, favoring pauses at 12–22 s."""
    import numpy as np
    audio = np.asarray(audio)
    if audio.ndim != 1 or not np.isfinite(audio).all():
        raise ValueError('GigaAM ожидает конечный монофонический сигнал.')
    start, limit = 0, 24 * SAMPLE_RATE
    while len(audio) - start > limit:
        first, last = start + 12*SAMPLE_RATE, start + 22*SAMPLE_RATE
        width = 1280
        candidates = range(first, last-width, 320)
        end = min(candidates, key=lambda p: float(np.mean(audio[p:p+width] ** 2))) + width//2
        yield start, end
        start = end
    if start < len(audio):
        yield start, len(audio)


class Recognizer:
    def __init__(self, model: Path, requested_device: str, cache: Path, *, word_timestamps=False):
        self.model, self.cache = Path(model), Path(cache)
        self.requested_device = requested_device
        self.word_timestamps = bool(word_timestamps)
        self.pipeline = None
        self.device = None
        self.load_seconds = 0.0

    def load(self, force_cpu=False):
        if not model_files_present(self.model):
            raise RuntimeError('Не найдена модель GigaAM v3. Запустите Setup.cmd для восстановления.')
        if self.requested_device not in ('CPU', 'auto'):
            raise ValueError('Эта установка GigaAM работает на CPU.')
        prepare_runtime(self.model.parent.parent)
        started = time.perf_counter()
        import torch
        import gigaam
        torch.set_num_threads(min(8, os.cpu_count() or 1))
        # This process owns its thread policy; repeated loads may already have set it.
        try:
            torch.set_num_interop_threads(1)
        except RuntimeError:
            pass
        self.pipeline = gigaam.load_model('v3_e2e_rnnt', device='cpu', fp16_encoder=False,
                                         download_root=str(self.model))
        # Adapt this instance only. The pinned native transcribe/decode and native
        # word timestamps stay unchanged; every input here is our own PCM WAV.
        self.pipeline.prepare_wav = MethodType(prepare_pcm_wave, self.pipeline)
        self.device = 'CPU'
        self.load_seconds += time.perf_counter() - started

    def generate(self, audio, language: str, *, emit=lambda **event: None):
        import numpy as np
        if language not in ('ru', 'auto'):
            raise ValueError('GigaAM v3 в этой программе предназначена для русской речи.')
        audio = np.asarray(audio, dtype=np.float32)
        ranges = list(chunk_ranges(audio))
        emit(stage='text_preview', text='', replace=True, anonymized=False)
        emit(stage='transcribing', progress=0.0, estimated=False)
        if not ranges:
            emit(stage='transcribing', progress=1.0, estimated=False)
            return SimpleNamespace(texts=[], chunks=[], words=[])
        if self.pipeline is None:
            self.load()
        self.cache.mkdir(parents=True, exist_ok=True)
        texts, chunks, words = [], [], []
        with tempfile.TemporaryDirectory(prefix='giga-', dir=self.cache) as scratch:
            path = Path(scratch)/'part.wav'
            for start, end in ranges:
                # Input is decoded PCM16; round restores the exact original samples.
                pcm = np.rint(np.clip(audio[start:end], -1, 32767/32768)*32768).astype('<i2')
                with wave.open(str(path), 'wb') as output:
                    output.setparams((1, 2, SAMPLE_RATE, 0, 'NONE', 'not compressed'))
                    output.writeframes(pcm.tobytes())
                result = self.pipeline.transcribe(str(path), word_timestamps=True)
                text = result.text.strip()
                offset, duration = start/SAMPLE_RATE, (end-start)/SAMPLE_RATE
                native_words = result.words or []
                if ''.join(text.split()) != ''.join(''.join(w.text for w in native_words).split()):
                    raise RuntimeError('GigaAM вернула неполные временные метки слов. Результат не сохранён.')
                for word in native_words:
                    a = max(0., min(duration, float(word.start)))
                    b = max(a, min(duration, float(word.end)))
                    words.append(SimpleNamespace(word=word.text, start_ts=offset+a, end_ts=offset+b))
                if text:
                    texts.append(text)
                    chunks.append(SimpleNamespace(text=text, start_ts=offset, end_ts=end/SAMPLE_RATE))
                    emit(stage='text_preview', text=text+'\n\n', replace=False, anonymized=False)
                emit(stage='transcribing', progress=end/len(audio), estimated=False,
                     processed_seconds=end/SAMPLE_RATE, total_seconds=len(audio)/SAMPLE_RATE)
        return SimpleNamespace(texts=texts, chunks=chunks, words=words)
