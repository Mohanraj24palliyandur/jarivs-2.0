"""
DEPRECATED entry point.

This file used to be the standalone Tkinter + Vosk prototype.  It has been
replaced by the PySide6 command center and is kept only so old shortcuts keep
working.

The original is preserved at ``legacy/jarvis_app.py`` for reference.

Run instead:
    python main.py --gui
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

MESSAGE = """
[!] jarvis_app.py is deprecated.

    It was the original Tkinter + Vosk prototype and is no longer maintained.
    Launching the current desktop command center instead.

    The original prototype is preserved at legacy/jarvis_app.py
"""


def main() -> int:
    print(MESSAGE)
    try:
        from ui.app import run_gui
    except ImportError as exc:  # pragma: no cover - environment issue
        print(f"[!] Could not start the GUI: {exc}", file=sys.stderr)
        print("    Install the dependencies with: pip install -r requirements.txt", file=sys.stderr)
        return 1

    run_gui()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
