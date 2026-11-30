"""Experimental comparison bootstrap. Writes all downloads and caches to D:."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import time
import urllib.request

ROOT = Path(r'D:\DrawingAI_runs\pii-comparison-2026-11-01')
REPOS = {'metrika': 'metrika-labs/ru-pii-ner-gliner2.5',
         'nym': 'Wismut/nym-pii-multilingual', 'llaim': 'LLAIMlegal/ru-legal-ner'}


def small_download(item):
    target, url, size, blob_id = item
    for attempt in range(6):
        try:
            with urllib.request.urlopen(url, timeout=45) as response:
                data = response.read()
            if len(data) != size:
                raise ValueError('Unexpected size')
            checksum = hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()
            if blob_id and checksum != blob_id:
                raise ValueError('Git blob checksum mismatch')
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            return {'file': str(target.relative_to(ROOT)), 'sha256': hashlib.sha256(data).hexdigest()}
        except Exception:
            if attempt == 5:
                raise
            time.sleep(attempt + 1)


def main():
    small, summary = [], {}
    for key, repo in REPOS.items():
        metadata = json.loads((ROOT/'reports'/f'{key}-metadata.json').read_text(encoding='utf-8'))
        revision = metadata['sha']
        manifest = []
        for entry in metadata['siblings']:
            name = entry['rfilename']
            if key == 'nym':
                selected = name.startswith('int8/') or name == 'README.md'
            elif key == 'metrika':
                selected = name not in ['.gitattributes']
            else:
                selected = name in ['README.md', 'config.json', 'tokenizer.json',
                                    'tokenizer_config.json', 'model.safetensors', 'llaim_ner.py']
            if not selected:
                continue
            target = ROOT/'models'/key/name
            url = f'https://huggingface.co/{repo}/resolve/{revision}/{name}'
            if entry.get('lfs'):
                manifest.append({'path': str(target.relative_to(ROOT)).replace('\\', '/'),
                                 'url': url, 'size': entry['size'], 'sha256': entry['lfs']['sha256']})
            else:
                small.append((target, url, entry['size'], entry.get('blobId')))
        (ROOT/'reports'/f'{key}-download-manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        summary[key] = {'repo': repo, 'revision': revision, 'large_bytes': sum(x['size'] for x in manifest)}
    (ROOT/'reports'/'model-selection.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        checks = list(pool.map(small_download, small))
    (ROOT/'reports'/'small-file-checksums.json').write_text(json.dumps(checks, indent=2), encoding='utf-8')
    print(json.dumps({'small_files_verified': len(checks), 'models': summary}, indent=2), flush=True)


if __name__ == '__main__':
    main()
