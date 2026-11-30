"""Download pinned setup artifacts into caller-owned temporary directories."""
from hashlib import file_digest
import subprocess


def sha256(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def download_verified(url, target, digest):
    print(f'Загрузка {target.name}...', flush=True)
    subprocess.run([
        'curl.exe', '--fail', '--location', '--silent', '--show-error',
        '--proto', '=https', '--proto-redir', '=https',
        '--retry', '2', '--connect-timeout', '20', '--speed-time', '60',
        '--speed-limit', '1024', '--output', str(target), url,
    ], check=True)
    if sha256(target) != digest:
        raise RuntimeError(f'Неверная контрольная сумма файла {target.name}.')


def publish_directory(staged, target):
    """Replace a component on the same volume, with rollback if the rename fails."""
    backup = staged.with_name(staged.name + '.previous')
    if not target.exists():
        staged.rename(target)
        return
    target.rename(backup)
    try:
        staged.rename(target)
    except OSError:
        backup.rename(target)
        raise
