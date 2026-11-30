"""Light GUI uses only optional packages already installed on D:."""
from pathlib import Path
import sys


def optional_dependencies():
    directory=Path(r'D:\DrawingAI_runs\pii-comparison-2026-11-01\.venv\Lib\site-packages')
    if str(directory) not in sys.path:sys.path.append(str(directory))
