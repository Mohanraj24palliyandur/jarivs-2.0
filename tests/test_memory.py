"""Long-term memory and conversation-history storage."""

from __future__ import annotations

import psutil

from core.memory.memory_manager import MemoryManager


def test_remember_and_recall(memory: MemoryManager) -> None:
    assert memory.remember("Mohan lives in Tamil Nadu", "identity")
    prompt = memory.get_relevant_memory_prompt("where does Mohan live")
    assert "Tamil Nadu" in prompt


def test_remember_is_idempotent(memory: MemoryManager) -> None:
    memory.remember("Mohan uses VS Code", "preference")
    memory.remember("Mohan uses VS Code", "preference")
    facts = [row["fact"] for row in memory.get_all_memories()]
    assert facts.count("Mohan uses VS Code") == 1


def test_empty_fact_is_rejected(memory: MemoryManager) -> None:
    assert memory.remember("   ") is False


def test_search_is_safe_against_fts_operators(memory: MemoryManager) -> None:
    """Quotes/asterisks in user text must not be parsed as FTS5 syntax."""
    memory.remember("Python is Mohan's main language", "preference")
    # These would raise sqlite3.OperationalError if passed through raw.
    for hostile in ['" OR 1=1 --', "a* AND b", "NEAR(", '""""', "'; DROP TABLE user_memories;--"]:
        assert isinstance(memory.search_memories(hostile), list)
    assert memory.get_all_memories()  # table still intact


def test_forget_by_id_and_keyword(memory: MemoryManager) -> None:
    memory.remember("temporary fact about kurta", "general")
    memory.remember("another temporary note", "general")
    removed = memory.forget("temporary")
    assert removed >= 2
    assert not any("temporary" in row["fact"] for row in memory.get_all_memories())


def test_history_roundtrip(memory: MemoryManager) -> None:
    memory.save_turn("user", "hello")
    memory.save_turn("assistant", "good day")
    history = memory.get_recent_history()
    assert [row["role"] for row in history] == ["user", "assistant"]
    assert history[0]["content"] == "hello"


def test_search_history(memory: MemoryManager) -> None:
    memory.save_turn("user", "the reactor needs palladium")
    hits = memory.search_history("palladium")
    assert len(hits) == 1


def test_new_session_isolates_history(memory: MemoryManager) -> None:
    memory.save_turn("user", "first session message")
    old = memory.current_session_id
    memory.new_session()
    assert memory.current_session_id != old
    assert memory.get_recent_history() == []


def test_sessions_are_unique_short_ids(memory: MemoryManager) -> None:
    ids = {MemoryManager.new_session_id() for _ in range(50)}
    assert len(ids) == 50
    assert all(12 == len(sid) for sid in ids)


def test_no_connection_leak(database, tmp_path) -> None:
    """Regression: ``with sqlite3.connect(...)`` does not close the handle."""
    manager = MemoryManager(db=database)
    process = psutil.Process()

    for _ in range(10):  # warm up lazily-created handles
        manager.save_turn("user", "warmup")

    before = process.num_handles() if hasattr(process, "num_handles") else len(process.open_files())

    for index in range(150):
        manager.save_turn("user", f"message {index}")
        manager.get_recent_history(limit=5)
        manager.remember(f"fact number {index}", "general")

    after = process.num_handles() if hasattr(process, "num_handles") else len(process.open_files())
    assert after - before < 25, f"handle count grew by {after - before}; connections are leaking"


def test_stats(database) -> None:
    manager = MemoryManager(db=database)
    manager.save_turn("user", "hi")
    manager.remember("a fact", "general")
    assert manager.db.stats() == {"turns": 1, "memories": 1}
