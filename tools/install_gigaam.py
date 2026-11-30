"""Provision the pinned GigaAM model, source, and local FFmpeg executable."""
from hashlib import file_digest, sha1
import http.client
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gigaam_asr import MODEL_MD5, MODEL_REVISION
from runtime_paths import ASR_HOME, RUNS, WORKER_PYTHON

SOURCE = RUNS / 'asr-model-comparison-2026-11-02'
MODEL_SHA = 'f60c62fe45902d967000770a12f260de7c5ac4d4b8e5e852f1df8c548e3958b5'
TOKENIZER_SHA = '828c12c991019eef952a960661f25a92d6ad279591e2ea466b4aeddf1d20a18a'
MODEL_URL = 'https://cdn.chatwm.opensmodel.sberdevices.ru/GigaAM'
SOURCE_REPO = 'salute-developers/GigaAM'
SOURCE_FILES = {
    'LICENSE': '8d9a2e761e0feada9c9347a3f2265aee4653dba7',
    'gigaam/__init__.py': 'd0b7c89f89d07d9cac73c8be733d00eebc3511b0',
    'gigaam/decoder.py': 'ebcb49cf4eeee9044307eb8191e184fac57d8d52',
    'gigaam/decoding.py': 'a5e0911ccefa3ff72eaa65b12c66109963f46581',
    'gigaam/encoder.py': '1d69d40cf54e11ad9eec8a1c5045d5c0c2c1ee4c',
    'gigaam/model.py': 'fbcd07e746f3c60662a3d3d9d24c360c397b5c3f',
    'gigaam/onnx_utils.py': 'e01fc1c74208d05d3fb741b5cb12003d8e9e6c29',
    'gigaam/preprocess.py': 'fb6ebde7837adf7401cdb674065e66a7892a33ac',
    'gigaam/timestamps_utils.py': '472c989c142453e61dafb85da1e0adaeccb21a19',
    'gigaam/types.py': '92cb57f99fd8e2731851877e5b10c141bddfe111',
    'gigaam/utils.py': '185854722e9fae8b3b5a1eabda5f13aed87659fa',
    'gigaam/vad_utils.py': 'c3d5e66422bf5c0fd7d6c179954e26c73be9a513',
    'pyproject.toml': '4a7844751482e909751fc3522b1073ab87c8190e',
}
RESPONSE_RANGE = re.compile(r'bytes (\d+)-(\d+)/(\d+)')
NETWORK_ERRORS = (URLError, TimeoutError, ConnectionError, http.client.HTTPException)


def checksum(path, algorithm='sha256'):
    with Path(path).open('rb') as stream:
        if algorithm == 'git-sha1':
            data = stream.read()
            return sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()
        return file_digest(stream, algorithm).hexdigest()


def matches(path, algorithm=None, digest=None, size=None):
    if digest is None and size is None:
        raise ValueError('Artifact verification requires an expected digest or size')
    return (
        path.is_file()
        and (size is None or path.stat().st_size == size)
        and (digest is None or checksum(path, algorithm) == digest)
    )


def request(url, **headers):
    return Request(url, headers={'User-Agent': 'Local-Transcriber-Setup/1.0', **headers})


def read_json(url):
    for attempt in range(3):
        try:
            with urlopen(request(url), timeout=45) as response:
                return json.load(response)
        except NETWORK_ERRORS as error:
            if attempt == 2 or isinstance(error, HTTPError) and error.code in (401, 404):
                raise
            time.sleep(2 ** attempt)


def write_json(path, document):
    part = path.with_name(path.name + '.part')
    part.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
    part.replace(path)


def fetch_verified(url, target, algorithm=None, digest=None, *, size=None, local=None, range_size=None):
    """Reuse exact content and keep partial network transfers for later retries."""
    if range_size and (not size or range_size < 1):
        raise ValueError('Bounded range downloads require a positive expected size')
    if matches(target, algorithm, digest, size):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + '.part')
    if local is not None and matches(local, algorithm, digest, size):
        shutil.copyfile(local, part)
    if matches(part, algorithm, digest, size):
        part.replace(target)
        return
    failures = 0
    while True:
        offset = part.stat().st_size if part.exists() else 0
        if size is not None and offset >= size:
            part.unlink(missing_ok=True)
            offset = 0
        download_url = url
        headers = {'Range': f'bytes={offset}-'} if offset else {}
        if range_size:
            last = min(offset + range_size, size) - 1
            byte_range = f'{offset}-{last}'
            headers = {'Range': f'bytes={byte_range}'}
            # Keep CDN cache entries for different ranges and redirected URLs distinct.
            separator = '&' if '?' in url else '?'
            download_url += f'{separator}range={byte_range}'
        print(f'Downloading {target.name}' + (f' from {offset // 1048576} MiB' if offset else ''), flush=True)
        try:
            with urlopen(request(download_url, **headers), timeout=90) as response:
                if response.status == 206:
                    bounds = RESPONSE_RANGE.fullmatch(response.headers.get('Content-Range', ''))
                    if not bounds or int(bounds[1]) != offset:
                        raise ValueError('Unexpected download range')
                    end = int(bounds[2]) + 1
                    total = int(bounds[3])
                    if not offset < end <= total:
                        raise ValueError('Invalid download range')
                else:
                    offset = 0
                    total = int(response.headers.get('Content-Length', 0))
                    end = total or size
                if size is not None and total and total != size:
                    raise ValueError(f'Unexpected download size: {total}, expected {size}')
                current = offset
                report_at = current + 64 * 1048576
                with part.open('ab' if offset else 'wb') as stream:
                    while block := response.read(1024 * 1024):
                        stream.write(block)
                        current += len(block)
                        if current >= report_at:
                            print(f'  {target.name}: {current // 1048576} MiB', flush=True)
                            report_at = current + 64 * 1048576
                if end and current != end:
                    raise ValueError(f'Incomplete transfer: {current}/{end} bytes')
                if total and current < total:
                    failures = 0
                    continue
            if not matches(part, algorithm, digest, size):
                part.unlink(missing_ok=True)
                raise ValueError('Checksum mismatch')
            part.replace(target)
            return
        except (*NETWORK_ERRORS, ValueError) as error:
            if isinstance(error, HTTPError) and error.code == 416:
                part.unlink(missing_ok=True)
            failures += 1
            if failures == 4 or isinstance(error, HTTPError) and error.code in (401, 404):
                raise RuntimeError(f'Could not verify {target.name} from {url}: {error}') from error
            print(f'  Retrying {target.name}: {error}', flush=True)
            time.sleep(2 ** (failures - 1))


def install_source(destination):
    for name, digest in SOURCE_FILES.items():
        upstream = f'https://raw.githubusercontent.com/{SOURCE_REPO}/{MODEL_REVISION}/{quote(name)}'
        local = SOURCE / f'runtime/GigaAM-api-{MODEL_REVISION}' / name
        fetch_verified(upstream, destination / name, 'git-sha1', digest, local=local)


def runnable_ffmpeg(path):
    if path.is_file():
        try:
            result = subprocess.run([str(path), '-version'], capture_output=True, timeout=20,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            return result.returncode == 0 and result.stdout.startswith(b'ffmpeg version')
        except (OSError, subprocess.TimeoutExpired):
            pass
    return False


def install_ffmpeg(target):
    if runnable_ffmpeg(target):
        return
    spec = find_spec('imageio_ffmpeg')
    if spec is None or spec.origin is None:
        raise RuntimeError('FFmpeg is missing. Run Setup.cmd to install imageio-ffmpeg.')
    binaries = Path(spec.origin).parent / 'binaries'
    source = next(binaries.glob('ffmpeg-win-x86_64-*.exe'), None)
    if source is None or not runnable_ffmpeg(source):
        raise RuntimeError('The imageio-ffmpeg Windows x64 wheel has no working FFmpeg executable.')
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.stem + '.part.exe')
    part.unlink(missing_ok=True)
    try:
        try:
            os.link(source, part)
        except OSError:
            shutil.copyfile(source, part)
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)


def install(destination=ASR_HOME):
    destination = Path(destination).resolve()
    if destination == RUNS.resolve() or not destination.is_relative_to(RUNS.resolve()):
        raise ValueError(f'GigaAM must be installed under {RUNS}')
    install_ffmpeg(destination / 'bin/ffmpeg.exe')
    install_source(destination / 'runtime/GigaAM')
    for name, digest, size in (
        ('v3_e2e_rnnt.ckpt', MODEL_SHA, 448929252),
        ('v3_e2e_rnnt_tokenizer.model', TOKENIZER_SHA, 255336),
    ):
        relative = Path('models/gigaam') / name
        fetch_verified(f'{MODEL_URL}/{name}', destination / relative, 'sha256', digest,
                       size=size, local=SOURCE / relative)
    for directory in ('temp', 'cache'):
        (destination / directory).mkdir(exist_ok=True)
    write_json(destination / 'installation.json', dict(
        model='GigaAM v3 E2E RNNT', revision=MODEL_REVISION, model_md5=MODEL_MD5, model_sha256=MODEL_SHA,
        tokenizer_sha256=TOKENIZER_SHA, python=str(WORKER_PYTHON), device='CPU',
        threads=8, max_chunk_seconds=24,
    ))
    print(f'GigaAM ready: {destination}', flush=True)


if __name__ == '__main__':
    install()
