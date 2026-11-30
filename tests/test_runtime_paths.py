import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import runtime_paths


class RuntimePathsTests(unittest.TestCase):
    def test_installs_under_local_app_data_without_the_legacy_directory(self):
        local = Path.cwd() / 'Local AppData'
        with (
            patch.dict(os.environ, {'LOCALAPPDATA': str(local)}, clear=True),
            patch.object(Path, 'is_dir', return_value=False),
        ):
            self.assertEqual(runtime_paths.runs_root(), local / 'Transcription')

    def test_installed_modules_share_the_configured_root(self):
        with tempfile.TemporaryDirectory(prefix='transcriber-install-') as scratch:
            root = Path(scratch) / 'Portable install with spaces'
            code = '''
from pathlib import Path
import sys
from pipeline import HOME, RUNS, Settings
from gigaam_asr import DEFAULT_HOME as asr_home
from diarization import DEFAULT_HOME as diarization_home
from google_auth import GoogleAuth
from recorder import HOME as recorder_home
from youtube_input import DownloadSettings

root = Path(sys.argv[1])
assert RUNS == root, RUNS
assert HOME == recorder_home == root / 'transcriber-app-2026-11-01'
assert asr_home == Settings().asr_home == root / 'gigaam-2026-11-02'
assert diarization_home == Settings().diarization_home
assert DownloadSettings().runtime.is_relative_to(root)
assert DownloadSettings().python.is_relative_to(root)
assert GoogleAuth().path.is_relative_to(HOME)
'''
            env = dict(os.environ, TRANSCRIBE_RUNS_ROOT=str(root))
            subprocess.run([sys.executable, '-B', '-c', code, str(root)],
                           check=True, env=env)
