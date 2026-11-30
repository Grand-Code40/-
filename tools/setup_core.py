"""Install the offline Russian transcription runtime in the shared Windows venv."""
import argparse
from importlib import metadata
import json
from pathlib import Path
import re
import subprocess
import sys
import sysconfig
from urllib.parse import quote

from install_gigaam import fetch_verified, install, read_json, write_json
from runtime_paths import ASR_HOME, PII_HOME, WORKER_PYTHON

TORCH_WHEEL = 'https://download-r2.pytorch.org/whl/cpu/torch-2.14.1%2Bcpu-cp311-cp311-win_amd64.whl'
TORCH_SHA256 = 'd14b0c8a66345b7ba43adfa86fc20d89087a0a92e440004755d49d2468ddc6e0'
AUDIO_WHEEL = 'https://download-r2.pytorch.org/whl/cpu/torchaudio-2.11.1%2Bcpu-py3-none-win_amd64.whl'
AUDIO_SHA256 = '225163573057c05095824dcb7955b4bf605cae688add842951cba20d54cc4470'
ANTLR_SOURCE = (
    'https://files.pythonhosted.org/packages/3e/38/'
    '7859ff46355f76f8d19459005ca000b6e7012f2f1ca597746cbcd1fbfe5e/'
    'antlr4-python3-runtime-4.9.3.tar.gz'
    '#sha256=f224469b4168294902bb1efa80a8bf7855f24c99aef99cbefc1bcd3cce77881b'
)
# TorchAudio 2.11.1 supports PyTorch 2.11 and all later releases.
PACKAGE_VERSIONS = {
    'torch': '2.14.1+cpu',
    'torchaudio': '2.11.1+cpu',
    'gliner2': '2.1.0',
    'transformers': '5.16.1',
    'onnxruntime': '1.31.1',
    'numpy': '2.3.5',
    'imageio-ffmpeg': '0.6.0',
    'hydra-core': '1.3.2',
    'omegaconf': '2.3.0',
    'antlr4-python3-runtime': '4.9.3',
    'onnx': '1.19.1',
    'soundfile': '0.13.1',
    'sentencepiece': '0.2.1',
    'psutil': '7.2.2',
}

METRIKA_REPO = 'metrika-labs/ru-pii-ner-gliner2.5'
METRIKA_REVISION = '7a410193d83373e61d029944aac77ae47ffb5d9a'
METRIKA_WEIGHTS_SHA256 = 'bb2d39a2cc6f97480fa3eb441fc0994e76cd04b4d34d14f4013496b5f56b22b4'
METRIKA_FILES = (
    'config.json', 'encoder_config/config.json', 'model.safetensors',
    'tokenizer.json', 'tokenizer_config.json', 'README.md', 'NOTICE',
)


def installed_version(name):
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def pip(*arguments):
    subprocess.run([
        sys.executable, '-I', '-B', '-m', 'pip', '--isolated',
        '--disable-pip-version-check', '--no-input', *arguments,
    ], check=True)


def install_packages():
    pinned_artifacts = {
        'torch': f'{TORCH_WHEEL}#sha256={TORCH_SHA256}',
        'torchaudio': f'{AUDIO_WHEEL}#sha256={AUDIO_SHA256}',
        'antlr4-python3-runtime': ANTLR_SOURCE,
    }
    needs_gliner_extras = not all(installed_version(name) for name in ('peft', 'safetensors'))
    requirements = []
    needs_install = False
    for name, version in PACKAGE_VERSIONS.items():
        missing = installed_version(name) != version
        # pip check ignores dependencies selected by an installation extra.
        needs_install = needs_install or missing or (name == 'gliner2' and needs_gliner_extras)
        artifact = pinned_artifacts.get(name) if missing else None
        package = 'gliner2[local]' if name == 'gliner2' else name
        requirements.append(f'{name} @ {artifact}' if artifact else f'{package}=={version}')
    if not needs_install:
        try:
            pip('check')
            return
        except subprocess.CalledProcessError:
            print('Repairing dependencies in the existing Python environment', flush=True)
    print('Installing Python dependencies for offline transcription', flush=True)
    pip('install', '--index-url', 'https://pypi.org/simple',
        '--timeout', '120', '--retries', '5', '--no-cache-dir', '--no-compile',
        '--only-binary=:all:', '--no-binary=antlr4-python3-runtime', *requirements)
    pip('check')


def verified_metrika_records(document):
    if document.get('revision') != METRIKA_REVISION:
        return False
    files = document.get('files')
    if not isinstance(files, dict) or set(files) != set(METRIKA_FILES):
        return False
    for entry in files.values():
        if not isinstance(entry, dict):
            return False
        length = {'git-sha1': 40, 'sha256': 64}.get(entry.get('algorithm'))
        if not length or not re.fullmatch(rf'[0-9a-f]{{{length}}}', str(entry.get('digest'))):
            return False
        if not isinstance(entry.get('size'), int) or entry['size'] <= 0:
            return False
    return files['model.safetensors']['digest'] == METRIKA_WEIGHTS_SHA256


def metrika_records(destination):
    manifest = destination / 'installed-model.json'
    if manifest.is_file():
        try:
            document = json.loads(manifest.read_text(encoding='utf-8'))
            if isinstance(document, dict) and verified_metrika_records(document):
                return document
        except ValueError:
            pass
    # Reuse metadata from the earlier experiment when it records the same commit.
    legacy = PII_HOME / 'reports/metrika-metadata.json'
    document = None
    if legacy.is_file():
        try:
            document = json.loads(legacy.read_text(encoding='utf-8-sig'))
        except ValueError:
            pass
    if not isinstance(document, dict) or document.get('sha') != METRIKA_REVISION:
        document = read_json(
            f'https://huggingface.co/api/models/{METRIKA_REPO}/revision/{METRIKA_REVISION}?blobs=true'
        )
    files = {}
    for entry in document.get('siblings', ()):
        name = entry['rfilename']
        if name in METRIKA_FILES:
            lfs = entry.get('lfs')
            files[name] = {
                'algorithm': 'sha256' if lfs else 'git-sha1',
                'digest': lfs['sha256'] if lfs else entry['blobId'],
                'size': entry['size'],
            }
    result = {'repo': METRIKA_REPO, 'revision': document.get('sha'), 'files': files}
    if not verified_metrika_records(result):
        raise RuntimeError(f'Incomplete or unexpected Metrika metadata for {METRIKA_REVISION}')
    return result


def install_metrika(destination):
    document = metrika_records(destination)
    for name, record in document['files'].items():
        url = f'https://huggingface.co/{METRIKA_REPO}/resolve/{METRIKA_REVISION}/{quote(name)}?download=true'
        fetch_verified(url, destination / name, record['algorithm'], record['digest'],
                       size=record['size'], range_size=32 * 1048576 if name == 'model.safetensors' else None)
    write_json(destination / 'installed-model.json', document)
    print(f'Metrika ready: {destination}', flush=True)


def check_runtime():
    code = (
        'import sys; sys.path.insert(0, sys.argv[1]); '
        'import gigaam, numpy, onnxruntime, torch, torchaudio; '
        'from gliner2 import AutoExtractor; from transformers.initialization import no_init_weights; '
        'assert torch.version.cuda is None and "CPUExecutionProvider" in onnxruntime.get_available_providers(); '
        'spec = torchaudio.transforms.MelSpectrogram(sample_rate=16000, n_fft=400, n_mels=40); '
        'assert spec(torch.zeros(1, 1600)).shape == (1, 40, 9)'
    )
    subprocess.run([sys.executable, '-I', '-B', '-c', code, str(ASR_HOME / 'runtime/GigaAM')],
                   check=True, timeout=120)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    if (sysconfig.get_platform() != 'win-amd64' or sys.version_info[:2] != (3, 11)
            or Path(sys.executable).resolve() != WORKER_PYTHON.resolve()):
        raise RuntimeError(f'Setup requires the Windows x64 Python 3.11 environment at {WORKER_PYTHON}')
    install_packages()
    install()
    install_metrika(PII_HOME / 'models/metrika')
    check_runtime()
    print('Offline transcription runtime verified', flush=True)


if __name__ == '__main__':
    main()
