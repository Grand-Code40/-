"""Wait until the parent assigns our Windows Job before starting any worker."""
import json
import subprocess
import sys

if __name__ == '__main__':
    line = sys.stdin.readline()
    if not line:
        raise SystemExit(130)
    command = json.loads(line)
    raise SystemExit(subprocess.run(command, stdin=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW).returncode)
