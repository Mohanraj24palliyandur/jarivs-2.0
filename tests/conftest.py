"""Shared pytest fixtures.

The data directory is redirected to a temporary folder *before* ``config`` is
imported, so tests never touch the real memory database or audio cache.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from _tmpdirs import make_temp_dir  # noqa: E402  (needs sys.path above)

# Must happen before any `config.settings` import.
os.environ.setdefault("JARVIS_HOME", str(PROJECT_ROOT))
os.environ.setdefault("JARVIS_DATA_DIR", str(make_temp_dir("jarvis-test-data-")))

import pytest  # noqa: E402

from config.settings import DB_PATH  # noqa: E402
from core.memory.db import Database  # noqa: E402
from core.memory.memory_manager import MemoryManager  # noqa: E402


@pytest.fixture()
def database(tmp_path: Path) -> Database:
    """A fresh, isolated SQLite database."""
    return Database(Path(tmp_path) / "test_memory.db")


@pytest.fixture()
def memory(database: Database) -> MemoryManager:
    return MemoryManager(db=database)


@pytest.fixture(scope="session", autouse=True)
def _report_paths() -> None:
    print(f"\n[conftest] data dir: {DB_PATH.parent}")
