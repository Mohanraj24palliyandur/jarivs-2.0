"""
Long-term memory: storage, full-text retrieval, and prompt-context injection.
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any, Dict, List, Optional

from core.memory.db import Database

logger = logging.getLogger("JARVIS.MemoryManager")

#: FTS5 operators must be stripped so user text can never be parsed as syntax.
_FTS_STRIP = re.compile(r"[^\w\s]", re.UNICODE)


class MemoryManager:
    """Handles storage, full-text retrieval, and context injection of user memories."""

    def __init__(self, db: Optional[Database] = None):
        self.db = db or Database()
        self.current_session_id = self.new_session_id()

    # ------------------------------------------------------------------ #
    # Session handling
    # ------------------------------------------------------------------ #
    @staticmethod
    def new_session_id() -> str:
        """Return a fresh, opaque session identifier."""
        return uuid.uuid4().hex[:12]

    def new_session(self) -> str:
        """Start a new conversation session (does not delete saved history)."""
        self.current_session_id = self.new_session_id()
        logger.debug("New memory session: %s", self.current_session_id)
        return self.current_session_id

    # ------------------------------------------------------------------ #
    # Chat history
    # ------------------------------------------------------------------ #
    def save_turn(self, role: str, content: str, session_id: Optional[str] = None) -> None:
        """Save a message turn to the database."""
        sid = session_id or self.current_session_id
        with self.db.connection() as conn:
            conn.execute(
                "INSERT INTO conversation_history (session_id, role, content) VALUES (?, ?, ?);",
                (sid, role, content),
            )

    def get_recent_history(self, limit: int = 10, session_id: Optional[str] = None) -> List[Dict[str, str]]:
        """Retrieve recent turns for the conversation window, chronologically."""
        sid = session_id or self.current_session_id
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT role, content FROM conversation_history
                WHERE session_id = ?
                ORDER BY id DESC LIMIT ?;
                """,
                (sid, limit),
            ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def search_history(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Keyword-search every recorded turn across all sessions."""
        needle = query.strip()
        if not needle:
            return []
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT session_id, role, content, timestamp
                FROM conversation_history
                WHERE content LIKE ?
                ORDER BY id DESC LIMIT ?;
                """,
                (f"%{needle}%", limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ #
    # Long-term memories
    # ------------------------------------------------------------------ #
    def remember(self, fact: str, category: str = "general") -> bool:
        """Store a long-term fact, refreshing the timestamp if already known."""
        clean_fact = fact.strip()
        if not clean_fact:
            return False

        try:
            with self.db.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO user_memories (category, fact, updated_at)
                    VALUES (?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(fact) DO UPDATE SET
                        updated_at = CURRENT_TIMESTAMP,
                        category = excluded.category;
                    """,
                    (category, clean_fact),
                )
            logger.info("Remembered [%s]: %s", category, clean_fact)
            return True
        except Exception as exc:  # pragma: no cover - defensive
            logger.error("Failed to remember fact: %s", exc)
            return False

    def search_memories(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Full-text search across stored memories using the FTS5 index."""
        clean_query = _FTS_STRIP.sub(" ", query).strip()
        if not clean_query:
            return []

        tokens = [t for t in clean_query.split() if len(t) > 1]
        if not tokens:
            return []

        # Prefix match each token so "proj" finds "project".
        fts_query = " OR ".join(f'"{t}"*' for t in tokens)

        try:
            with self.db.connection() as conn:
                rows = conn.execute(
                    """
                    SELECT m.id, m.category, m.fact, m.created_at
                    FROM memories_fts f
                    JOIN user_memories m ON f.rowid = m.id
                    WHERE memories_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?;
                    """,
                    (fts_query, limit),
                ).fetchall()
            return [dict(r) for r in rows]
        except Exception as exc:
            logger.error("FTS search error for %r: %s", fts_query, exc)
            return []

    def get_all_memories(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Return every stored memory, newest first."""
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT id, category, fact, created_at FROM user_memories ORDER BY id DESC LIMIT ?;",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def forget(self, fact_id_or_keyword: str) -> int:
        """Delete memories matching an ID or keyword. Returns rows removed."""
        needle = str(fact_id_or_keyword).strip()
        if not needle:
            return 0

        with self.db.connection() as conn:
            if needle.isdigit():
                cursor = conn.execute("DELETE FROM user_memories WHERE id = ?;", (int(needle),))
            else:
                cursor = conn.execute(
                    "DELETE FROM user_memories WHERE fact LIKE ?;",
                    (f"%{needle}%",),
                )
            return cursor.rowcount

    # ------------------------------------------------------------------ #
    # Prompt context
    # ------------------------------------------------------------------ #
    def get_relevant_memory_prompt(self, user_text: str, limit: int = 4) -> str:
        """Build a compact system-context block from memories relevant to the input."""
        matches = self.search_memories(user_text, limit=limit)

        if matches:
            facts = [m["fact"] for m in matches]
        else:
            # Nothing matched: fall back to durable identity/preference facts.
            with self.db.connection() as conn:
                rows = conn.execute(
                    """
                    SELECT fact FROM user_memories
                    WHERE category IN ('identity', 'preference', 'general')
                    ORDER BY id ASC LIMIT ?;
                    """,
                    (limit,),
                ).fetchall()
            facts = [r["fact"] for r in rows]

        if not facts:
            return ""

        context_lines = "\n".join(f"- {fact}" for fact in facts)
        return f"\n[RECALLED FACTS FROM MEMORY]:\n{context_lines}\n"
