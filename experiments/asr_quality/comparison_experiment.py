"""Small, reproducible listening comparison; no automatic quality ranking."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import wave

ROOT = Path(r'D:\DrawingAI_runs\asr-model-comparison-2026-11-02')
BASE = Path(r'D:\DrawingAI_runs\asr-quality-2026-11-02')
APP = Path(__file__).resolve().parents[2]
GIGA_REV = '7447938d791c4f3e643386ee22c33777004293a5'
IDS = ['openstt_phone_781621074a18', 'openstt_phone_3d2769fe4ea7', 'openstt_youtube_5119b3806848']
TITLES = ['Разговор о знакомстве', 'Разговор о размерах', '«До ста лет»']


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def prepare():
    inputs = ROOT / 'inputs'
    inputs.mkdir(exist_ok=True)
    video_audio = ROOT / 'media/meeting-05m00-06m00.wav'
    meeting_audio = inputs / 'meeting.wav'
    shutil.copyfile(video_audio, meeting_audio)
    samples = [dict(id='meeting', title='Видео: 05:00–06:00', duration_seconds=60,
                    local_audio_path=str(meeting_audio), reference='', has_reference=False,
                    media='media/meeting-05m00-06m00.mp4', kind='video',
                    source_description='Разговор с ИИ Евангелистом.mp4 · 05:00–06:00',
                    sha256=hashlib.sha256(meeting_audio.read_bytes()).hexdigest())]
    old = json.loads((BASE / 'comparison/recognition.json').read_text(encoding='utf-8'))
    oldmap = {r['id']: r for r in old['samples']}
    for sid, title in zip(IDS, TITLES):
        row = oldmap[sid]
        dest = inputs / (sid + '.wav')
        shutil.copyfile(row['local_audio_path'], dest)
        samples.append({k: v for k, v in row.items() if k in (
            'id', 'reference', 'duration_seconds', 'source_url', 'reference_url', 'license', 'sha256')})
        samples[-1].update(title=title, has_reference=True, local_audio_path=str(dest),
                           media=f'inputs/{sid}.wav', kind='audio', source_description='OpenSTT · ручной эталон')
    save(ROOT / 'manifest.json', {'complete': True, 'samples': samples,
                                'purpose': 'Listening comparison, not a representative benchmark'})
    fonts = ROOT / 'fonts'
    fonts.mkdir(exist_ok=True)
    for name in ['IBMPlexSans-Regular.ttf', 'IBMPlexSans-SemiBold.ttf', 'LICENSE.txt']:
        shutil.copyfile(Path(r'D:\DrawingAI_runs\transcriber-app-2026-11-01\app\assets\fonts') / name, fonts / name)
    # GigaAM's official short-file interface accepts at most 25 seconds.
    # Retain every sample, cutting near low energy between 12 and 22 seconds.
    import numpy as np
    with wave.open(str(meeting_audio), 'rb') as source:
        params = source.getparams()
        pcm = source.readframes(source.getnframes())
    audio = np.frombuffer(pcm, dtype='<i2').astype(np.float32)
    boundaries = [0]
    sr = params.framerate
    while len(audio) - boundaries[-1] > 24 * sr:
        a, b = boundaries[-1] + 12 * sr, boundaries[-1] + 22 * sr
        frame = 1280  # 80 ms: favor pauses, not individual waveform zero crossings.
        candidates = range(a, b - frame, 320)
        cut = min(candidates, key=lambda p: float(np.mean(audio[p:p + frame] ** 2))) + frame // 2
        boundaries.append(cut)
    boundaries.append(len(audio))
    chunks = []
    for i, (a, b) in enumerate(zip(boundaries, boundaries[1:])):
        target = ROOT / f'temp/meeting-part-{i}.wav'
        with wave.open(str(target), 'wb') as out:
            out.setparams(params)
            out.writeframes(pcm[a * 2:b * 2])
        chunks.append({'path': str(target), 'start': a / sr, 'end': b / sr})
    save(ROOT / 'giga_chunks.json', chunks)
    print('Prepared 1 video and 3 public audio samples', flush=True)


def selected_samples(options):
    samples = json.loads(options.manifest.read_text(encoding='utf-8'))['samples']
    if options.ids:
        samples = [row for row in samples if row['id'] in options.ids]
        if {row['id'] for row in samples} != set(options.ids):
            raise ValueError('Requested sample missing from manifest')
    for row in samples:
        if hashlib.sha256(Path(row['local_audio_path']).read_bytes()).hexdigest() != row['sha256']:
            raise ValueError(f'Input hash mismatch: {row["id"]}')
    options.output.mkdir(parents=True, exist_ok=True)
    return samples


def giga(options):
    samples = selected_samples(options)
    sys.path[:0] = [str(ROOT / f'runtime/GigaAM-api-{GIGA_REV}'), str(ROOT / 'giga_deps'), str(ROOT / 'giga_audio_deps')]
    import torch
    import gigaam
    torch.set_num_threads(8)
    torch.set_num_interop_threads(1)
    start = time.perf_counter()
    model = gigaam.load_model('v3_e2e_rnnt', device='cpu', fp16_encoder=False,
                              download_root=str(ROOT / 'models/gigaam'))
    report = {'model': 'GigaAM v3 E2E RNNT', 'source_revision': GIGA_REV, 'device': 'CPU',
              'load_seconds': time.perf_counter() - start, 'samples': [], 'complete': False,
              'note': 'Official implementation; full audio retained; video split at low-energy pauses into <=24s chunks.'}
    for row in samples:
        chunks = row.get('giga_chunks')
        if not chunks:
            chunks = json.loads((ROOT / 'giga_chunks.json').read_text()) if row['id'] == 'meeting' else [
                {'path': row['local_audio_path'], 'start': 0, 'end': row['duration_seconds']}]
        started = time.perf_counter()
        segments = []
        for chunk in chunks:
            result = model.transcribe(chunk['path'])
            text = result.text if hasattr(result, 'text') else str(result)
            segments.append({'start': chunk['start'], 'end': chunk['end'], 'text': text.strip()})
        report['samples'].append({'id': row['id'], 'text': ' '.join(s['text'] for s in segments),
                                  'segments': segments, 'seconds': time.perf_counter() - started,
                                  'audio_sha256': row['sha256']})
        save(options.output / 'gigaam.json', report)
        print('GIGAAM READY', row['id'], round(report['samples'][-1]['seconds'], 2), flush=True)
    report['complete'] = True
    save(options.output / 'gigaam.json', report)


def nvidia(options):
    samples = selected_samples(options)
    model = ROOT / 'models/nemotron-3.5-asr-streaming-0.6b.q8_0.gguf'
    with model.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != '3fc991d3badad7277c11030a7519832cddaf2057aafed6d4b25147e953a070b1':
            raise ValueError('NVIDIA weights failed verification')
    exe = Path(r'D:\DrawingAI_runs\diarization-2026-11-01\runtime\nemo-speech-0.3.0-windows-x86_64-vulkan\bin\nemo-speech.exe')
    report = {'model': 'NVIDIA Nemotron 3.5 ASR Streaming 0.6B Q8_0',
              'revision': 'ea30d66debe3740a08b573244286791d423d6b3e',
              'runtime': 'NeMo-Speech.cpp 0.3.0', 'complete': False, 'samples': []}
    # Short diagnostic first; each reported timing includes a fresh model load.
    for row in sorted(samples, key=lambda r: r['duration_seconds']):
        output = options.output / f'nvidia-native/{row["id"]}.json'
        output.parent.mkdir(exist_ok=True)
        attempts = []
        for device in ['vulkan', 'cpu']:
            command = [str(exe), 'transcribe', row['local_audio_path'], '--model', str(model),
                       '--device', device, '--language', 'ru-RU', '--format', 'json',
                       '--asr.streaming.rnnt_right_context', '-1', '--output', str(output), '--force']
            started = time.perf_counter()
            try:
                result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8',
                                        errors='replace', timeout=240,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                seconds = time.perf_counter() - started
                (output.parent / f'{row["id"]}-{device}.log').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
                if result.returncode:
                    raise RuntimeError(f'nemo-speech exit {result.returncode}')
                raw = json.loads(output.read_text(encoding='utf-8-sig'))
                text = raw.get('text', raw.get('transcript'))
                if not isinstance(text, str) or not text.strip():
                    raise ValueError(f'Unexpected result schema: {list(raw)}')
                report['samples'].append({'id': row['id'], 'text': text.strip(),
                    'seconds': seconds, 'includes_load': True, 'device': device,
                    'audio_sha256': row['sha256'], 'command': command, 'prior_failures': attempts})
                save(options.output / 'nvidia.json', report)
                print('NVIDIA READY', row['id'], device, round(seconds, 2), flush=True)
                break
            except Exception as error:
                attempts.append({'device': device, 'error': str(error)})
                print('NVIDIA ATTEMPT FAILED', row['id'], device, str(error), flush=True)
        else:
            raise RuntimeError(f'NVIDIA failed on {row["id"]}: {attempts}')
    report['complete'] = True
    save(options.output / 'nvidia.json', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'giga', 'nvidia'])
    parser.add_argument('--manifest', type=Path, default=ROOT / 'manifest.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'results')
    parser.add_argument('--ids', nargs='*')
    options = parser.parse_args()
    if options.action == 'prepare':
        prepare()
    else:
        globals()[options.action](options)
