"""
J.A.R.V.I.S. entry point.

Usage
-----
    python main.py                # interactive launcher menu
    python main.py --gui          # desktop command center (default app)
    python main.py --voice        # hands-free terminal voice loop
    python main.py --text         # fast terminal chat
    python main.py --doctor       # environment self-check
    python main.py --version
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

# Make the project root importable regardless of the current directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from config.settings import DEFAULT_MODEL, DEFAULT_VOICE  # noqa: E402
from core.logging_setup import configure_logging  # noqa: E402

__version__ = "2.0.0"

logger = logging.getLogger("JARVIS.Main")

BANNER = """
============================================================
   J.A.R.V.I.S.  -  Autonomous Personal AI Agent
   Local brain | Voice | Memory | Desktop control
============================================================"""


def launch_gui() -> None:
    """Start the PySide6 desktop command center."""
    logger.info("Launching the desktop command center.")
    from ui.app import run_gui

    run_gui()


def run_text_mode(brain) -> None:
    """Interactive terminal chat with tool support."""
    from core.agent import JarvisAgent

    agent = JarvisAgent(brain=brain)
    print("\n--- AGENT TEXT MODE ---")
    print("[*] Tools: web search, apps, system status, files, LeetCode, optimisation")
    print("[*] Commands: 'exit' to quit, 'clear' to reset the session\n")

    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit"):
            break
        if user_input.lower() == "clear":
            agent.conversation.reset()
            print("[*] Session memory cleared.")
            continue

        print("JARVIS: ", end="", flush=True)
        try:
            for chunk in agent.process_turn(user_input):
                print(chunk, end="", flush=True)
        except KeyboardInterrupt:
            print("\n[*] Turn cancelled.")
            continue
        print()


def run_voice_mode(brain) -> None:
    """Continuous hands-free voice conversation."""
    from core.voice.pipeline import VoicePipeline

    print("\n--- AGENT VOICE MODE ---")
    print(f"[*] Voice: {DEFAULT_VOICE}")
    print("[*] Loading Whisper and the audio pipeline...")

    pipeline = VoicePipeline(voice=DEFAULT_VOICE, brain=brain)
    pipeline.run_voice_loop()


def _announce_brain(brain) -> None:
    print("[*] Checking the local AI brain (Ollama)...", end=" ", flush=True)
    if brain.is_healthy():
        print("[CONNECTED]")
        models = brain.get_installed_models()
        print(f"[*] Installed models: {', '.join(models) if models else 'none'}")
    else:
        print("[OFFLINE]")
        print("[!] Start it with 'ollama serve', or run 'python main.py --doctor'.")


def interactive_menu(brain) -> None:
    """Present the original numbered launcher."""
    while True:
        print("\nChoose an interface:")
        print("  1. Desktop app  (PySide6 command center)")
        print("  2. Voice mode   (hands-free terminal)")
        print("  3. Text mode    (terminal chat)")
        print("  4. Diagnostics  (environment self-check)")
        print("  5. Exit")

        try:
            choice = input("\nSelect an option (1-5): ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return

        if choice == "1":
            launch_gui()
            return
        if choice == "2":
            run_voice_mode(brain)
        elif choice == "3":
            run_text_mode(brain)
        elif choice == "4":
            from core.doctor import run_doctor

            run_doctor()
        elif choice in ("5", "exit", "quit"):
            print("JARVIS: Shutting down. Have a wonderful day, Mohan.")
            return
        else:
            print("Invalid choice; please select 1-5.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jarvis",
        description="J.A.R.V.I.S. – local personal AI desktop agent.",
    )
    parser.add_argument("--gui", action="store_true", help="launch the desktop command center")
    parser.add_argument("--voice", action="store_true", help="run the terminal voice loop")
    parser.add_argument("--text", action="store_true", help="run the terminal text chat")
    parser.add_argument("--doctor", action="store_true", help="run the environment self-check")
    parser.add_argument("--log-level", default=None, help="DEBUG, INFO, WARNING, ERROR")
    parser.add_argument("--version", action="version", version=f"J.A.R.V.I.S. {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(args.log_level)

    if args.doctor:
        from core.doctor import run_doctor

        return run_doctor()

    print(BANNER)
    print(f"          version {__version__} | model: {DEFAULT_MODEL}")

    from core.brain import JarvisBrain

    if args.gui:
        launch_gui()
        return 0
    if args.voice or args.text:
        brain = JarvisBrain()
        _announce_brain(brain)
        (run_voice_mode if args.voice else run_text_mode)(brain)
        return 0

    brain = JarvisBrain()
    _announce_brain(brain)
    interactive_menu(brain)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
