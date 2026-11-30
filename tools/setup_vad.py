"""Install the pinned public Silero VAD artifact; runtime inference stays offline."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from speech_activity import DEFAULT_VAD_MODEL, VAD_MODEL_SHA256, VAD_REVISION


UPSTREAM = f'https://raw.githubusercontent.com/snakers4/silero-vad/{VAD_REVISION}'
ASSETS = {
    DEFAULT_VAD_MODEL.name: {
        'url': f'{UPSTREAM}/src/silero_vad/data/silero_vad_openvino_16k.onnx',
        'sha256': VAD_MODEL_SHA256,
    },
    'LICENSE': {
        'url': f'{UPSTREAM}/LICENSE',
        'sha256': '2e63e9a38b6e8fc0c7bc37ce174caca1862870856c6daf5697cfb785e925520b',
    },
}


def download_verified(url: str, destination: Path, expected_sha256: str) -> None:
    """Reuse a verified file or atomically replace it after SHA-256 validation."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file() and hashlib.sha256(destination.read_bytes()).hexdigest() == expected_sha256:
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix=destination.name + '.', suffix='.part',
                                         dir=destination.parent, delete=False) as output:
            temporary = Path(output.name)
            checksum = hashlib.sha256()
            request = Request(url, headers={'User-Agent': 'local-transcriber-vad-setup'})
            with urlopen(request, timeout=120) as response:
                while True:
                    block = response.read(64 * 1024)
                    if not block:
                        break
                    output.write(block)
                    checksum.update(block)
        if checksum.hexdigest() != expected_sha256:
            raise RuntimeError(f'SHA-256 verification failed for {destination.name}; '
                               'the existing file was not changed')
        temporary.replace(destination)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def install_vad(destination: Path = DEFAULT_VAD_MODEL.parent) -> Path:
    destination = Path(destination)
    for filename, asset in ASSETS.items():
        download_verified(asset['url'], destination / filename, asset['sha256'])
    manifest = {
        'model': 'snakers4/silero-vad',
        'revision': VAD_REVISION,
        'license': 'MIT',
        'license_file': 'LICENSE',
        'format': 'ONNX, upstream OpenVINO-compatible 16 kHz model',
        'sample_rate': 16000,
        'runtime': {'device': 'CPU', 'precision': 'f32', 'threads': 1},
        'files': ASSETS,
    }
    temporary = destination / 'installed-model.json.part'
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(destination / 'installed-model.json')
    return destination / DEFAULT_VAD_MODEL.name


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('home', nargs='?', type=Path, default=DEFAULT_VAD_MODEL.parents[2],
                        help='Existing transcription home (models are stored under models/silero-vad)')
    arguments = parser.parse_args(argv)
    model = install_vad(arguments.home / 'models' / 'silero-vad')
    print(f'Verified offline VAD model ready: {model}', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
