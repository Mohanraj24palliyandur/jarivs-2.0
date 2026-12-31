"""
Conversation state: sliding window history, memory recall, and persistence.
"""

from __future__ import annotations

import datetime
import logging
import re
from typing import Dict, Generator, List, Optional

from config.settings import SYSTEM_PROMPT
from core.brain import JarvisBrain
from core.memory.memory_manager import MemoryManager

logger = logging.getLogger("JARVIS.Conversation")

#: Explicit memory directives the user can speak, e.g. "remember that I use VS Code".
_MEMORY_PATTERNS = (
    re.compile(r"remember that\s+(.{4,})", re.IGNORECASE),
    re.compile(r"remember\s*:\s*(.{4,})", re.IGNORECASE),
    re.compile(r"please note that\s+(.{4,})", re.IGNORECASE),
    re.compile(r"keep in mind that\s+(.{4,})", re.IGNORECASE),
    re.compile(r"don'?t forget that\s+(.{4,})", re.IGNORECASE),
)


class ConversationManager:
    """Maintains dialog context, persists history in SQLite, and injects memories."""

    def __init__(
        self,
        brain: Optional[JarvisBrain] = None,
        memory_manager: Optional[MemoryManager] = None,
        max_history_turns: int = 8,
    ):
        self.brain = brain or JarvisBrain()
        self.memory = memory_manager or MemoryManager()
        self.max_history_turns = max_history_turns
        self.history: List[Dict[str, str]] = []
        self.system_prompt = SYSTEM_PROMPT

        self._seed_initial_facts()

    # ------------------------------------------------------------------ #
    # Setup / reset
    # ------------------------------------------------------------------ #
    def _seed_initial_facts(self) -> None:
        """Seed baseline user facts the first time the database is used."""
        if not self.memory.get_all_memories(limit=1):
            self.memory.remember("The user's name is Mohan.", category="identity")
            self.memory.remember(
                "Mohan is building JARVIS as an advanced personal desktop AI agent.",
                category="project",
            )

    def reset(self) -> None:
        """Clear the in-memory window and begin a fresh session.

        Persisted history is intentionally kept – it is searchable via
        ``MemoryManager.search_history``.
        """
        self.history.clear()
        self.memory.new_session()

    # ------------------------------------------------------------------ #
    # Memory capture
    # ------------------------------------------------------------------ #
    def capture_explicit_memory(self, user_text: str) -> bool:
        """Store a fact when the user explicitly asks JARVIS to remember it."""
        for pattern in _MEMORY_PATTERNS:
            match = pattern.search(user_text)
            if match:
                fact = match.group(1).strip().rstrip(". ")
                if len(fact) > 3:
                    self.memory.remember(fact, category="user_stated")
                    return True
        return False

    # Backwards-compatible alias (older code called the private name).
    def _check_auto_remember(self, user_text: str) -> bool:
        return self.capture_explicit_memory(user_text)

    # ------------------------------------------------------------------ #
    # Prompt construction
    # ------------------------------------------------------------------ #
    def get_messages(self, current_user_input: str) -> List[Dict[str, str]]:
        """Build the prompt: system prompt + live clock + recalled memories + sliding history."""
        memory_context = self.memory.get_relevant_memory_prompt(current_user_input)
        now_str = datetime.datetime.now().strftime("%I:%M %p on %A, %B %d, %Y")

        system_content = f"{self.system_prompt}\n[CURRENT LOCAL DATE & TIME]: {now_str}\n"
        if memory_context:
            system_content += "\n" + memory_context

        messages: List[Dict[str, str]] = [{"role": "system", "content": system_content}]
        messages.extend(self.history[-(self.max_history_turns * 2):])
        messages.append({"role": "user", "content": current_user_input})
        return messages

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #
    def record_exchange(self, user_text: str, assistant_reply: str) -> None:
        """Append a completed turn to the sliding window and to SQLite."""
        self.history.append({"role": "user", "content": user_text})
        self.history.append({"role": "assistant", "content": assistant_reply})

        # Hard cap so a long-running session cannot grow without bound.
        max_entries = self.max_history_turns * 2
        if len(self.history) > max_entries:
            del self.history[:-max_entries]

        self.memory.save_turn("user", user_text)
        self.memory.save_turn("assistant", assistant_reply)

    # ------------------------------------------------------------------ #
    # Direct (tool-free) chat
    # ------------------------------------------------------------------ #
    def send_user_message(self, user_text: str) -> Generator[str, None, str]:
        """Stream a reply without tool access, then persist the exchange."""
        self.capture_explicit_memory(user_text)

        messages = self.get_messages(user_text)
        tokens: List[str] = []
        for token in self.brain.stream_chat(messages):
            tokens.append(token)
            yield token

        assistant_reply = "".join(tokens).strip()
        self.record_exchange(user_text, assistant_reply)
        return assistant_reply
