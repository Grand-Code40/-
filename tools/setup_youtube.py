"""Provision the pinned, isolated YouTube downloader and Node.js executable."""
from importlib.metadata import distributions
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime_paths import YOUTUBE_HOME
from tools.setup_artifacts import download_verified, publish_directory, sha256
from youtube_input import DownloadSettings, check_installation

PACKAGES = {
    'yt-dlp': '2026.10.26', 'yt-dlp-ejs': '0.8.0', 'brotli': '1.2.1',
    'certifi': '2026.10.23', 'mutagen': '1.48.1', 'pycryptodomex': '3.24.1',
    'requests': '2.34.2', 'urllib3': '2.8.0', 'websockets': '17.4',
    'charset-normalizer': '3.5.2', 'idna': '3.20',
}
NODE_VERSION = 'v24.17.0'
NODE_URL = f'https://nodejs.org/download/release/{NODE_VERSION}/win-x64/node.exe'
NODE_SHA = 'c6335d08331c23d68b9f2b18adb102002d76ef150b47248e954c507e0d033664'


def dependencies_ready(deps):
    installed = {d.metadata['Name'].lower().replace('_', '-'): d.version
                 for d in distributions(path=[str(deps)]) if d.metadata['Name']}
    if any(installed.get(name) != version for name, version in PACKAGES.items()):
        return False
    probe = (
        'import sys; sys.path.insert(0, sys.argv[1]); '
        'import brotli, certifi, charset_normalizer, idna, mutagen, requests, urllib3, websockets; '
        'from Cryptodome.Cipher import AES; import yt_dlp, yt_dlp_ejs'
    )
    return subprocess.run([sys.executable, '-I', '-S', '-B', '-c', probe, str(deps)],
                          capture_output=True, timeout=30).returncode == 0


def install_dependencies(deps, staging):
    if dependencies_ready(deps):
        return
    staged_deps = staging / deps.name
    env = dict(os.environ, TEMP=str(staging), TMP=str(staging), PYTHONDONTWRITEBYTECODE='1')
    subprocess.run([
        sys.executable, '-B', '-m', 'pip', 'install', '--disable-pip-version-check',
        '--no-cache-dir', '--no-compile', '--only-binary=:all:', '--target', str(staged_deps),
        *(f'{name}=={version}' for name, version in PACKAGES.items()),
    ], env=env, check=True)
    if not dependencies_ready(staged_deps):
        raise RuntimeError('Не удалось проверить зависимости загрузчика YouTube после установки.')
    publish_directory(staged_deps, deps)


def check_node(exe):
    version = subprocess.check_output([str(exe), '--version'], text=True, timeout=20).strip()
    if version != NODE_VERSION:
        raise RuntimeError(f'Загрузчику YouTube требуется Node.js {NODE_VERSION}.')


def install_node(exe, staging):
    if exe.is_file() and sha256(exe) == NODE_SHA:
        check_node(exe)
        return
    staged_exe = staging / exe.name
    download_verified(NODE_URL, staged_exe, NODE_SHA)
    check_node(staged_exe)
    exe.parent.mkdir(parents=True, exist_ok=True)
    staged_exe.replace(exe)


def main():
    runtime = YOUTUBE_HOME
    settings = DownloadSettings(runtime=runtime)
    runtime.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='setup-', dir=runtime) as temporary:
        staging = Path(temporary)
        install_dependencies(runtime / 'deps', staging)
        install_node(settings.node, staging)
        check_installation(settings)
        manifest = staging / 'manifest.json'
        manifest.write_text(json.dumps({'packages': PACKAGES,
                                        'node': {'version': NODE_VERSION, 'sha256': NODE_SHA},
                                        'remote_components': False}, indent=2), encoding='utf-8')
        manifest.replace(runtime / manifest.name)
    print(f'Загрузчик YouTube готов: {runtime}')


if __name__ == '__main__':
    main()
