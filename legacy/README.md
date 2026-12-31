# legacy/

Superseded files kept for reference. **Nothing here is imported by the running
application**, and nothing here is guaranteed to work.

| File | Why it is legacy |
|---|---|
| `jarvis_app.py` | The original single-file prototype. It needs `vosk` (not in `requirements.txt`), hardcodes microphone `device=2`, spawns PowerShell for every sentence, and has no memory, tools, or streaming. Superseded by `main.py` + `ui/app.py`. |
| `download_models.py` | Downloads openWakeWord models for a wake-word feature that was never wired up. |

If you want to delete them: `rm -r legacy/`.
