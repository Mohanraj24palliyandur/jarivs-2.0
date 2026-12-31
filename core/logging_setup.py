"""
One-stop logging configuration for J.A.R.V.I.S.

Before this module existed every section used ``logging.getLogger(...)`` but
nothing ever configured a handler, so all ``logger.info``/``logger.warning``
output was silently discarded.  ``configure_logging()`` installs a rotating file
handler plus a console handler exactly once per process.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys

from config.settings import LOG_BACKUP_COUNT, LOG_FILE, LOG_LEVEL, LOG_MAX_BYTES

_CONFIGURED = False

_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)-24s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def configure_logging(level: str | None = None, console: bool = True) -> None:
    """Install file + console handlers on the root logger (idempotent)."""
    global _CONFIGURED
    if _CONFIGURED:
        return

    resolved_level = getattr(logging, (level or LOG_LEVEL).upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(resolved_level)

    formatter = logging.Formatter(_FORMAT, datefmt=_DATE_FORMAT)

    try:
        file_handler = logging.handlers.RotatingFileHandler(
            LOG_FILE,
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except OSError:
        # Logging must never prevent the assistant from starting.
        pass

    if console and sys.stderr is not None:
        console_handler = logging.StreamHandler(sys.stderr)
        console_handler.setFormatter(formatter)
        root.addHandler(console_handler)

    # These libraries are extremely chatty at DEBUG level.
    for noisy in ("urllib3", "faster_whisper", "httpx", "httpcore", "multipart"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    _CONFIGURED = True
    logging.getLogger("JARVIS").debug("Logging configured (level=%s, file=%s)", resolved_level, LOG_FILE)


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger, configuring logging on first use."""
    configure_logging()
    return logging.getLogger(f"JARVIS.{name}" if not name.startswith("JARVIS") else name)
