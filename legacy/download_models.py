"""
LEGACY - openWakeWord model downloader.

This was meant to support a wake-word ("Hey Jarvis") feature that was never
implemented.  Nothing in the application imports openwakeword today, so this
script is kept only for reference.

If you decide to add wake-word detection, install `openwakeword` first and then
run this script again.
"""

import openwakeword

print("Downloading openWakeWord models...")
openwakeword.utils.download_models()
print("Done.")
