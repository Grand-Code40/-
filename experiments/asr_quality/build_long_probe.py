"""Deterministic long-form mechanics probe, NOT part of corpus WER.

Concatenates all OpenSTT clips in frozen order with two-second digital silence.
This tests window transitions and pauses, not an authentic long conversation.
"""
import argparse
import hashlib
import json
from pathlib import Path
import wave


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    original = json.loads(args.manifest.read_text(encoding='utf-8'))
    samples = original['samples']
    args.output.mkdir(parents=True, exist_ok=True)
    audio = args.output / 'long_probe.wav'
    blocks, cursor, boundaries = [], 0, []
    for index, sample in enumerate(samples):
        source = Path(sample['local_audio_path'])
        assert hashlib.sha256(source.read_bytes()).hexdigest() == sample['sha256']
        with wave.open(str(source), 'rb') as wav:
            assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 16000)
            frames = wav.readframes(wav.getnframes())
        if index:
            blocks.append(b'\0' * (16000 * 2 * 2))
            cursor += 2
        duration = len(frames) / 32000
        boundaries.append({'id': sample['id'], 'start': cursor, 'end': cursor + duration})
        cursor += duration
        blocks.append(frames)
    with wave.open(str(audio), 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        for frames in blocks:
            wav.writeframes(frames)
    manifest = {'complete': True, 'separate_diagnostic_not_primary_benchmark': True,
                'construction': 'All fixed OpenSTT clips in original manifest order with 2s silence between. '
                                'Unrelated topics; this is not a natural meeting.',
                'input_manifest_sha256': hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
                'boundaries': boundaries,
                'samples': [{'id': 'openstt_long_probe', 'dataset': 'Constructed long-form probe',
                             'domain': 'synthetic sequence of existing clips', 'split': 'diagnostic',
                             'source_url': 'https://github.com/snakers4/open_stt',
                             'reference_provenance': 'Concatenation of the same 16 upstream manual validation references.',
                             'license': samples[0]['license'],
                             'reference': ' '.join(s['reference'] for s in samples),
                             'local_audio_path': str(audio), 'duration_seconds': cursor,
                             'sha256': hashlib.sha256(audio.read_bytes()).hexdigest()}]}
    (args.output / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Long probe: {len(samples)} clips, {cursor:.2f} seconds; separate diagnostic only.')


if __name__ == '__main__':
    main()
