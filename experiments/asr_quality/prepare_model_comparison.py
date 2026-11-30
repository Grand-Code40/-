"""Fetch pinned public ASR artifacts into the owner-approved D: run folder."""
import concurrent.futures
import base64
import hashlib
import json
from pathlib import Path
import re
import time
import sys
import urllib.request
import zipfile

ROOT = Path(r"D:\DrawingAI_runs\asr-model-comparison-2026-11-02")
GIGA_REV = "7447938d791c4f3e643386ee22c33777004293a5"
NEMO_REV = "ea30d66debe3740a08b573244286791d423d6b3e"


def fetch(url, path, algorithm=None, expected=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(path.suffix + ".part")
    if path.exists():
        verify(path, algorithm, expected)
        print(f"CACHED {path.name}", flush=True)
        return
    for attempt in range(4):
        start = part.stat().st_size if part.exists() else 0
        headers = {"User-Agent": "Local-ASR-Comparison/1.0"}
        if start:
            headers["Range"] = f"bytes={start}-"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=40) as response:
                if start and response.status != 206:
                    start = 0
                if start and not response.headers.get("Content-Range", "").startswith(f"bytes {start}-"):
                    raise ValueError("Unexpected resume range")
                total = start + int(response.headers.get("Content-Length", 0))
                current = start
                tick = time.monotonic()
                with part.open("ab" if start else "wb") as output:
                    while chunk := response.read(1024 * 1024):
                        output.write(chunk)
                        current += len(chunk)
                        if time.monotonic() - tick > 10:
                            print(f"DOWNLOAD {path.name} {current / 1048576:.1f}/{total / 1048576:.1f} MiB", flush=True)
                            tick = time.monotonic()
                if total and current != total:
                    raise ValueError(f"Incomplete download: {current}/{total}")
            verify(part, algorithm, expected)
            part.replace(path)
            print(f"READY {path.name} {path.stat().st_size} bytes", flush=True)
            return
        except Exception as error:
            print(f"RETRY {path.name} {attempt + 1}: {type(error).__name__}: {error}", flush=True)
            if attempt == 3:
                raise
            time.sleep(2)


def verify(path, algorithm, expected):
    if algorithm and expected:
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, algorithm).hexdigest()
        if actual != expected:
            raise ValueError(f"Hash mismatch for {path.name}: {actual}")


def ranged_fetch(url, path, algorithm, expected):
    if path.exists():
        verify(path, algorithm, expected)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + '.part')
    offset = partial.stat().st_size if partial.exists() else 0
    req = urllib.request.Request(url, headers={'Range': 'bytes=0-0'})
    with urllib.request.urlopen(req, timeout=40) as response:
        match = re.fullmatch(r'bytes 0-0/(\d+)', response.headers.get('Content-Range', ''))
        if response.status != 206 or not match:
            raise ValueError('Server does not support exact byte ranges')
        total = int(match[1])
        response.read()
    ranges = ROOT / 'downloads/ranges' / path.name
    ranges.mkdir(parents=True, exist_ok=True)
    block = 4 * 1024 * 1024
    parts = [(a, min(a + block, total) - 1) for a in range(offset, total, block)]

    def one(bounds):
        a, b = bounds
        piece = ranges / f'{a}-{b}.bin'
        if piece.exists() and piece.stat().st_size == b - a + 1:
            return piece
        for attempt in range(10):
            try:
                have = piece.stat().st_size if piece.exists() else 0
                if have == b - a + 1:
                    return piece
                if have > b - a + 1:
                    raise ValueError('Oversized range artifact')
                first = a + have
                range_url = url + ('&' if '?' in url else '?') + f'download=true&range={first}-{b}'
                request = urllib.request.Request(range_url, headers={'Range': f'bytes={first}-{b}'})
                with urllib.request.urlopen(request, timeout=40) as response:
                    if response.status != 206 or response.headers.get('Content-Range') != f'bytes {first}-{b}/{total}':
                        raise ValueError('Unexpected Content-Range')
                    with piece.open('ab' if have else 'wb') as output:
                        while data := response.read(8192):
                            output.write(data)
                if piece.stat().st_size != b - a + 1:
                    raise ValueError('Incomplete range')
                return piece
            except Exception as error:
                if attempt == 0:
                    print(f'RANGE RETRY {a}-{b}: {type(error).__name__}: {str(error)[:120]}', flush=True)
                if attempt == 9:
                    raise
                time.sleep(1)

    done = offset
    print(f'RESUME {path.name}: {offset / 1048576:.1f}/{total / 1048576:.1f} MiB', flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        jobs = [pool.submit(one, bounds) for bounds in parts]
        for job in concurrent.futures.as_completed(jobs):
            piece = job.result()
            done += piece.stat().st_size
            print(f'DOWNLOAD {path.name}: {done / 1048576:.1f}/{total / 1048576:.1f} MiB', flush=True)
    with partial.open('ab') as output:
        for a, b in parts:
            piece = ranges / f'{a}-{b}.bin'
            with piece.open('rb') as source:
                while data := source.read(1048576):
                    output.write(data)
    verify(partial, algorithm, expected)
    partial.replace(path)
    for a, b in parts:
        (ranges / f'{a}-{b}.bin').unlink()
    print(f'VERIFIED {path.name}', flush=True)


def fetch_source():
    url = f'https://api.github.com/repos/salute-developers/GigaAM/git/trees/{GIGA_REV}?recursive=1'
    with urllib.request.urlopen(url, timeout=40) as response:
        tree = json.load(response)
    entries = [r for r in tree['tree'] if r['type'] == 'blob' and
               (r['path'].startswith('gigaam/') and r['path'].endswith('.py') or r['path'] in ('LICENSE', 'pyproject.toml'))]
    target = ROOT / f'runtime/GigaAM-{GIGA_REV}'
    def one(row):
        path = target / row['path']
        fetch(f'https://raw.githubusercontent.com/salute-developers/GigaAM/{GIGA_REV}/{row["path"]}', path)
        data = path.read_bytes()
        digest = hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()
        if digest != row['sha']:
            raise ValueError(f'Source hash mismatch: {row["path"]}')
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(one, entries))
    print('VERIFIED GigaAM source', flush=True)


def fetch_source_api():
    rows = json.loads((ROOT / 'downloads/giga-tree.json').read_text(encoding='utf-8-sig'))
    target = ROOT / f'runtime/GigaAM-api-{GIGA_REV}'
    def one(row):
        dest = target / row['path']
        if dest.exists():
            data = dest.read_bytes()
        else:
            with urllib.request.urlopen(row['url'], timeout=40) as response:
                blob = json.load(response)
            data = base64.b64decode(blob['content'])
        digest = hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()
        if digest != row['sha']:
            raise ValueError('Source blob hash mismatch')
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        print('SOURCE VERIFIED', row['path'], flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(one, rows))


def main():
    artifacts = [
        (f"https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b/resolve/{NEMO_REV}/nemotron-3.5-asr-streaming-0.6b.q8_0.gguf", ROOT / "models/nemotron-3.5-asr-streaming-0.6b.q8_0.gguf", "sha256", "3fc991d3badad7277c11030a7519832cddaf2057aafed6d4b25147e953a070b1"),
        ("https://cdn.chatwm.opensmodel.sberdevices.ru/GigaAM/v3_e2e_rnnt.ckpt", ROOT / "models/gigaam/v3_e2e_rnnt.ckpt", "md5", "2730de7545ac43ad256485a462b0a27a"),
        ("https://cdn.chatwm.opensmodel.sberdevices.ru/GigaAM/v3_e2e_rnnt_tokenizer.model", ROOT / "models/gigaam/v3_e2e_rnnt_tokenizer.model", None, None),
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(ranged_fetch if item[2] else fetch, *item) for item in artifacts]
        jobs.append(pool.submit(fetch_source))
        for job in jobs:
            job.result()
    records = []
    for url, path, _, _ in artifacts:
        with path.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        records.append({"url": url, "path": str(path), "bytes": path.stat().st_size, "sha256": sha})
    (ROOT / "downloads/artifacts.json").write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    if '--source-only' in sys.argv:
        fetch_source_api()
    elif '--nvidia-only' in sys.argv:
        ranged_fetch(f'https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b/resolve/{NEMO_REV}/nemotron-3.5-asr-streaming-0.6b.q8_0.gguf', ROOT / 'models/nemotron-3.5-asr-streaming-0.6b.q8_0.gguf', 'sha256', '3fc991d3badad7277c11030a7519832cddaf2057aafed6d4b25147e953a070b1')
    else:
        main()
