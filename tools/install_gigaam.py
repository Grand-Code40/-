"""Install the already verified comparison winner into the stable local runtime."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gigaam_asr import DEFAULT_HOME, MODEL_MD5, MODEL_REVISION

RUNS = Path(r'D:\DrawingAI_runs')
SOURCE = RUNS/'asr-model-comparison-2026-11-02'
OLD = RUNS/'transcription-2026-11-01'
TOKENIZER_SHA = '828c12c991019eef952a960661f25a92d6ad279591e2ea466b4aeddf1d20a18a'


def checksum(path, algorithm='sha256'):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, algorithm).hexdigest()


def copy_changed(source, target):
    source, target = Path(source), Path(target)
    if target.is_file():
        a, b = source.stat(), target.stat()
        if (a.st_size, a.st_mtime_ns) == (b.st_size, b.st_mtime_ns):
            return str(target)
    return shutil.copy2(source, target)


def install(destination=DEFAULT_HOME):
    destination = Path(destination).resolve()
    if destination == RUNS.resolve() or not destination.is_relative_to(RUNS.resolve()):
        raise ValueError('Runtime must stay below D:\\DrawingAI_runs')
    models = destination/'models/gigaam'
    models.mkdir(parents=True, exist_ok=True)
    for name, algorithm, digest in (
        ('v3_e2e_rnnt.ckpt', 'md5', MODEL_MD5),
        ('v3_e2e_rnnt_tokenizer.model', 'sha256', TOKENIZER_SHA),
    ):
        target = models/name
        if target.is_file() and checksum(target, algorithm) == digest:
            continue
        source = SOURCE/'models/gigaam'/name
        if not source.is_file() or checksum(source, algorithm) != digest:
            raise RuntimeError(f'Missing verified local GigaAM asset: {name}')
        temporary = target.with_suffix(target.suffix+'.part')
        shutil.copyfile(source, temporary)
        if checksum(temporary, algorithm) != digest:
            temporary.unlink()
            raise RuntimeError('Copied model checksum mismatch')
        temporary.replace(target)
    trees = [
        (SOURCE/f'runtime/GigaAM-api-{MODEL_REVISION}', 'runtime/GigaAM'),
        (SOURCE/'giga_deps', 'deps'),
        (SOURCE/'giga_audio_deps', 'audio_deps'),
        (OLD/'.venv/Lib/site-packages/imageio_ffmpeg', 'deps/imageio_ffmpeg'),
        (OLD/'models/silero-vad', 'models/silero-vad'),
    ]
    for source, relative in trees:
        target = destination/relative
        if source.is_dir():
            shutil.copytree(source, target, dirs_exist_ok=True,
                            copy_function=copy_changed,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'binaries', '.git'))
        elif not target.is_dir():
            raise RuntimeError(f'Missing component: {relative}')
    target = destination/'bin/ffmpeg.exe'
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        source = SOURCE/'runtime/bin/ffmpeg.exe'
        try:
            os.link(source, target)
        except OSError:
            shutil.copyfile(source, target)
    for directory in ('temp', 'cache'):
        (destination/directory).mkdir(exist_ok=True)
    manifest = dict(model='GigaAM v3 E2E RNNT', revision=MODEL_REVISION,
                    model_md5=MODEL_MD5, tokenizer_sha256=TOKENIZER_SHA,
                    python=str(RUNS/'pii-comparison-2026-11-01/.venv/Scripts/python.exe'),
                    device='CPU', threads=8, max_chunk_seconds=24)
    (destination/'installation.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(f'GigaAM ready: {destination}')


if __name__ == '__main__':
    install()
