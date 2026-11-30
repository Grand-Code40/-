"""Pinned, small dependencies in the existing D: environment; no model copies."""
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys

PYTHON=Path(r'D:\DrawingAI_runs\pii-comparison-2026-11-01\.venv\Scripts\python.exe')
PACKAGES={'PyAudioWPatch':'0.2.12.8','pypdf':'6.1.3','Pillow':'12.0.0'}


def main():
    code='import importlib.metadata as m,json; print(json.dumps({n:m.version(n) for n in '+repr(list(PACKAGES))+'}))'
    check=subprocess.run([str(PYTHON),'-B','-c',code],capture_output=True,text=True,creationflags=0x8000000)
    if check.returncode==0 and json.loads(check.stdout)==PACKAGES:return
    subprocess.run([sys.executable,'-B','-m','pip','--python',str(PYTHON),'install','--no-cache-dir',
        '--disable-pip-version-check',*[f'{name}=={version}' for name,version in PACKAGES.items()]],
        check=True,creationflags=0x8000000)


if __name__=='__main__':main()
