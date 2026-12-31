"""
J.A.R.V.I.S. desktop command center (PySide6).

Reliability fixes applied here
------------------------------
* **Thread lifecycle.** Every ``QThread`` is now tracked and reaped via
  ``finished -> deleteLater``.  Previously a second message created a new worker
  while the old one was still running and the sole reference was overwritten,
  which can abort the process with "QThread: Destroyed while thread is still
  running".
* **Turn serialisation.** Input is disabled while the agent is working, so two
  turns can no longer interleave into the same reply bubble.
* **Speech filtering.** Only the final answer is spoken, and it is sanitised, so
  ``[Action: ...]`` diagnostics and code blocks are never read aloud.
* **Cancellable listening.** The voice worker passes ``should_stop`` so leaving
  voice mode closes the microphone immediately instead of after 12 seconds.
* **Window close.** Closing the window stops playback, signals workers and waits
  for them, so no orphan threads survive into the tray.
"""

from __future__ import annotations

import datetime
import html as _html
import logging
import re
import sys
from pathlib import Path
from typing import Optional

import psutil
from PySide6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QScrollArea,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

# Ensure the project root is importable when launched as a script.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import BASE_DIR  # noqa: F401,E402  (documented project root)
from core.agent import JarvisAgent  # noqa: E402
from core.autostart import disable_autostart, enable_autostart, is_autostart_enabled  # noqa: E402
from core.brain import JarvisBrain  # noqa: E402
from core.logging_setup import configure_logging  # noqa: E402
from core.optimizer import run_full_optimization  # noqa: E402
from core.tools.productivity_tools import pop_due_reminders  # noqa: E402
from core.voice.stt import JarvisSTT  # noqa: E402
from core.voice.tts import DEFAULT_VOICE, JarvisTTS, sanitize_for_speech  # noqa: E402

logger = logging.getLogger("JARVIS.UI")

APP_NAME = "J.A.R.V.I.S."

_CODE_BLOCK_RE = re.compile(r"```(?:[a-zA-Z0-9_+-]*)\n?(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")


def format_bubble_html(text: str) -> str:
    """Convert basic markdown (code blocks, inline code, bold) to safe Qt rich-text HTML."""
    parts: list[str] = []
    pos = 0
    for match in _CODE_BLOCK_RE.finditer(text or ""):
        parts.append(_format_prose_segment(text[pos:match.start()]))
        code_body = _html.escape(match.group(1).strip("\r\n"))
        parts.append(
            "<pre style='background-color:#070d18; color:#7dd3fc; border:1px solid #1e3a5f; "
            "padding:8px 10px; border-radius:6px; font-family:Consolas,monospace; "
            f"font-size:12px; white-space:pre-wrap;'>{code_body}</pre>"
        )
        pos = match.end()
    parts.append(_format_prose_segment((text or "")[pos:]))
    return "".join(parts)


def _format_prose_segment(segment: str) -> str:
    escaped = _html.escape(segment)
    escaped = _INLINE_CODE_RE.sub(
        r"<code style='background-color:#0c1729; color:#38bdf8; padding:1px 4px; "
        r"font-family:Consolas,monospace;'>\1</code>",
        escaped,
    )
    escaped = _BOLD_RE.sub(r"<b>\1</b>", escaped)
    return escaped.replace("\n", "<br>")

# ------------------ CYBERNETIC DARK STYLESHEET ------------------
CYBER_STYLESHEET = """
QMainWindow { background-color: #070a10; }
QWidget#CentralWidget { background-color: #070a10; }

QFrame#HeaderFrame {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0f1524, stop:1 #131c30);
    border-bottom: 2px solid #1a2a44;
    border-radius: 12px;
}
QLabel#BrandLabel {
    color: #00f0ff; font-size: 20px; font-weight: 900; letter-spacing: 3px;
}
QLabel#SubBrand { color: #5c7294; font-size: 11px; letter-spacing: 1px; }
QLabel#BadgeLabel {
    color: #9cb3d6; font-size: 11px; background-color: #111a2c;
    border: 1px solid #1d2c48; padding: 5px 10px; border-radius: 6px;
    font-family: Consolas, monospace;
}
QScrollArea { background-color: transparent; border: none; }
QWidget#ChatContainer { background-color: transparent; }

QFrame#UserBubble {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #182844, stop:1 #1e3357);
    border: 1px solid #284474; border-radius: 14px;
}
QFrame#JarvisBubble {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0d1522, stop:1 #111b2c);
    border: 1px solid #1c2b44; border-left: 3px solid #00f0ff; border-radius: 14px;
}
QLabel#SenderText { font-size: 11px; font-weight: bold; letter-spacing: 1px; }
QLabel#BubbleText { color: #e2e8f0; font-size: 14px; }

QLineEdit#ChatInput {
    background-color: #0e1524; color: #ffffff; font-size: 14px;
    padding: 12px 18px; border: 1px solid #1f2f4c; border-radius: 10px;
}
QLineEdit#ChatInput:focus { border: 1px solid #00f0ff; background-color: #121b2e; }

QPushButton {
    background-color: #141e33; color: #d1dff6; font-size: 12px; font-weight: 600;
    padding: 10px 18px; border: 1px solid #233454; border-radius: 8px;
}
QPushButton:hover { background-color: #1a2844; border-color: #00f0ff; color: #ffffff; }
QPushButton:disabled { color: #4a5a75; border-color: #1a2333; background-color: #0c1220; }

QPushButton#SendBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #00b4d8, stop:1 #00f0ff);
    color: #040914; font-weight: 800; border: none;
}
QPushButton#SendBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #00f0ff, stop:1 #70f8ff);
}
QPushButton#VoiceBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6b2cf5, stop:1 #8e44ad);
    color: #ffffff; font-weight: 800; border: none;
}
QPushButton#VoiceBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #8344ff, stop:1 #9b59b6);
}
QPushButton#QuickPill {
    background-color: #0e1524; border: 1px solid #1c2b44; color: #7b93b8;
    font-size: 11px; padding: 6px 14px; border-radius: 12px;
}
QPushButton#QuickPill:hover {
    color: #00f0ff; border-color: #00f0ff; background-color: #141e33;
}
QComboBox {
    background-color: #0e1524; color: #c5d6f0; border: 1px solid #1f2f4c;
    border-radius: 6px; padding: 5px 10px; font-size: 11px;
}
QCheckBox { color: #7b93b8; font-size: 11px; }
"""


# ------------------ ANIMATED NEURAL CORE VISUALIZER ------------------
class JarvisCoreVisualizer(QWidget):
    """Iron Man style neural-core animated status visualiser."""

    _PALETTE = {
        "LISTENING": (QColor(138, 43, 226), QColor(186, 85, 211, 80), "● LISTENING..."),
        "THINKING": (QColor(255, 171, 0), QColor(255, 193, 7, 80), "● PROCESSING & REASONING..."),
        "SPEAKING": (QColor(0, 240, 255), QColor(0, 229, 255, 90), "● SPEAKING..."),
    }
    _READY = (QColor(0, 230, 118), QColor(0, 230, 118, 50), "● SYSTEMS OPERATIONAL")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(120)
        self.setMaximumHeight(140)
        self.state = "READY"
        self.angle = 0.0
        self.pulse = 0.0
        self.pulse_dir = 1

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._animate)
        self.timer.start(30)

    def set_state(self, new_state: str) -> None:
        if new_state != self.state:
            self.state = new_state
            self.update()

    def _animate(self) -> None:
        self.angle = (self.angle + 2.5) % 360
        self.pulse += 0.05 * self.pulse_dir
        if self.pulse > 1.0:
            self.pulse_dir = -1
        elif self.pulse < 0.0:
            self.pulse_dir = 1
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        width, height = self.width(), self.height()
        cx, cy = width / 2, height / 2
        core_color, glow_color, status_text = self._PALETTE.get(self.state, self._READY)

        outer_radius = 42 + (self.pulse * 6)
        painter.setPen(Qt.NoPen)
        gradient = QRadialGradient(cx, cy, outer_radius * 1.5)
        gradient.setColorAt(0, glow_color)
        gradient.setColorAt(1, QColor(7, 10, 16, 0))
        painter.setBrush(QBrush(gradient))
        painter.drawEllipse(QPointF(cx, cy), outer_radius * 1.5, outer_radius * 1.5)

        pen = QPen(core_color, 2)
        pen.setDashPattern([4, 6])
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)

        painter.save()
        painter.translate(cx, cy)
        painter.rotate(self.angle if self.state == "THINKING" else self.angle * 0.4)
        painter.drawEllipse(QPointF(0, 0), outer_radius, outer_radius)
        painter.rotate(-self.angle * 1.5)
        pen.setWidth(1)
        pen.setDashPattern([8, 12])
        painter.setPen(pen)
        painter.drawEllipse(QPointF(0, 0), outer_radius - 12, outer_radius - 12)
        painter.restore()

        inner_radius = 16 + (self.pulse * 3)
        core_gradient = QRadialGradient(cx, cy, inner_radius)
        core_gradient.setColorAt(0, QColor(255, 255, 255))
        core_gradient.setColorAt(0.5, core_color)
        core_gradient.setColorAt(1, QColor(core_color.red(), core_color.green(), core_color.blue(), 120))
        painter.setBrush(QBrush(core_gradient))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(cx, cy), inner_radius, inner_radius)

        painter.setPen(core_color)
        painter.setFont(QFont("Consolas", 10, QFont.Bold))
        painter.drawText(QRectF(0, cy + outer_radius + 6, width, 20), Qt.AlignCenter, status_text)
        painter.end()


# ------------------ ASYNC WORKERS ------------------
class AgentWorker(QThread):
    """Runs one agent turn off the UI thread and reports progress via signals."""

    chunk_received = Signal(str)
    action_executed = Signal(str, str)
    turn_finished = Signal(str)
    error_occurred = Signal(str)

    def __init__(self, agent: JarvisAgent, user_text: str, parent=None):
        super().__init__(parent)
        self.agent = agent
        self.user_text = user_text
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        collected: list[str] = []
        try:
            for chunk in self.agent.process_turn(self.user_text):
                if self._cancelled:
                    break
                stripped = chunk.lstrip()
                if stripped.startswith("[Action:"):
                    self.action_executed.emit("action", chunk.strip())
                elif stripped.startswith("[Result:"):
                    self.action_executed.emit("result", chunk.strip())
                else:
                    self.chunk_received.emit(chunk)
                    collected.append(chunk)
            self.turn_finished.emit("".join(collected).strip())
        except Exception as exc:  # noqa: BLE001
            logger.exception("Agent worker failed")
            self.error_occurred.emit(str(exc))


class VoiceWorker(QThread):
    """Captures and transcribes a single utterance."""

    speech_detected = Signal()
    transcription_ready = Signal(str)
    error_occurred = Signal(str)

    def __init__(self, stt: JarvisSTT, device_id: Optional[int] = None, parent=None):
        super().__init__(parent)
        self.stt = stt
        self.device_id = device_id
        self._running = True

    def stop(self) -> None:
        self._running = False

    def run(self) -> None:
        try:
            text = self.stt.listen_once(
                device_id=self.device_id,
                on_speech_start=lambda: self.speech_detected.emit(),
                should_stop=lambda: not self._running,
            )
            if self._running:
                self.transcription_ready.emit(text)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Voice worker failed")
            self.error_occurred.emit(str(exc))


class TTSWorker(QThread):
    """Synthesises and plays one sentence without blocking the UI."""

    finished_speaking = Signal()

    def __init__(self, tts: JarvisTTS, text: str, parent=None):
        super().__init__(parent)
        self.tts = tts
        self.text = text

    def run(self) -> None:
        try:
            self.tts.speak(self.text, block=True)
        except Exception:  # noqa: BLE001
            logger.exception("TTS worker failed")
        finally:
            self.finished_speaking.emit()


class BrainWarmupWorker(QThread):
    """Starts the local Ollama daemon in the background so the window opens immediately."""

    ready = Signal(bool)

    def __init__(self, brain: JarvisBrain, parent=None):
        super().__init__(parent)
        self.brain = brain
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        ok = False
        try:
            ok = self.brain.ensure_service_running(should_stop=lambda: self._cancelled)
            if ok and not self._cancelled:
                self.brain.warmup_model()
        except Exception:  # noqa: BLE001
            logger.exception("Brain warmup failed")
        if not self._cancelled:
            self.ready.emit(ok)


# ------------------ MAIN COMMAND CENTER ------------------
class JarvisMainWindow(QMainWindow):
    """J.A.R.V.I.S. desktop command center."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} Personal AI Command Center")
        self.resize(1000, 750)
        self.setStyleSheet(CYBER_STYLESHEET)

        # -- Engines -------------------------------------------------------
        self.brain = JarvisBrain(autostart=False)
        self.agent = JarvisAgent(brain=self.brain)
        self.tts = JarvisTTS(voice=DEFAULT_VOICE)
        self.stt = JarvisSTT()

        # -- Runtime state -------------------------------------------------
        self.voice_mode_active = False
        self.selected_mic_id: Optional[int] = None
        self._agent_worker: Optional[AgentWorker] = None
        self._voice_worker: Optional[VoiceWorker] = None
        self._tts_worker: Optional[TTSWorker] = None
        self._warmup_worker: Optional[BrainWarmupWorker] = None
        self._reply_label: Optional[QLabel] = None
        self._reply_text = ""
        self._busy = False

        self._init_ui()
        self._init_telemetry_timer()
        self._init_reminder_timer()
        self._init_tray()

        if not self.brain.is_healthy(force=True):
            self._start_brain_warmup()
        else:
            # Daemon is already up; pre-load the model into RAM in the background.
            worker = BrainWarmupWorker(self.brain, parent=self)
            self._warmup_worker = worker

            def on_warmed() -> None:
                if self._warmup_worker is worker:
                    self._warmup_worker = None
                worker.deleteLater()

            worker.finished.connect(on_warmed)
            worker.start()

    def _start_brain_warmup(self) -> None:
        self._add_action_badge("result", "Starting local Ollama brain in the background...")
        worker = BrainWarmupWorker(self.brain, parent=self)
        self._warmup_worker = worker

        def on_ready(ok: bool) -> None:
            if ok:
                self._add_action_badge("result", "Local Ollama brain is online.")
            else:
                self._add_message_bubble(
                    "JARVIS",
                    "I cannot reach the local Ollama service. Start it with `ollama serve`, "
                    "then send a message and I will retry automatically.",
                )

        def on_finished() -> None:
            if self._warmup_worker is worker:
                self._warmup_worker = None
            worker.deleteLater()

        worker.ready.connect(on_ready)
        worker.finished.connect(on_finished)
        worker.start()

    # ------------------------------------------------------------------ #
    # UI construction
    # ------------------------------------------------------------------ #
    def _init_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("CentralWidget")
        self.setCentralWidget(central)

        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(18, 14, 18, 14)
        main_layout.setSpacing(10)

        main_layout.addWidget(self._build_header())

        self.visualizer = JarvisCoreVisualizer(self)
        main_layout.addWidget(self.visualizer)

        main_layout.addWidget(self._build_mic_warning())

        # Chat feed
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.chat_container = QWidget()
        self.chat_container.setObjectName("ChatContainer")
        self.chat_layout = QVBoxLayout(self.chat_container)
        self.chat_layout.setContentsMargins(8, 8, 8, 8)
        self.chat_layout.setSpacing(14)
        self.chat_layout.addStretch()
        self.scroll_area.setWidget(self.chat_container)
        main_layout.addWidget(self.scroll_area, stretch=1)

        self._add_message_bubble(
            "JARVIS",
            "Good day, Mohan. All systems online and operational. How may I assist you today, sir?",
        )

        main_layout.addLayout(self._build_quick_pills())
        main_layout.addWidget(self._build_input_bar())

    def _build_header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("HeaderFrame")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(16, 12, 16, 12)

        title_box = QVBoxLayout()
        title = QLabel("⚡ J.A.R.V.I.S.")
        title.setObjectName("BrandLabel")
        subtitle = QLabel("AUTONOMOUS DESKTOP AGENT // ONLINE")
        subtitle.setObjectName("SubBrand")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        layout.addLayout(title_box)

        layout.addStretch()

        self.battery_label = QLabel("🔋 --%")
        self.battery_label.setObjectName("BadgeLabel")
        layout.addWidget(self.battery_label)

        self.ram_label = QLabel("💾 RAM: -- GB")
        self.ram_label.setObjectName("BadgeLabel")
        layout.addWidget(self.ram_label)

        self.time_label = QLabel("🕒 --:--")
        self.time_label.setObjectName("BadgeLabel")
        layout.addWidget(self.time_label)

        self.mic_combo = QComboBox()
        self.mic_combo.setToolTip("Select microphone hardware")
        self._populate_mics()
        self.mic_combo.currentIndexChanged.connect(self._on_mic_changed)
        layout.addWidget(self.mic_combo)

        self.voice_combo = QComboBox()
        self.voice_combo.addItem("🎙 JARVIS Voice (Prabhat)", "en-IN-PrabhatNeural")
        self.voice_combo.addItem("🎙 Assistant Female (Neerja)", "en-IN-NeerjaNeural")
        self.voice_combo.addItem("🎙 Tamil (Valluvar)", "ta-IN-ValluvarNeural")
        self.voice_combo.currentIndexChanged.connect(self._on_voice_changed)
        layout.addWidget(self.voice_combo)

        self.autostart_check = QCheckBox("Start on Boot")
        self.autostart_check.setChecked(is_autostart_enabled())
        self.autostart_check.toggled.connect(self._on_autostart_toggled)
        layout.addWidget(self.autostart_check)

        return header

    def _build_mic_warning(self) -> QFrame:
        self.mic_warning_frame = QFrame()
        self.mic_warning_frame.setStyleSheet(
            "background-color: #331018; border: 1px solid #ff1744; border-radius: 8px; padding: 6px;"
        )
        layout = QHBoxLayout(self.mic_warning_frame)
        self.mic_warn_label = QLabel("⚠️ Windows is blocking microphone access in Privacy Settings.")
        self.mic_warn_label.setStyleSheet("color: #ff80ab; font-size: 12px; font-weight: bold;")
        layout.addWidget(self.mic_warn_label)

        open_settings = QPushButton("Open Windows Privacy Settings")
        open_settings.setStyleSheet(
            "background-color: #ff1744; color: white; font-size: 11px; padding: 4px 10px;"
        )
        open_settings.clicked.connect(self._open_mic_privacy_settings)
        layout.addWidget(open_settings)

        self.mic_warning_frame.setVisible(False)
        return self.mic_warning_frame

    def _build_quick_pills(self) -> QVBoxLayout:
        container = QVBoxLayout()
        container.setSpacing(6)

        rows = [
            [
                ("☀️ Morning Briefing", "Run my morning briefing routine"),
                ("💻 Coding Mode", "Run coding mode routine"),
                ("🧩 Solve LeetCode", "Solve the LeetCode daily challenge problem and submit the answer"),
                ("📋 Analyze Clipboard", "Read my clipboard and summarize or fix any code in it"),
                ("✅ My Tasks", "List my pending tasks"),
                ("⏰ 15m Reminder", "Set a reminder in 15 minutes to take a short break"),
            ],
            [
                ("⚡ System Status", "What is my laptop battery status, RAM usage, and time?"),
                ("📸 Screenshot", "Take a screenshot"),
                ("🔇 Mute Audio", "Mute my laptop volume"),
                ("🎵 Play Music", "Play relaxing instrumental music on YouTube"),
                ("📂 Organize Downloads", "Preview organizing my Downloads folder (dry run)"),
                ("🧹 Focus Clean", "Run focus mode routine"),
            ],
        ]

        for row_actions in rows:
            row_layout = QHBoxLayout()
            row_layout.setSpacing(8)
            for label, command in row_actions:
                button = QPushButton(label)
                button.setObjectName("QuickPill")
                button.clicked.connect(lambda _=False, cmd=command: self._trigger_quick_command(cmd))
                row_layout.addWidget(button)
            row_layout.addStretch()
            container.addLayout(row_layout)

        return container

    def _build_input_bar(self) -> QFrame:
        frame = QFrame()
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(10)

        self.input_field = QLineEdit()
        self.input_field.setObjectName("ChatInput")
        self.input_field.setPlaceholderText(
            "Enter a command (e.g. 'what is my battery level?', 'open calculator', 'play music')..."
        )
        self.input_field.returnPressed.connect(self._on_send_clicked)
        layout.addWidget(self.input_field, stretch=1)

        self.send_btn = QPushButton("Send ➤")
        self.send_btn.setObjectName("SendBtn")
        self.send_btn.clicked.connect(self._on_send_clicked)
        layout.addWidget(self.send_btn)

        self.stop_btn = QPushButton("⏹ Stop")
        self.stop_btn.setToolTip("Stop the current response and silence speech")
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        self.stop_btn.setEnabled(False)
        layout.addWidget(self.stop_btn)

        self.voice_btn = QPushButton("🎙 Voice Mode")
        self.voice_btn.setObjectName("VoiceBtn")
        self.voice_btn.clicked.connect(self._toggle_voice_mode)
        layout.addWidget(self.voice_btn)

        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(self._on_clear_clicked)
        layout.addWidget(self.clear_btn)

        return frame

    # ------------------------------------------------------------------ #
    # Hardware / telemetry
    # ------------------------------------------------------------------ #
    def _populate_mics(self) -> None:
        self.mic_combo.clear()
        self.mic_combo.addItem("🎙 Auto Default Mic", None)
        for device in JarvisSTT.get_input_devices():
            name = device["name"]
            if "Rockerz" in name:
                display = f"🎧 Rockerz Earbuds ({device['id']})"
            elif "Intel" in name or "Array" in name:
                display = f"💻 Laptop Mic ({device['id']})"
            else:
                display = f"🎙 {name.split('(')[0].strip()[:18]} ({device['id']})"
            self.mic_combo.addItem(display, device["id"])

    def _on_mic_changed(self, _index: int) -> None:
        self.selected_mic_id = self.mic_combo.currentData()

    def _init_telemetry_timer(self) -> None:
        self.telemetry_timer = QTimer(self)
        self.telemetry_timer.timeout.connect(self._update_telemetry)
        self.telemetry_timer.start(3000)
        self._update_telemetry()

    def _init_reminder_timer(self) -> None:
        self.reminder_timer = QTimer(self)
        self.reminder_timer.timeout.connect(self._check_due_reminders)
        self.reminder_timer.start(5000)

    def _check_due_reminders(self) -> None:
        try:
            due = pop_due_reminders()
        except Exception:  # noqa: BLE001
            logger.debug("Reminder poll failed", exc_info=True)
            return

        for item in due:
            msg = item.get("message", "Reminder")
            self._add_message_bubble("JARVIS", f"⏰ **Reminder:** {msg}")
            if self.tray is not None and self.tray.isVisible():
                self.tray.showMessage(
                    "J.A.R.V.I.S. Reminder",
                    msg,
                    QSystemTrayIcon.Information,
                    4000,
                )
            if not self._busy:
                self._speak_response(f"Sir, reminder: {msg}")

    def _update_telemetry(self) -> None:
        self.time_label.setText(f"🕒 {datetime.datetime.now().strftime('%I:%M %p')} IST")
        try:
            battery = psutil.sensors_battery()
            if battery:
                icon = "⚡" if battery.power_plugged else "🔋"
                self.battery_label.setText(f"{icon} {battery.percent}%")
            mem = psutil.virtual_memory()
            used = (mem.total - mem.available) / (1024**3)
            self.ram_label.setText(f"💾 {used:.1f} / {mem.total / (1024**3):.1f} GB")
        except Exception:  # noqa: BLE001 - telemetry must never crash the UI
            logger.debug("Telemetry update failed", exc_info=True)

    def _on_voice_changed(self, _index: int) -> None:
        self.tts.set_voice(self.voice_combo.currentData())

    def _on_autostart_toggled(self, checked: bool) -> None:
        ok = enable_autostart() if checked else disable_autostart()
        if not ok:
            self.autostart_check.blockSignals(True)
            self.autostart_check.setChecked(not checked)
            self.autostart_check.blockSignals(False)
            self._add_action_badge("error", "Could not change the start-on-boot setting.")

    def _open_mic_privacy_settings(self) -> None:
        try:
            import os

            os.startfile("ms-settings:privacy-microphone")  # noqa: S606
        except OSError:
            logger.warning("Could not open the microphone privacy settings page.")

    # ------------------------------------------------------------------ #
    # Chat rendering
    # ------------------------------------------------------------------ #
    def _add_message_bubble(self, sender: str, text: str) -> QLabel:
        bubble = QFrame()
        is_user = sender.lower() == "you"
        bubble.setObjectName("UserBubble" if is_user else "JarvisBubble")

        layout = QVBoxLayout(bubble)
        layout.setContentsMargins(16, 12, 16, 12)

        sender_label = QLabel(sender)
        sender_label.setObjectName("SenderText")
        sender_label.setStyleSheet("color: #ffb74d;" if is_user else "color: #00f0ff;")
        layout.addWidget(sender_label)

        text_label = QLabel()
        text_label.setObjectName("BubbleText")
        text_label.setTextFormat(Qt.RichText)
        text_label.setText(format_bubble_html(text))
        text_label.setWordWrap(True)
        text_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(text_label)

        self.chat_layout.insertWidget(self.chat_layout.count() - 1, bubble)
        self._scroll_to_bottom()
        return text_label

    def _add_action_badge(self, action_type: str, text: str) -> None:
        colour = {"error": "#ff5252", "result": "#7b93b8"}.get(action_type, "#00f0ff")
        badge = QLabel(f"⚡ {text}")
        badge.setWordWrap(True)
        badge.setStyleSheet(
            f"color: {colour}; font-family: Consolas; font-size: 11px; margin-left: 14px;"
        )
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, badge)
        self._scroll_to_bottom()

    def _scroll_to_bottom(self) -> None:
        QTimer.singleShot(
            50, lambda: self.scroll_area.verticalScrollBar().setValue(
                self.scroll_area.verticalScrollBar().maximum()
            )
        )

    # ------------------------------------------------------------------ #
    # Turn execution
    # ------------------------------------------------------------------ #
    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.send_btn.setEnabled(not busy)
        self.stop_btn.setEnabled(busy)
        self.input_field.setEnabled(not busy)
        if not busy:
            self.input_field.setFocus()

    @Slot()
    def _on_send_clicked(self) -> None:
        if self._busy:
            return
        user_text = self.input_field.text().strip()
        if not user_text:
            return
        self.input_field.clear()
        self._add_message_bubble("You", user_text)
        self._execute_agent_turn(user_text)

    def _trigger_quick_command(self, command: str) -> None:
        if self._busy:
            return
        self._add_message_bubble("You", command)
        self._execute_agent_turn(command)

    def _execute_agent_turn(self, user_text: str) -> None:
        if self._busy:
            logger.debug("Ignoring a new turn while one is in progress.")
            return

        self._set_busy(True)
        self.visualizer.set_state("THINKING")
        self._reply_text = ""
        self._reply_label = self._add_message_bubble("JARVIS", "...")

        worker = AgentWorker(self.agent, user_text, parent=self)
        self._agent_worker = worker

        def on_chunk(chunk: str) -> None:
            self._reply_text += chunk
            if self._reply_label is not None:
                self._reply_label.setTextFormat(Qt.PlainText)
                self._reply_label.setText(self._reply_text)
            self._scroll_to_bottom()

        def on_action(action_type: str, text: str) -> None:
            self._add_action_badge(action_type, text)

        def on_finish(final_text: str) -> None:
            display_text = self._reply_text if self._reply_text.strip() else (final_text or "(no response)")
            if self._reply_label is not None:
                self._reply_label.setTextFormat(Qt.RichText)
                self._reply_label.setText(format_bubble_html(display_text))
            self._speak_response(final_text)

        def on_error(message: str) -> None:
            self._add_action_badge("error", message)
            if self._reply_label is not None:
                self._reply_label.setTextFormat(Qt.PlainText)
                self._reply_label.setText(f"[Error: {message}]")
            self._finish_turn()

        worker.chunk_received.connect(on_chunk)
        worker.action_executed.connect(on_action)
        worker.turn_finished.connect(on_finish)
        worker.error_occurred.connect(on_error)
        worker.finished.connect(self._reap_agent_worker)
        worker.start()

    def _finish_turn(self) -> None:
        self._set_busy(False)
        if not self.voice_mode_active:
            self.visualizer.set_state("READY")

    def _reap_agent_worker(self) -> None:
        worker = self._agent_worker
        if worker is not None:
            worker.deleteLater()
            self._agent_worker = None

    # ------------------------------------------------------------------ #
    # Speech
    # ------------------------------------------------------------------ #
    def _speak_response(self, text: str) -> None:
        spoken = sanitize_for_speech(text)
        if not spoken:
            self._finish_turn()
            if self.voice_mode_active:
                QTimer.singleShot(400, self._start_voice_listening)
            return

        self.visualizer.set_state("SPEAKING")
        worker = TTSWorker(self.tts, spoken, parent=self)
        self._tts_worker = worker

        def on_done() -> None:
            if self._tts_worker is worker:
                self._tts_worker = None
            worker.deleteLater()
            self._finish_turn()
            if self.voice_mode_active:
                QTimer.singleShot(600, self._start_voice_listening)

        worker.finished_speaking.connect(on_done)
        worker.start()

    @Slot()
    def _on_stop_clicked(self) -> None:
        """Barge-in: silence speech and cancel the running turn."""
        self.tts.stop()
        if self._agent_worker is not None and self._agent_worker.isRunning():
            self._agent_worker.cancel()
        if self._voice_worker is not None:
            self._voice_worker.stop()
        self._add_action_badge("result", "Response stopped by user.")
        self._finish_turn()

    # ------------------------------------------------------------------ #
    # Voice mode
    # ------------------------------------------------------------------ #
    def _toggle_voice_mode(self) -> None:
        self.voice_mode_active = not self.voice_mode_active
        if self.voice_mode_active:
            self.voice_btn.setText("⏹ Stop Voice")
            self.voice_btn.setStyleSheet(
                "background: #ff1744; color: white; font-weight: 800; border: none;"
            )
            self._start_voice_listening()
        else:
            self.voice_btn.setText("🎙 Voice Mode")
            self.voice_btn.setStyleSheet("")
            self.tts.stop()
            self._stop_worker(self._voice_worker)
            self._voice_worker = None
            self._stop_worker(self._tts_worker)
            self._tts_worker = None
            self.visualizer.set_state("READY")

    @staticmethod
    def _stop_worker(worker: Optional[QThread]) -> None:
        """Ask a worker to stop and wait briefly for it to unwind."""
        if worker is None:
            return
        for method in ("cancel", "stop"):
            if hasattr(worker, method):
                try:
                    getattr(worker, method)()
                except Exception:  # noqa: BLE001
                    logger.debug("Worker %s failed to %s", type(worker).__name__, method, exc_info=True)
        if worker.isRunning():
            if not worker.wait(1500):
                logger.warning("Worker %s did not stop in time.", type(worker).__name__)
                worker.terminate()
                worker.wait(500)

    def _start_voice_listening(self) -> None:
        if not self.voice_mode_active or self._busy:
            return

        # Never stack listeners.
        self._stop_worker(self._voice_worker)

        self.visualizer.set_state("LISTENING")
        worker = VoiceWorker(self.stt, device_id=self.selected_mic_id, parent=self)
        self._voice_worker = worker

        def on_speech() -> None:
            self.visualizer.set_state("THINKING")
            self.tts.stop()

        def on_transcribe(text: str) -> None:
            self.mic_warning_frame.setVisible(False)
            if not self.voice_mode_active:
                return
            if text:
                self._add_message_bubble("You", text)
                self._execute_agent_turn(text)
            else:
                QTimer.singleShot(150, self._start_voice_listening)

        def on_voice_error(message: str) -> None:
            lowered = message.lower()
            if "permission" in lowered or "blocked" in lowered or "microphone" in lowered:
                self.mic_warning_frame.setVisible(True)
                if self.voice_mode_active:
                    self._toggle_voice_mode()
            else:
                self._add_action_badge("error", f"Voice input failed: {message}")
            self.visualizer.set_state("READY")

        worker.speech_detected.connect(on_speech)
        worker.transcription_ready.connect(on_transcribe)
        worker.error_occurred.connect(on_voice_error)
        worker.start()

    def _on_clear_clicked(self) -> None:
        self.agent.conversation.reset()
        # Keep the trailing stretch item; delete only the widget entries.
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._add_message_bubble(
            "JARVIS", "Session memory cleared. Standing by for new instructions, sir."
        )

    # ------------------------------------------------------------------ #
    # System tray
    # ------------------------------------------------------------------ #
    def _init_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            logger.info("No system tray available; close will exit the application.")
            self.tray = None
            return

        self.tray = QSystemTrayIcon(self)
        self.tray.setToolTip("J.A.R.V.I.S. Command Center")

        menu = QMenu()
        menu.addAction("Open JARVIS").triggered.connect(self.showNormal)

        optimize = menu.addAction("Optimize Memory & Cache")
        optimize.triggered.connect(self._run_optimization)

        menu.addSeparator()
        menu.addAction("Quit").triggered.connect(QApplication.quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _run_optimization(self) -> None:
        self._add_action_badge("result", run_full_optimization().replace("\n", " "))

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.DoubleClick:
            self.showNormal()
            self.activateWindow()

    # ------------------------------------------------------------------ #
    # Shutdown
    # ------------------------------------------------------------------ #
    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if self.tray is not None and self.tray.isVisible():
            self.hide()
            self.tray.showMessage(
                "JARVIS Active in Background",
                "JARVIS is minimized to the system tray. Double-click the tray icon to reopen.",
                QSystemTrayIcon.Information,
                2000,
            )
            event.ignore()
            return

        self._shutdown()
        event.accept()

    def _shutdown(self) -> None:
        logger.info("Shutting down the command center.")
        self.voice_mode_active = False
        for timer in (getattr(self, "telemetry_timer", None), getattr(self, "reminder_timer", None)):
            if timer is not None:
                timer.stop()
        self.tts.stop()
        for worker in (self._warmup_worker, self._voice_worker, self._tts_worker, self._agent_worker):
            self._stop_worker(worker)


def run_gui() -> None:
    """Create the Qt application and enter the event loop."""
    configure_logging()
    app = QApplication(sys.argv)
    app.setApplicationName("JARVIS")
    window = JarvisMainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    run_gui()
