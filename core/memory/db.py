"""
SQLite storage for J.A.R.V.I.S. conversation history and long-term memory.

Design notes
------------
* Connections are short-lived and always closed.  ``with sqlite3.connect(...)``
  only wraps a *transaction*; it does **not** close the connection, so the
  previous implementation leaked one handle per call.  Under WAL mode those
  leaked handles keep the ``-wal``/``-shm`` files pinned and eventually exhaust
  the file-descriptor budget.
* The FTS5 index is kept in sync with triggers, so ``remember``/``forget`` need
  no extra bookkeeping.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator

from config.settings import DB_PATH

logger = logging.getLogger("JARVIS.MemoryDB")


class Database:
    """Manages SQLite connections, schema migrations, and transactions."""

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    # ------------------------------------------------------------------ #
    # Connections
    # ------------------------------------------------------------------ #
    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a configured connection and guarantee it is closed."""
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
            conn.execute("PRAGMA foreign_keys = ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def get_connection(self) -> sqlite3.Connection:
        """Return a raw connection. Callers are responsible for closing it.

        Prefer :meth:`connection` – it is leak-safe.
        """
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        return conn

    # ------------------------------------------------------------------ #
    # Schema
    # ------------------------------------------------------------------ #
    def _init_schema(self) -> None:
        """Initialize relational tables and the FTS5 search index."""
        with self.connection() as conn:
            cursor = conn.cursor()

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS conversation_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_history_session
                ON conversation_history (session_id, id);
                """
            )

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS user_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'general',
                    fact TEXT NOT NULL UNIQUE,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

            # content='user_memories' keeps FTS5 as an external-content index,
            # so facts are not duplicated on disk.
            cursor.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    fact,
                    category,
                    content='user_memories',
                    content_rowid='id'
                );
                """
            )

            cursor.execute(
                """
                CREATE TRIGGER IF NOT EXISTS user_memories_ai AFTER INSERT ON user_memories BEGIN
                    INSERT INTO memories_fts(rowid, fact, category)
                    VALUES (new.id, new.fact, new.category);
                END;
                """
            )
            cursor.execute(
                """
                CREATE TRIGGER IF NOT EXISTS user_memories_ad AFTER DELETE ON user_memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, fact, category)
                    VALUES ('delete', old.id, old.fact, old.category);
                END;
                """
            )
            cursor.execute(
                """
                CREATE TRIGGER IF NOT EXISTS user_memories_au AFTER UPDATE ON user_memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, fact, category)
                    VALUES ('delete', old.id, old.fact, old.category);
                    INSERT INTO memories_fts(rowid, fact, category)
                    VALUES (new.id, new.fact, new.category);
                END;
                """
            )

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS user_preferences (
                    pref_key TEXT PRIMARY KEY,
                    pref_value TEXT NOT NULL,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'normal',
                    status TEXT NOT NULL DEFAULT 'pending',
                    due_at TEXT NOT NULL DEFAULT '',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    completed_at DATETIME
                );
                """
            )

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message TEXT NOT NULL,
                    trigger_at TEXT NOT NULL,
                    fired INTEGER NOT NULL DEFAULT 0,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_reminders_pending
                ON reminders (fired, trigger_at);
                """
            )

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS routines (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT NOT NULL DEFAULT '',
                    steps_json TEXT NOT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

        logger.info("Memory database ready at %s", self.db_path)

    # ------------------------------------------------------------------ #
    # Maintenance
    # ------------------------------------------------------------------ #
    def vacuum(self) -> None:
        """Reclaim free pages. Requires no open write transaction."""
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            conn.execute("VACUUM;")
            conn.execute("PRAGMA optimize;")

    def stats(self) -> dict[str, int]:
        """Return row counts, used by the doctor command and the GUI."""
        with self.connection() as conn:
            turns = conn.execute("SELECT COUNT(*) FROM conversation_history;").fetchone()[0]
            memories = conn.execute("SELECT COUNT(*) FROM user_memories;").fetchone()[0]
        return {"turns": int(turns), "memories": int(memories)}
