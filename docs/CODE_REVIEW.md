# J.A.R.V.I.S. — code review

**Reviewed:** 18 November 2026
**Scope:** the whole project at `D:\jarvis` — 25 Python modules, launch scripts,
`requirements.txt`, stored data.
**Method:** full read of every module, runtime smoke tests against the real local
model (`qwen2.5:3b`), a 90-test suite, and an offscreen GUI build.

---

## Summary

The project is genuinely impressive for a personal build: a working local ReAct
agent, streaming TTS with an offline fallback, FTS5 memory, and a polished Qt
interface. The architecture is sound and the module boundaries are sensible.

The problems were concentrated in **robustness and honesty**, not design:

* several failure modes that crash or silently mislead (unverified "submitted
  successfully", leaked SQLite handles, orphaned Qt threads, TTS reading code
  fences aloud);
* the project was hard-wired to `D:\jarvis`, so it could not be moved or cloned;
* `requirements.txt` was almost entirely commented out, so a fresh install did
  not work;
* no logging configuration existed, so every `logger.info` was discarded.

Everything in **Fixed** below is implemented and covered by tests. Everything in
**Recommended next** is a suggestion I did not implement, with the reason.

---

## Fixed

### Critical — correctness and honesty

| # | Problem | Fix |
|---|---|---|
| 1 | **`solve_and_submit_leetcode` lied.** It pressed Ctrl+Enter and returned *"was solved and submitted successfully"* without knowing whether the paste landed or the judge accepted it. This violated the project's own rule #1 in `SYSTEM_PROMPT`. | It now reports exactly which steps ran, states that the verdict cannot be read, and keeps the code on the clipboard as a manual fallback. Blind screen coordinates are documented as best-effort. |
| 2 | **SQLite connection leak.** `with sqlite3.connect(...)` commits the transaction but never closes the handle. Every `save_turn`, `remember`, and `search_memories` leaked one connection; under WAL each leaked handle keeps `-wal`/`-shm` pinned. | New `Database.connection()` context manager guarantees `close()` via `try/finally`. A regression test asserts handle growth stays flat over 150 operations. |
| 3 | **Qt threads leaked and could abort the process.** `_execute_agent_turn` created a worker per turn and overwrote `self.active_agent_worker`, dropping the only reference to a running `QThread` ("QThread: Destroyed while thread is still running"). `VoiceWorker` leaked one thread per listen cycle. | Workers are tracked, reaped via `finished → deleteLater`, and stopped in `_shutdown()`. Voice listening is serialised, so listeners can no longer stack. |
| 4 | **Two turns could interleave into one bubble.** `self.accumulated_text` was shared instance state, so sending a second message while the first streamed merged both replies. | A `_busy` guard disables input for the duration of a turn, and a new Stop button cancels it. |
| 5 | **TTS read raw markdown, code fences, URLs and error banners aloud.** | `sanitize_for_speech()` strips code blocks, emphasis, links, URLs, emoji and `[Action:]/[Result:]/[Error:]` diagnostics; if nothing speakable remains it stays silent. |
| 6 | **Offline TTS fallback was fire-and-forget.** `speak(block=True)` returned immediately because the PowerShell helper was a `Popen`, so the microphone opened while JARVIS was still talking. | The fallback now blocks (`subprocess.run` with a timeout). |

### High — reliability

| # | Problem | Fix |
|---|---|---|
| 7 | **Tool arguments were unpacked blindly.** `func(**arguments)` raised `TypeError` whenever a model returned `arguments` as a JSON string, which several small models do. | `ToolRegistry._coerce_arguments` and `AgentWorker` handle dict, JSON string, empty, and garbage. Bad arguments now return a message the model can correct instead of crashing the turn. |
| 8 | **No `tool_name` on tool messages**, and the assistant turn was appended without its `content`, so the transcript could desync. | Assistant turns now carry `content` + `tool_calls`; tool messages carry `tool_name`; results are truncated (`MAX_TOOL_RESULT_CHARS`) before being fed back. |
| 9 | **History was saved twice / not at all.** `agent.process_turn` appended to `history` and saved turns in its happy path only, so an error or cancel left context inconsistent. | Persistence moved into a single `finally`: a completed turn is recorded once; a failed or cancelled turn keeps only the user's words. |
| 10 | **`conversation.reset()` corrupted the session id.** It appended `"_new"` to the current id, so ids grew as `abc_new_new_new`. | Fresh `uuid4` hex per session. |
| 11 | **No logging was ever configured**, so every `logger.*` call was silently discarded. | `core/logging_setup.py` installs a rotating file handler (`data/logs/jarvis.log`) plus console, idempotently. |
| 12 | **Ollama cold start gave up after 8 s.** Reproduced live: the daemon answered at ~9 s and the app had already logged failure. | Budget raised to 30 s, guarded by a lock so concurrent callers start it once; health results cached for 5 s. |
| 13 | **Nonsense battery estimate.** Observed live output: *"about 1193046h 28m remaining"*. Windows returns a sentinel here. | Estimate shown only when `power_plugged` is false and 0 < `secsleft` < 24 h. |

### High — security

| # | Problem | Fix |
|---|---|---|
| 14 | **Command injection in every launcher.** `subprocess.Popen(f'start {browser} "{url}"', shell=True)` where the URL came from model output — a quote or `&&` inside it was executable. | All launches go through argument lists or `os.startfile`; nothing is parsed by `cmd.exe`. `BROWSER_CMD_MAP` is still exported for compatibility. |
| 15 | **No filesystem guard.** `write_file` would happily write to `C:\Windows\System32`. | `file_tools` resolves every path and enforces `ALLOWED_FILE_ROOTS` and `PROTECTED_WRITE_PREFIXES`; violations return a clear refusal. |
| 16 | **`taskkill` accepted arbitrary names.** `_taskkill(f"{target}.exe")` with no validation. | Executable names must match `^[A-Za-z0-9_.\- ]+\.exe$` and are checked against `BLOCKED_EXECUTABLES`. |
| 17 | **FTS5 query injection.** User text was passed into `MATCH` after minimal cleaning; `"` and `*` could raise `OperationalError`. | Query text is stripped to word characters and each token quoted as a prefix term. Tested with hostile inputs. |

### Medium — portability and packaging

| # | Problem | Fix |
|---|---|---|
| 18 | **`D:\jarvis` hardcoded in 8 modules** (`db.py`, `tts.py`, `optimizer.py`, `autostart.py`, `brain.py`, `create_shortcuts.py`, launchers). Moving the folder broke the app. | All paths derive from `BASE_DIR` in `config/settings.py`; `JARVIS_HOME` relocates everything. A test fails if any module pins the old path. |
| 19 | **`requirements.txt` was almost fully commented out**, so `pip install -r requirements.txt` produced a non-working app. | Rewritten with real, pinned-minimum dependencies plus optional automation extras. |
| 20 | **`README.md` was UTF-16**, which breaks `grep`, diffs, and many editors. | Rewritten as UTF-8 and expanded. |
| 21 | **Callers of the bat files assumed drive `D:`.** | Launchers use `cd /d "%~dp0"` and check that Python and the app exist. |
| 22 | **Broken files in the project root.** `jarvis_app.py` imported `vosk` (not installed) and hardcoded `device=2`; `download_models.py` imported `openwakeword` for a feature that does not exist. | Originals preserved in `legacy/` with an explanation; the root files are now small deprecation shims that launch the current app. |
| 23 | **No `.gitignore`, no project metadata, no tests.** | Added `.gitignore` (model binaries, cache, DB, logs, venv), `pyproject.toml`, and a test suite. |

### Medium — capability gaps

| # | Problem | Fix |
|---|---|---|
| 24 | **The agent could not choose to remember anything.** Only the regex in `ConversationManager` wrote memory. | Four new tools: `remember_fact`, `recall_memory`, `forget_fact`, `list_memories`, plus routing rules in the system prompt. Tool count 13 → 18. |
| 25 | **No diagnostics.** Failures surfaced as a chat message. | `python main.py --doctor` checks Python, paths, packages, Ollama, models, microphones, audio output, tools, and system binaries, and prints a pass/fail report. |
| 26 | **Whisper input was aliased.** Plain `np.interp` decimation from 44.1 kHz to 16 kHz aliases badly and hurts accuracy. | A box low-pass filter is applied before interpolation, and `vad_filter` + `condition_on_previous_text=False` reduce hallucination loops. |
| 27 | **Listening could not be cancelled.** Leaving voice mode left the microphone open for up to 12 s. | `listen_once(should_stop=...)`; the GUI passes a cancel predicate. |
| 28 | **Web search leaked HTML entities** (`&#x27;`) into snippets that were then spoken. | Results are HTML-unescaped and whitespace-collapsed; `search_news` added. |
| 29 | **`ddgs` error message was unhelpful** if the package was missing. | Explicit message with the install command, and a `duckduckgo_search` fallback for older environments. |

---

## Recommended next

Ordered by value per hour. None of these are implemented — they change behaviour
or need infrastructure that this environment could not exercise.

### 1. Verify LeetCode submissions instead of guessing *(highest value)*
The current automation is still blind: it clicks a fixed fraction of the screen
and hopes. A real fix is to drive the page rather than the desktop:
Playwright (`pip install playwright`) with a persistent profile logs in once,
writes into `.monaco-editor textarea`, clicks Submit, and then **reads the
verdict** from the result panel. That turns a guess into a verified action, and
removes `pyautogui` from the dependency chain entirely.

### 2. Wake word ("Hey Jarvis")
`download_models.py` shows this was intended. `openwakeword` on 16 kHz
`RawInputStream` frames costs little CPU and lets the app idle without
transcribing. The current design listens only when told to, which is the right
interim behaviour.

### 3. Streaming TTS in the GUI
The terminal `VoicePipeline` already speaks sentence-by-sentence as tokens
arrive, but the GUI waits for the whole reply before speaking. Porting
`speak_stream` into `AgentWorker` would cut perceived latency from seconds to
sub-second for long answers. It needs a small queue so sentences play in order
while the next token arrives.

### 4. Confirmation gate for destructive tools
`close_application` and `close_browser_tabs` run immediately. `CONFIRM_DESTRUCTIVE_ACTIONS`
exists in settings but is unused. A 3B model will occasionally misroute "close
that tab" from an unrelated sentence; a modal "Close Chrome? Yes/No" is cheap
insurance.

### 5. Model-aware tool schemas
`qwen2.5:3b` handles 18 tool schemas but degrades as the list grows. Grouping
tools (`system`, `web`, `files`, `code`, `memory`) and sending only the relevant
group per turn would improve routing accuracy and cut prompt size. A cheap first
step is a keyword router that pre-selects 5–7 schemas.

### 6. Embedding-based memory recall
Recall is currently keyword/prefix FTS. `EMBEDDING_MODEL` (`nomic-embed-text`)
is configured but unused. Storing an embedding per fact and ranking by cosine
similarity would make "what did I say about that project?" actually work, and
does not require a vector database at this scale — a few thousand rows fit in
memory.

### 7. Encrypt or isolate the memory database
`data\jarvis_memory.db` holds personal facts in plaintext. Windows DPAPI
(`win32crypt.CryptProtectData`) or SQLCipher would make a stolen laptop leak
much less. At minimum, document what is stored and add a `forget everything`
command.

### 8. Real unit-test toolchain
`pytest` could not be installed here (no PyPI access), so `tests/run_tests.py`
implements the needed subset. Once network is available, `python -m pytest tests`
is the standard path — the suite is already pytest-native. Add `ruff` (configured
in `pyproject.toml`) and run both in CI or a pre-commit hook.

### 9. Split `ui/app.py`
At ~800 lines it mixes styling, widgets, workers, and orchestration. Extracting
`ui/styles.py` (the QSS string), `ui/widgets.py` (visualiser, bubbles), and
`ui/workers.py` would make the Qt layer testable without a display.

### 10. Observability per turn
`data/logs/jarvis.log` now records everything, but there is no per-turn summary.
Logging one structured line per turn — timestamp, model, iteration count, tools
called, latency, token estimate — makes "why was that slow / wrong?" answerable
without reproducing it.

---

## Verification performed

| Check | Result |
|---|---|
| Read every module | 25 files reviewed |
| Unit/regression suite | **90 passed, 0 failed** |
| Real agent turn, real model | tool called (`get_system_status`), result summarised, history + DB updated |
| Multi-turn context | follow-up answered from context |
| GUI build (offscreen) | window built, telemetry updated, bubbles added, Clear worked, clean shutdown |
| `python main.py --doctor` | correct report; the only FAIL was Ollama being offline at that moment |
| Syntax/import sweep | every module parses and imports |

**Not verified:** audio capture from a real microphone and audible playback
(no way to assert sound here), a live LeetCode submission (would submit to the
user's account), and `pip install -r requirements.txt` end-to-end (PyPI was
unreachable from this environment; all listed packages were already present).

---

## One environment note

Windows reports `D:\jarvis` with a *low mandatory integrity label* while its
subdirectories carry none. A low-integrity process (such as a sandboxed shell)
can therefore write in the project root but not into `core\`, `data\`, or
`tests\`. This is a property of the reviewing sandbox, **not of the project** —
outside it, JARVIS reads and writes normally. It is why the tests were run with
`JARVIS_DATA_DIR` pointed at a temporary directory, which also exercises the new
configuration system.
