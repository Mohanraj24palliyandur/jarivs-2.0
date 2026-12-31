"""
File tools with a path guard.

JARVIS can be driven by a small local model, so a hallucinated path must not be
allowed to touch the operating system.  Every operation resolves the target and
checks it against ``ALLOWED_FILE_ROOTS`` (empty = unrestricted) and against
``PROTECTED_WRITE_PREFIXES`` for writes.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from config.settings import ALLOWED_FILE_ROOTS, PROTECTED_WRITE_PREFIXES

logger = logging.getLogger("JARVIS.FileTools")

MAX_READ_CHARS = 4000
MAX_LIST_ENTRIES = 40


class PathNotAllowed(PermissionError):
    """Raised when a path falls outside the configured sandbox roots."""


def _expand(raw: str) -> Path:
    return Path(os.path.expandvars(raw.strip().strip('"').strip("'"))).expanduser()


def _check_readable(path: Path) -> None:
    if ALLOWED_FILE_ROOTS and not any(
        path == root or root in path.parents or path.is_relative_to(root)
        for root in ALLOWED_FILE_ROOTS
    ):
        raise PathNotAllowed(
            f"Access to '{path}' is outside the allowed roots: "
            + ", ".join(str(r) for r in ALLOWED_FILE_ROOTS)
        )


def _check_writable(path: Path) -> None:
    _check_readable(path)
    resolved = str(path).lower()
    for prefix in PROTECTED_WRITE_PREFIXES:
        if resolved.startswith(prefix.lower()):
            raise PathNotAllowed(f"Refusing to write inside the protected location '{prefix}'.")


def read_file(file_path: str, max_chars: int = MAX_READ_CHARS) -> str:
    """Read the contents of a text file from disk."""
    if not file_path or not file_path.strip():
        return "No file path was provided."

    try:
        path = _expand(file_path).resolve()
        _check_readable(path)
    except PathNotAllowed as exc:
        return str(exc)
    except (OSError, ValueError) as exc:
        return f"Invalid path '{file_path}': {exc}"

    if not path.exists():
        return f"File does not exist: {file_path}"
    if path.is_dir():
        return f"Path is a directory, not a file: {file_path}"

    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"Error reading file '{file_path}': {exc}"

    if len(content) > max_chars:
        return content[:max_chars] + f"\n... [Truncated: showing first {max_chars} characters]"
    return content


def write_file(file_path: str, content: str = "") -> str:
    """Create or overwrite a file with the given text."""
    if not file_path or not file_path.strip():
        return "No file path was provided."

    try:
        path = _expand(file_path).resolve()
        _check_writable(path)
    except PathNotAllowed as exc:
        return str(exc)
    except (OSError, ValueError) as exc:
        return f"Invalid path '{file_path}': {exc}"

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content or "", encoding="utf-8")
        return f"Successfully written to: {file_path} ({len(content or '')} characters)"
    except OSError as exc:
        return f"Error writing to file '{file_path}': {exc}"


def append_file(file_path: str, content: str = "") -> str:
    """Append text to a file, creating it when missing."""
    if not file_path or not file_path.strip():
        return "No file path was provided."

    try:
        path = _expand(file_path).resolve()
        _check_writable(path)
    except PathNotAllowed as exc:
        return str(exc)
    except (OSError, ValueError) as exc:
        return f"Invalid path '{file_path}': {exc}"

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(content or "")
        return f"Appended {len(content or '')} characters to: {file_path}"
    except OSError as exc:
        return f"Error appending to file '{file_path}': {exc}"


def list_directory(directory_path: str = ".") -> str:
    """List files and folders inside a directory."""
    try:
        path = _expand(directory_path or ".").resolve()
        _check_readable(path)
    except PathNotAllowed as exc:
        return str(exc)
    except (OSError, ValueError) as exc:
        return f"Invalid path '{directory_path}': {exc}"

    if not path.exists():
        return f"Directory does not exist: {directory_path}"
    if not path.is_dir():
        return f"Path is not a directory: {directory_path}"

    try:
        directories = sorted(f"[DIR]  {item.name}" for item in path.iterdir() if item.is_dir())
        files = []
        for item in path.iterdir():
            if item.is_file():
                try:
                    files.append(f"[FILE] {item.name} ({item.stat().st_size} bytes)")
                except OSError:
                    files.append(f"[FILE] {item.name}")
        entries = directories + sorted(files)
        if not entries:
            return "Directory is empty."
        if len(entries) > MAX_LIST_ENTRIES:
            entries = entries[:MAX_LIST_ENTRIES] + [f"... and {len(entries) - MAX_LIST_ENTRIES} more"]
        return "\n".join(entries)
    except OSError as exc:
        return f"Error listing directory '{directory_path}': {exc}"
