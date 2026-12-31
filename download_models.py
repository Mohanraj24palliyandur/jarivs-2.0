"""
DEPRECATED - openWakeWord model downloader.

JARVIS does not currently implement wake-word detection, so there is nothing to
download.  The original script is preserved at ``legacy/download_models.py``.

To add wake words later:
    pip install openwakeword
    python legacy/download_models.py

Run the assistant with:
    python main.py --gui
"""

from __future__ import annotations

import sys


def main() -> int:
    print("This script is no longer used: JARVIS has no wake-word feature.")
    print("The original is preserved at legacy/download_models.py")
    print("Start the assistant with:  python main.py --gui")
    return 0


if __name__ == "__main__":
    sys.exit(main())
