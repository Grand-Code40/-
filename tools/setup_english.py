"""Install the pinned offline speech and privacy models on D:."""
from hashlib import file_digest
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import Settings
from whisper_asr import (DETECTOR_ID, DETECTOR_REVISION, MODEL_FILES, MODEL_ID, MODEL_REVISION,
                         PACKAGES, PRIVACY_ID, PRIVACY_REVISION, check_installation)


SOURCES = {
    'whisper-large-v3': (MODEL_ID, MODEL_REVISION, {
        'model.bin':'69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1'}),
    'whisper-base': (DETECTOR_ID, DETECTOR_REVISION, {
        'model.bin':'d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9'}),
    'pii': (PRIVACY_ID, PRIVACY_REVISION, {
        'model.safetensors':'0280f6f39f6012da50b6640bad438d9b7e763a1b0102094115d1b710c4dd79b6',
        'tokenizer.json':'f6df10ec83bea993035b2dd7c39345a3d4fcf23421c2adb6cb4ffc1e6d1bc4b5'}),
}


def download(target, url, size, digest):
    if target.is_file() and target.stat().st_size == size:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=target.name+'-', suffix='.part', dir=target.parent,
                                     delete=False) as stream:
        temporary = Path(stream.name)
    try:
        subprocess.run(['curl.exe', '-fLsS', '--retry', '2', '--connect-timeout', '20',
                        '--speed-time', '60', '--speed-limit', '1024',
                        '--output', str(temporary), url], check=True)
        if temporary.stat().st_size != size:
            raise RuntimeError(f'Неверный размер файла модели: {target.name}')
        if digest:
            with temporary.open('rb') as stream:
                if file_digest(stream, 'sha256').hexdigest() != digest:
                    raise RuntimeError(f'Неверная контрольная сумма: {target.name}')
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    from importlib.metadata import distributions
    home = Settings().english_home
    deps = home/'deps'
    installed = {d.metadata['Name'].lower().replace('_', '-'):d.version
                 for d in distributions(path=[str(deps)])}
    if any(installed.get(name) != version for name, version in PACKAGES.items()):
        scratch = home/'temp'
        scratch.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, TEMP=str(scratch), TMP=str(scratch), PYTHONDONTWRITEBYTECODE='1')
        subprocess.run([sys.executable, '-B', '-m', 'pip', 'install', '--disable-pip-version-check',
                        '--no-cache-dir', '--no-compile', '--only-binary=:all:', '--no-deps', '--upgrade',
                        '--target', str(deps), *(f'{name}=={version}' for name, version in PACKAGES.items())],
                       env=env, check=True)
    for name, (repo, revision, hashes) in SOURCES.items():
        for filename, size in MODEL_FILES[name].items():
            target = home/'models'/name/filename
            url = f'https://huggingface.co/{repo}/resolve/{revision}/{quote(filename)}?download=true'
            download(target, url, size, hashes.get(filename))
    check_installation(home)
    print(f'Whisper language detection and English transcription ready: {home}')


if __name__ == '__main__':
    main()
