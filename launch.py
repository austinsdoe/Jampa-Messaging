"""Start only the isolated laboratory daemon."""

from pathlib import Path
import runpy
import sys
import redact
import os
import lockfile

_original_lock = lockfile.FileLock
lockfile.FileLock = lambda path, *a, **kw: _original_lock(
    os.path.join(os.environ["ROOT_PATH"], "jasmind")
    if path == "/tmp/jasmind"
    else path,
    *a,
    **kw,
)
redact.install()
import crash_inject

crash_inject.enable()
runpy.run_path(str(Path(sys.executable).parent / "jasmind.py"), run_name="__main__")
