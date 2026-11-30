"""Combine disjoint completed runs covering exactly one frozen manifest."""
import argparse
import hashlib
import json
from pathlib import Path

from run_current import save_json
from score import validate_recognition


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--recognition', type=Path, nargs='+', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    manifest_bytes = args.manifest.read_bytes()
    manifest = json.loads(manifest_bytes)
    if manifest.get('complete') is not True:
        raise ValueError('Manifest incomplete')
    reports, provenance = [], []
    for path in args.recognition:
        content = path.read_bytes()
        data = json.loads(content)
        validate_recognition(data)
        reports.append(data)
        provenance.append({'file': str(path.resolve()), 'sha256': hashlib.sha256(content).hexdigest()})
    for key in ('settings', 'code_sha256', 'model_revision', 'normalization'):
        if any(r[key] != reports[0][key] for r in reports[1:]):
            raise ValueError(f'Cannot combine runs with different {key}')
    combined = {**reports[0], 'manifest': str(args.manifest),
                'manifest_sha256': hashlib.sha256(manifest_bytes).hexdigest(),
                'component_runs': provenance,
                'requested_sample_ids': [r['id'] for r in manifest['samples']],
                'samples': [row for report in reports for row in report['samples']],
                'failures': [row for report in reports for row in report['failures']],
                'total_wall_seconds': sum(r['total_wall_seconds'] for r in reports)}
    validate_recognition(combined)
    expected = {r['id']: r for r in manifest['samples']}
    for row in combined['samples']:
        if any(row[key] != expected[row['id']][key] for key in ('reference', 'sha256', 'local_audio_path')):
            raise ValueError('Sample differs from frozen manifest')
    args.output.mkdir(parents=True, exist_ok=True)
    save_json(args.output / 'recognition.json', combined)
    print(f'Combined {len(combined["samples"])} samples from {len(reports)} completed runs')


if __name__ == '__main__':
    main()
