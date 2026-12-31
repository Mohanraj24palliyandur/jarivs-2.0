"""Speech sanitisation and file-tool path guards."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.tools import file_tools
from core.voice.tts import sanitize_for_speech


# --------------------------------------------------------------------------- #
# Speech sanitisation
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("raw", "expected_fragment"),
    [
        ("Good morning, sir.", "Good morning, sir."),
        ("Here is the **solution** for you.", "solution"),
        ("```python\nprint('hi')\n```", "code"),
        ("See [LeetCode](https://leetcode.com) for details.", "LeetCode"),
        ("- first point\n- second point", "first point"),
        ("## Heading\nBody text.", "Body text"),
    ],
)
def test_sanitize_keeps_meaningful_text(raw: str, expected_fragment: str) -> None:
    spoken = sanitize_for_speech(raw)
    assert expected_fragment in spoken
    assert "```" not in spoken
    assert "**" not in spoken


def test_sanitize_removes_urls() -> None:
    spoken = sanitize_for_speech("Open https://example.com/very/long/path now.")
    assert "http" not in spoken
    assert "Open" in spoken


def test_sanitize_silences_error_banners() -> None:
    assert sanitize_for_speech("[Error: Cannot connect to Ollama.]") == ""


def test_sanitize_silences_action_diagnostics() -> None:
    assert sanitize_for_speech("[Action: Executing open_application with {}...]") == ""
    assert sanitize_for_speech("[Result: opened successfully...]") == ""


def test_sanitize_empty_input() -> None:
    assert sanitize_for_speech("") == ""
    assert sanitize_for_speech("   ") == ""
    assert sanitize_for_speech("***") == ""


def test_sanitize_truncates_long_text() -> None:
    spoken = sanitize_for_speech("word " * 800)
    assert len(spoken) < 1400


def test_sanitize_strips_emoji() -> None:
    assert "⚡" not in sanitize_for_speech("Systems ⚡ online")
    assert "online" in sanitize_for_speech("Systems ⚡ online")


# --------------------------------------------------------------------------- #
# File tools
# --------------------------------------------------------------------------- #
def test_write_then_read(tmp_path: Path) -> None:
    target = tmp_path / "note.txt"
    assert "Successfully written" in file_tools.write_file(str(target), "hello world")
    assert file_tools.read_file(str(target)) == "hello world"


def test_append(tmp_path: Path) -> None:
    target = tmp_path / "n.txt"
    file_tools.write_file(str(target), "a")
    file_tools.append_file(str(target), "b")
    assert file_tools.read_file(str(target)) == "ab"


def test_read_missing_file(tmp_path: Path) -> None:
    assert "does not exist" in file_tools.read_file(str(tmp_path / "nope.txt"))


def test_read_directory_reports_error(tmp_path: Path) -> None:
    assert "directory" in file_tools.read_file(str(tmp_path))


def test_read_truncates(tmp_path: Path) -> None:
    target = tmp_path / "big.txt"
    target.write_text("x" * 100, encoding="utf-8")
    assert "Truncated" in file_tools.read_file(str(target), max_chars=10)


def test_list_directory(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "file.txt").write_text("hi", encoding="utf-8")
    listing = file_tools.list_directory(str(tmp_path))
    assert "[DIR]  sub" in listing
    assert "[FILE] file.txt" in listing


def test_empty_path_is_rejected() -> None:
    assert "No file path" in file_tools.read_file("")
    assert "No file path" in file_tools.write_file("")


def test_protected_path_cannot_be_written(monkeypatch) -> None:
    monkeypatch.setattr(file_tools, "ALLOWED_FILE_ROOTS", ())
    monkeypatch.setattr(file_tools, "PROTECTED_WRITE_PREFIXES", ("c:\\windows",))
    result = file_tools.write_file(r"C:\Windows\System32\evil.dll", "x")
    assert "protected" in result.lower()


def test_allowed_roots_are_enforced(monkeypatch, tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setattr(file_tools, "ALLOWED_FILE_ROOTS", (allowed,))

    inside = allowed / "ok.txt"
    assert "Successfully written" in file_tools.write_file(str(inside), "fine")

    outside = tmp_path / "outside.txt"
    assert "outside the allowed roots" in file_tools.write_file(str(outside), "nope")
    assert not outside.exists()


def test_read_respects_allowed_roots(monkeypatch, tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("classified", encoding="utf-8")

    monkeypatch.setattr(file_tools, "ALLOWED_FILE_ROOTS", (allowed,))
    assert "outside the allowed roots" in file_tools.read_file(str(secret))
