"""Restore this computer's pinned, isolated YouTube downloader on D:."""
import hashlib
from importlib.metadata import distributions
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from youtube_input import DownloadSettings, RUNTIME, check_installation

PACKAGES = {
    'yt-dlp':'2026.10.26', 'yt-dlp-ejs':'0.8.0', 'brotli':'1.2.1',
    'certifi':'2026.10.23', 'mutagen':'1.48.1', 'pycryptodomex':'3.24.1',
    'requests':'2.34.2', 'urllib3':'2.8.0', 'websockets':'17.4',
    'charset-normalizer':'3.5.2', 'idna':'3.20',
}
NODE_VERSION = 'v24.17.0'


def main():
    runtime = RUNTIME.resolve()
    if not runtime.is_relative_to(Path(r'D:\DrawingAI_runs').resolve()):
        raise RuntimeError('YouTube runtime must stay on D:.')
    for name in ('deps','bin','temp'):
        (runtime/name).mkdir(parents=True, exist_ok=True)
    installed = {d.metadata['Name'].lower().replace('_','-'):d.version
                 for d in distributions(path=[str(runtime/'deps')])}
    if any(installed.get(name) != version for name, version in PACKAGES.items()):
        env = os.environ.copy()
        env.update(TEMP=str(runtime/'temp'),TMP=str(runtime/'temp'),PYTHONDONTWRITEBYTECODE='1')
        subprocess.run([sys.executable,'-B','-m','pip','install','--disable-pip-version-check',
            '--no-cache-dir','--no-compile','--upgrade','--target',str(runtime/'deps'),
            *(f'{name}=={version}' for name,version in PACKAGES.items())],env=env,check=True)
    settings = DownloadSettings()
    if not settings.node.exists():
        source = Path(shutil.which('node') or r'C:\Program Files\nodejs\node.exe')
        version = subprocess.check_output([str(source),'--version'],text=True).strip()
        if version != NODE_VERSION:
            raise RuntimeError(f'Для восстановления нужен уже установленный Node.js {NODE_VERSION}.')
        shutil.copy2(source, settings.node)
    version = subprocess.check_output([str(settings.node),'--version'],text=True).strip()
    if version != NODE_VERSION:
        raise RuntimeError('Версия отдельного JavaScript-окружения YouTube не совпадает с установленной.')
    check_installation(settings)
    with settings.node.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    (runtime/'manifest.json').write_text(json.dumps({'packages':PACKAGES,
        'node':{'version':version,'sha256':digest}, 'remote_components':False},indent=2),encoding='utf-8')
    print(f'YouTube downloader ready: {runtime}')


if __name__ == '__main__':
    main()
