"""Shared paths for the Windows launcher, local workers and setup tools."""
import os
from pathlib import Path


def runs_root():
    configured = os.environ.get('TRANSCRIBE_RUNS_ROOT')
    if configured:
        return Path(configured).expanduser().resolve()
    legacy = Path(r'D:\DrawingAI_runs')
    if legacy.is_dir():
        return legacy
    local = os.environ.get('LOCALAPPDATA')
    return (Path(local) if local else Path.home() / 'AppData' / 'Local') / 'Transcription'


RUNS = runs_root()
HOME = RUNS / 'transcriber-app-2026-11-01'
ASR_HOME = RUNS / 'gigaam-2026-11-02'
PII_HOME = RUNS / 'pii-comparison-2026-11-01'
DIARIZATION_HOME = RUNS / 'diarization-2026-11-01'
ENGLISH_HOME = RUNS / 'transcriber-english-2026-11-13'
YOUTUBE_HOME = RUNS / 'youtube-transcriber-2026-11-02'
WORKER_PYTHON = PII_HOME / '.venv' / 'Scripts' / 'python.exe'
