"""
Memory tools so the agent can deliberately store, recall, and forget facts.

Until now only the regex heuristic in ``ConversationManager`` could write
memory, which meant the model had no way to persist something it decided was
important, or to look up a fact the user mentioned earlier.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

from core.memory.db import Database
from core.memory.memory_manager import MemoryManager

logger = logging.getLogger("JARVIS.MemoryTools")

#: One shared manager so the tools reuse a single database handle.
_manager: MemoryManager | None = None


def _get_manager() -> MemoryManager:
    global _manager
    if _manager is None:
        _manager = MemoryManager(db=Database())
    return _manager


def remember_fact(fact: str, category: str = "general", **kwargs: Any) -> str:
    """Store a durable fact about the user, their preferences, or their projects."""
    clean_fact = (fact or "").strip()
    if not clean_fact:
        return "I need a fact to remember."
    if len(clean_fact) > 500:
        return "That fact is too long to store; please shorten it."

    clean_category = (category or "general").strip().lower() or "general"
    if _get_manager().remember(clean_fact, clean_category):
        return f"Remembered [{clean_category}]: {clean_fact}"
    return "I could not save that fact."


def recall_memory(query: str, limit: int = 5, **kwargs: Any) -> str:
    """Search stored long-term memories for facts related to a query."""
    clean_query = (query or "").strip()
    if not clean_query:
        return "I need something to search my memory for."

    matches: List[Dict[str, Any]] = _get_manager().search_memories(
        clean_query, limit=max(1, min(int(limit), 10))
    )
    if not matches:
        return f"I have nothing stored about '{clean_query}'."

    return "\n".join(
        f"- [{row['category']}] {row['fact']}" for row in matches
    )


def forget_fact(keyword: str, **kwargs: Any) -> str:
    """Delete stored memories matching an ID or keyword."""
    clean_keyword = (keyword or "").strip()
    if not clean_keyword:
        return "I need a memory ID or keyword to forget."

    removed = _get_manager().forget(clean_keyword)
    if removed:
        return f"Removed {removed} memory item(s) matching '{clean_keyword}'."
    return f"I found no stored memories matching '{clean_keyword}'."


def list_memories(limit: int = 20, **kwargs: Any) -> str:
    """List recently stored memories."""
    rows = _get_manager().get_all_memories(limit=max(1, min(int(limit), 50)))
    if not rows:
        return "I have no stored memories yet."
    return "\n".join(f"[{row['id']}] ({row['category']}) {row['fact']}" for row in rows)
