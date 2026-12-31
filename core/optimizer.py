"""
Housekeeping: audio-cache pruning and SQLite compaction.

Everything is driven by ``config.settings`` so cache limits are configurable and
paths follow the project instead of pointing at one fixed drive.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from config.settings import CACHE_DIR, DB_PATH, TTS_CACHE_MAX_AGE_DAYS, TTS_CACHE_MAX_MB
from core.memory.db import Database

logger = logging.getLogger("JARVIS.Optimizer")


def cleanup_audio_cache(
    max_size_mb: int = TTS_CACHE_MAX_MB,
    max_age_days: int = TTS_CACHE_MAX_AGE_DAYS,
) -> str:
    """Delete stale or surplus synthesised audio files.

    Oldest files are removed first, so the cache converges to the size budget
    instead of being emptied whenever it goes over.
    """
    cache_dir: Path = CACHE_DIR
    if not cache_dir.exists():
        return "Audio cache directory does not exist; nothing to clean."

    try:
        files = sorted(
            (f for f in cache_dir.glob("*.mp3") if f.is_file()),
            key=lambda f: f.stat().st_mtime,
        )
    except OSError as exc:
        return f"Could not inspect the audio cache: {exc}"

    if not files:
        return "Audio cache is already empty."

    now = time.time()
    max_age_seconds = max_age_days * 86400
    budget_bytes = max_size_mb * 1024 * 1024

    total_bytes = sum(f.stat().st_size for f in files)
    deleted = 0
    reclaimed = 0

    for path in files:
        try:
            stat = path.stat()
        except OSError:
            continue

        too_old = (now - stat.st_mtime) > max_age_seconds
        over_budget = total_bytes > budget_bytes
        if not (too_old or over_budget):
            continue

        try:
            path.unlink()
        except OSError as exc:
            logger.warning("Could not delete %s: %s", path.name, exc)
            continue

        deleted += 1
        reclaimed += stat.st_size
        total_bytes -= stat.st_size

    if deleted == 0:
        return f"Audio cache already within limits ({total_bytes / (1024 * 1024):.1f} MB)."

    message = (
        f"Audio cache optimised: removed {deleted} file(s), "
        f"reclaimed {reclaimed / (1024 * 1024):.2f} MB."
    )
    logger.info(message)
    return message


def compact_database(db_path: Path | str = DB_PATH) -> str:
    """Run VACUUM and PRAGMA optimize to reclaim free pages."""
    path = Path(db_path)
    if not path.exists():
        return "Memory database does not exist; nothing to compact."

    try:
        Database(path).vacuum()
        return "Memory database vacuumed and optimised."
    except Exception as exc:  # noqa: BLE001
        logger.error("Database compaction failed: %s", exc)
        return f"Failed to optimise the database: {exc}"


def run_full_optimization() -> str:
    """Run every housekeeping task and return a human-readable summary."""
    return "\n".join((cleanup_audio_cache(), compact_database()))
