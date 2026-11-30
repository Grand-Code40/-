"""Add a selected one-minute dialogue without rerunning or replacing old examples."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import wave

from comparison_experiment import ROOT, save

RUN = ROOT / 'harder-dialogue'
SID = 'hard_dialogue_39m05'
SOURCE = Path(r'D:\DrawingAI_runs\audio-mix-pavel-2026-11-02\Разговор с Павлом автоматизатором.mp4')
SELECTION_SOURCE = Path(r'D:\DrawingAI_runs\transcriber-app-2026-11-01\results\Запись_20261102_161817_881f2af8\transcript.json')


def prepare():
    import numpy as np
    wav = ROOT / f'inputs/{SID}.wav'
    with wave.open(str(wav), 'rb') as stream:
        params = stream.getparams()
        pcm = stream.readframes(stream.getnframes())
    assert params.nchannels == 1 and params.sampwidth == 2 and params.framerate == 16000
    assert params.nframes == 60 * 16000
    audio = np.frombuffer(pcm, dtype='<i2').astype(np.float32)
    boundaries = [0]
    while len(audio) - boundaries[-1] > 24 * 16000:
        first, last = boundaries[-1] + 12 * 16000, boundaries[-1] + 22 * 16000
        cut = min(range(first, last - 1280, 320), key=lambda p: float(np.mean(audio[p:p+1280] ** 2))) + 640
        boundaries.append(cut)
    boundaries.append(len(audio))
    chunks = []
    for i, (first, last) in enumerate(zip(boundaries, boundaries[1:])):
        target = RUN / f'temp/chunk-{i}.wav'
        with wave.open(str(target), 'wb') as stream:
            stream.setparams(params)
            stream.writeframes(pcm[first*2:last*2])
        chunks.append({'path': str(target), 'start': first/16000, 'end': last/16000})
    assert sum(round((c['end']-c['start'])*16000) for c in chunks) == params.nframes
    reference_data = SELECTION_SOURCE.read_bytes()
    source_segs = json.loads(reference_data)['segments']
    active = [s for s in source_segs if s['start'] < 2405 and s['end'] > 2345]
    turns = sum(a.get('speaker') is not None and b.get('speaker') is not None and
                a['speaker'] != b['speaker'] for a, b in zip(active, active[1:]))
    sample = dict(id=SID, title='Сложный диалог: 39:05–40:05', duration_seconds=60,
                  local_audio_path=str(wav), reference='', has_reference=False,
                  media='media/hard-dialogue-39m05-40m05.mp4', kind='video',
                  source_description='Разговор с Павлом автоматизатором · 39:05–40:05',
                  selection_note=f'Частая смена голоса: {turns} переходов по автоматической разметке. Это не ручная оценка спикеров.',
                  sha256=hashlib.sha256(wav.read_bytes()).hexdigest(), giga_chunks=chunks,
                  source_path=str(SOURCE), source_start_seconds=2345,
                  selection={'method':'Selected for frequent valid speaker-label changes in an existing transcript, before new model runs.',
                             'speaker_changes':turns, 'selection_source':str(SELECTION_SOURCE),
                             'selection_source_sha256':hashlib.sha256(reference_data).hexdigest(),
                             'manual_reference':False, 'not_a_representative_benchmark':True})
    save(RUN / 'manifest.json', {'complete':True, 'samples':[sample]})
    print(f'PREPARED {SID}: 60 seconds, {turns} automatic speaker transitions, {len(chunks)} GigaAM chunks', flush=True)


def merge():
    incoming_manifest = json.loads((RUN / 'manifest.json').read_text(encoding='utf-8'))
    sample = incoming_manifest['samples'][0]
    sources = {
        'whisper': (ROOT / 'results/whisper/recognition.json', RUN / 'results/whisper/recognition.json'),
        'gigaam': (ROOT / 'results/gigaam.json', RUN / 'results/gigaam.json'),
        'nvidia': (ROOT / 'results/nvidia.json', RUN / 'results/nvidia.json'),
    }
    updates = {}
    for name, (old_path, new_path) in sources.items():
        old, new = [json.loads(p.read_text(encoding='utf-8')) for p in (old_path, new_path)]
        if new.get('complete') is not True or new.get('failures'):
            raise ValueError(f'Incomplete {name} run')
        if [s['id'] for s in new['samples']] != [SID]:
            raise ValueError(f'Wrong {name} sample set')
        row = new['samples'][0]
        if row.get('audio_sha256', row.get('sha256')) != sample['sha256']:
            raise ValueError('Mismatched input audio')
        old['samples'] = [r for r in old['samples'] if r['id'] != SID] + [row]
        old.setdefault('additional_runs', []).append({'path':str(new_path), 'ids':[SID], 'load_seconds':new.get('load_seconds')})
        updates[name] = old
    manifest_path = ROOT / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    manifest['samples'] = [s for s in manifest['samples'] if s['id'] != SID] + [sample]
    backup = RUN / 'backup'
    backup.mkdir(exist_ok=True)
    for name, (path, _) in sources.items():
        destination = backup / f'{name}.json'
        if not destination.exists():
            shutil.copyfile(path, destination)
    if not (backup / 'manifest.json').exists():
        shutil.copyfile(manifest_path, backup / 'manifest.json')
    save(manifest_path, manifest)
    whisper = updates['whisper']
    whisper['requested_sample_ids'] = [s['id'] for s in manifest['samples']]
    whisper['manifest_sha256'] = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    whisper['total_wall_seconds'] = round(sum(s['wall_seconds'] for s in whisper['samples']), 3)
    for name, (path, _) in sources.items():
        save(path, updates[name])
    print('MERGED: five samples, all three models; previous four samples preserved', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'merge'])
    globals()[parser.parse_args().action]()
