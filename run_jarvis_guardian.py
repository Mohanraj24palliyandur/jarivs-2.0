import sys
import os
import time
import subprocess
import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "data" / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
CRASH_LOG = LOG_DIR / "guardian_crash.log"


def log_event(message: str):
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(CRASH_LOG, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] {message}\n")
    print(f"[{timestamp}] {message}")


def run_guardian():
    python_exe = sys.executable
    app_script = str(BASE_DIR / "ui" / "app.py")

    log_event("JARVIS Guardian started. Monitoring desktop application...")

    consecutive_crashes = 0
    max_crashes = 5

    while consecutive_crashes < max_crashes:
        log_event("Launching JARVIS Command Center...")
        start_time = time.time()

        try:
            # -B avoids writing __pycache__ next to the app; cwd keeps relative
            # paths (data/, logs/) anchored to the project root.
            process = subprocess.Popen(
                [python_exe, "-B", app_script],
                cwd=str(BASE_DIR),
            )
            exit_code = process.wait()

            runtime = time.time() - start_time

            # Normal clean exit (code 0)
            if exit_code == 0:
                log_event("JARVIS closed normally by user. Guardian shutting down.")
                break

            # Unexpected crash
            log_event(f"JARVIS crashed with exit code {exit_code} after {runtime:.1f}s.")

            # If it ran for more than 30s, reset consecutive crash counter
            if runtime > 30:
                consecutive_crashes = 1
            else:
                consecutive_crashes += 1

            if consecutive_crashes >= max_crashes:
                log_event("Too many rapid crashes. Please check the logs before restarting.")
                break

            log_event(f"Relaunching JARVIS in 3 seconds (Attempt {consecutive_crashes}/{max_crashes})...")
            time.sleep(3)

        except KeyboardInterrupt:
            log_event("Guardian interrupted by user. Exiting.")
            break
        except Exception as e:
            log_event(f"Guardian error: {e}")
            break


if __name__ == "__main__":
    run_guardian()
