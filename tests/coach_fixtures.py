"""Test scratch space must never silently fall back from D: to the repository."""
import os
from pathlib import Path
import tempfile


def scratch():
    root=Path(os.environ['TEMP'])
    if os.name=='nt' and root.drive.upper()!='D:':
        raise RuntimeError('Укажите TEMP/TMP на каталог задачи на D: перед тестами.')
    return tempfile.TemporaryDirectory(dir=root,prefix='coach-test-')
