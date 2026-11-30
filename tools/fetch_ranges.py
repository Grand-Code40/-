"""One-time bootstrap helper for unreliable downloads; SHA-256 verified output.

Usage: python fetch_ranges.py manifest.json ROOT
Manifest: [{"url": "https://...", "path": "relative/file", "size": 123,
            "sha256": "..."}]. Does not run or install downloaded content.
"""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import os
import sys
import threading
import time
import urllib.error
import urllib.request

BLOCK = 1024 * 1024


def digest(path):
    sha = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(BLOCK), b''):
            sha.update(block)
    return sha.hexdigest()


def main():
    root = Path(sys.argv[2]).resolve()
    manifest = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig'))
    jobs = []
    files = []
    for item in manifest:
        target = (root / item['path']).resolve()
        if not target.is_relative_to(root) or len(item['sha256']) != 64:
            raise ValueError('Invalid manifest path or checksum')
        if target.is_file() and target.stat().st_size == item['size'] and digest(target) == item['sha256']:
            print(f'Already verified: {target.name}', flush=True)
            continue
        parts = root / 'temp' / 'download-parts' / item['sha256']
        parts.mkdir(parents=True, exist_ok=True)
        # Resolve the public CDN redirect once, keeping signed URLs out of logs.
        request = urllib.request.Request(item['url'], headers={'Range': 'bytes=0-0'})
        for attempt in range(8):
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    if response.status != 206 or not response.headers.get('Content-Range', '').startswith('bytes 0-0/'):
                        raise RuntimeError('Server does not support validated range requests')
                    endpoint = response.url
                    response.read()
                break
            except Exception:
                if attempt == 7:
                    raise
                time.sleep(min(attempt + 1, 5))
        print(f'Download: {target.name} ({item["size"] / 1024**2:.1f} MiB)', flush=True)
        item.update(target=target, parts=parts)
        files.append(item)
        for number, start in enumerate(range(0, item['size'], BLOCK)):
            end = min(start + BLOCK, item['size']) - 1
            part = parts / f'{number:06}.part'
            jobs.append((endpoint, item['url'], start, end, part))

    started = time.monotonic()
    lock = threading.Lock()
    transferred = 0
    finished = 0
    last_report = started
    endpoints = {job[1]: job[0] for job in jobs}

    def fetch(job):
        nonlocal transferred, finished, last_report
        endpoint, source_url, start, end, part = job
        with lock:
            url = endpoints.get(source_url, endpoint)
        expected = end - start + 1
        if part.exists() and part.stat().st_size > expected:
            raise RuntimeError('Invalid partial file size')
        for attempt in range(30):
            have = part.stat().st_size if part.exists() else 0
            if have == expected:
                break
            first = start + have
            try:
                req = urllib.request.Request(url, headers={'Range': f'bytes={first}-{end}'})
                with urllib.request.urlopen(req, timeout=30) as response:
                    if response.status != 206 or not response.headers.get('Content-Range', '').startswith(f'bytes {first}-{end}/'):
                        raise RuntimeError('Unexpected Content-Range')
                    with lock:
                        endpoints[source_url] = response.url
                    with part.open('ab') as output:
                        remaining = expected - have
                        while remaining:
                            block = response.read(min(65536, remaining))
                            if not block:
                                raise IOError('Interrupted response')
                            output.write(block)
                            output.flush()
                            remaining -= len(block)
                            with lock:
                                transferred += len(block)
                if part.stat().st_size == expected:
                    break
            except Exception as error:
                if isinstance(error, urllib.error.HTTPError) and error.code in (401, 403):
                    # Public CDN URLs expire after one hour; obtain a fresh redirect.
                    url = source_url
                if attempt == 29:
                    raise RuntimeError(f'Part {part.name}: {type(error).__name__}') from None
                time.sleep(min(attempt + 1, 5))
        else:
            raise RuntimeError('Retry limit reached')
        with lock:
            finished += 1
            now = time.monotonic()
            if now - last_report >= 20 or finished == len(jobs):
                print(f'Parts {finished}/{len(jobs)}; received {transferred / 1024**2:.1f} MiB; '
                      f'mean {transferred / max(now-started, 0.001) / 1024:.0f} KiB/s', flush=True)
                last_report = now

    workers = max(1, min(32, int(os.environ.get('TRANSCRIBE_DOWNLOAD_WORKERS', '6'))))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(fetch, jobs))
    for item in files:
        target = item['target']
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = target.with_name(target.name + '.downloading')
        with staging.open('wb') as output:
            for number in range((item['size'] + BLOCK - 1) // BLOCK):
                output.write((item['parts'] / f'{number:06}.part').read_bytes())
        if staging.stat().st_size != item['size'] or digest(staging) != item['sha256']:
            raise RuntimeError(f'Checksum mismatch: {target.name}; output not activated')
        os.replace(staging, target)
        print(f'SHA-256 OK: {target.name}', flush=True)


if __name__ == '__main__':
    main()
