"""Install the live meeting assistant's small dependencies."""
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime_paths import WORKER_PYTHON

PACKAGES={'PyAudioWPatch':'0.2.12.8','pypdf':'6.1.3','Pillow':'12.0.0'}


def main():
    if Path(sys.executable).resolve() != WORKER_PYTHON.resolve():
        raise RuntimeError('Run Setup.cmd to prepare the program Python environment.')
    try:
        if all(version(name) == pinned for name, pinned in PACKAGES.items()):
            return
    except PackageNotFoundError:
        pass
    subprocess.run([sys.executable, '-B', '-m', 'pip', 'install', '--no-cache-dir',
                    '--no-compile', '--disable-pip-version-check', '--only-binary=:all:',
                    *(f'{name}=={pinned}' for name, pinned in PACKAGES.items())], check=True)


if __name__=='__main__':main()
