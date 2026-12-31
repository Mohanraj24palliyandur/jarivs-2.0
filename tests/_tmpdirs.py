"""
Helpers for isolated temporary directories.

``tempfile.mkdtemp`` requests mode ``0o700``, and on Windows that produces a
directory whose ACL can deny writes to the creating process under some
sandboxed/roaming-profile setups.  Plain ``mkdir()`` does not.  Everything here
therefore creates directories with ``Path.mkdir()`` and unique names.
"""

from __future__ import annotations

import itertools
import os
import shutil
import tempfile
from pathlib import Path

_TMP_ROOT = Path(os.environ.get("JARVIS_TEST_TMP") or tempfile.gettempdir())
_counter = itertools.count()


def make_temp_dir(prefix: str = "jarvis-case-") -> Path:
    """Create and return a fresh writable directory under the temp root."""
    _TMP_ROOT.mkdir(parents=True, exist_ok=True)
    for _ in range(200):
        candidate = _TMP_ROOT / f"{prefix}{os.getpid()}-{next(_counter)}"
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError(f"Could not create a temporary directory under {_TMP_ROOT}")


def cleanup(path: Path) -> None:
    """Remove a temporary directory, ignoring failures."""
    shutil.rmtree(path, ignore_errors=True)
