"""Keep optional dependencies available to older launcher environments."""
import sys

from runtime_paths import PII_HOME


def optional_dependencies():
    directory = PII_HOME / '.venv/Lib/site-packages'
    if str(directory) not in sys.path:sys.path.append(str(directory))
