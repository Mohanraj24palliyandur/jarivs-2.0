"""Throw-away GUI check: build the window offscreen and shut it down."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ui.app import JarvisMainWindow

app = QApplication(sys.argv)
window = JarvisMainWindow()
window.show()

print("window title :", window.windowTitle())
print("chat widgets :", window.chat_layout.count())
print("tool buttons :", len(window.findChildren(type(window.send_btn))))
print("mic choices  :", window.mic_combo.count())
print("voice choices:", window.voice_combo.count())

# Exercise the pure UI paths that do not need a model.
window._add_message_bubble("You", "synthetic user bubble")
window._add_action_badge("result", "synthetic action badge")
window._update_telemetry()
print("after bubbles:", window.chat_layout.count())
print("telemetry    :", window.battery_label.text(), "|", window.ram_label.text(), "|", window.time_label.text())

window._on_clear_clicked()
print("after clear  :", window.chat_layout.count())

# Let the event loop spin briefly, then tear down cleanly.
QTimer.singleShot(300, window._shutdown)
QTimer.singleShot(600, app.quit)
app.exec()
print("GUI smoke test finished cleanly.")
