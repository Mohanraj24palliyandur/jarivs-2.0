"""
The autonomous ReAct loop: reason -> call tools -> observe -> answer.

The generator protocol is intentionally kept stable because both the terminal
front-end and the Qt GUI consume it:

* ordinary strings are assistant text destined for display and speech;
* chunks beginning with ``\\n[Action:`` or ``[Result:`` are tool diagnostics that
  the GUI renders as badges and that must never be spoken aloud.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Generator, List, Optional

from config.settings import AGENT_MAX_ITERATIONS, MAX_TOOL_RESULT_CHARS
from core.brain import BrainError, JarvisBrain
from core.conversation import ConversationManager
from core.fast_router import match_fast_command
from core.tools.registry import ToolRegistry

logger = logging.getLogger("JARVIS.Agent")

_FALLBACK_REPLY = "I am ready, sir. How may I assist you?"
_CHAIN_CUES = (" and ", " then ", " after ", " verify ", " test ", " explain ", " summarize ", " fix ")


class JarvisAgent:
    """Multi-step agent that can chain tools before answering."""

    def __init__(
        self,
        brain: Optional[JarvisBrain] = None,
        conversation: Optional[ConversationManager] = None,
        tools: Optional[ToolRegistry] = None,
    ):
        self.brain = brain or JarvisBrain()
        self.conversation = conversation or ConversationManager(self.brain)
        self.tools = tools or ToolRegistry()

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _parse_arguments(raw: Any) -> Dict[str, Any]:
        """Normalise ``function.arguments`` into a dict.

        Models emit this as a dict, a JSON string, or occasionally an empty
        string.  The previous implementation unpacked it blindly with
        ``func(**arguments)``, which raised ``TypeError`` for string payloads.
        """
        if raw is None or raw == "":
            return {}
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
            except ValueError:
                logger.warning("Tool arguments were not valid JSON: %r", raw[:200])
                return {}
            return parsed if isinstance(parsed, dict) else {}
        return {}

    @staticmethod
    def _truncate(result: str, limit: int = MAX_TOOL_RESULT_CHARS) -> str:
        if len(result) <= limit:
            return result
        return result[:limit] + f"\n... [truncated {len(result) - limit} chars]"

    @staticmethod
    def _needs_chaining(user_text: str) -> bool:
        lowered = f" {(user_text or '').lower()} "
        return any(cue in lowered for cue in _CHAIN_CUES)

    def _try_fast_path(self, user_text: str) -> Optional[tuple[Optional[str], Dict[str, Any], str]]:
        """Execute unambiguous desktop commands immediately without LLM overhead."""
        if not hasattr(self.tools, "tools"):
            return None
        match = match_fast_command(user_text)
        if match is None:
            return None
        if match.direct_reply is not None:
            return None, {}, match.direct_reply
        if match.tool_name and match.tool_name in self.tools.tools:
            args = match.arguments or {}
            output = str(self.tools.execute(match.tool_name, args))
            return match.tool_name, args, output
        return None

    # ------------------------------------------------------------------ #
    # Main loop
    # ------------------------------------------------------------------ #
    def process_turn(
        self,
        user_text: str,
        max_iterations: Optional[int] = None,
    ) -> Generator[str, None, str]:
        """Run one user turn to completion, yielding text as it becomes available."""
        budget = max(1, max_iterations or AGENT_MAX_ITERATIONS)

        self.conversation.capture_explicit_memory(user_text)

        # ---- Layer 1: <50ms deterministic fast-path ---------------------- #
        fast_result = self._try_fast_path(user_text)
        if fast_result is not None:
            tool_name, args, reply = fast_result
            if tool_name:
                yield f"\n[Action: Executing {tool_name} with {args}...]\n"
                preview = reply[:250].replace("\n", " ")
                yield f"[Result: {preview}{'...' if len(reply) > 250 else ''}]\n\n"
            yield reply
            self.conversation.record_exchange(user_text, reply)
            return reply

        messages: List[Dict[str, Any]] = self.conversation.get_messages(user_text)
        has_scoped_selector = hasattr(self.tools, "select_schemas_for_query")
        if has_scoped_selector:
            tool_schemas = self.tools.select_schemas_for_query(user_text)
        else:
            tool_schemas = self.tools.get_schemas()
        needs_chain = self._needs_chaining(user_text)

        final_reply = ""
        answered = False
        try:
            # Pure conversational turn (no matching tools): stream directly (~0.8s)!
            if has_scoped_selector and not tool_schemas:
                tokens: List[str] = []
                for token in self.brain.stream_chat(messages):
                    tokens.append(token)
                    yield token
                final_reply = "".join(tokens).strip() or _FALLBACK_REPLY
                answered = True
                return final_reply

            for iteration in range(1, budget + 1):
                # On the final pass, withhold tools so the model *must* answer.
                allow_tools = (iteration < budget) and bool(tool_schemas)
                if has_scoped_selector and iteration > 1 and not needs_chain:
                    allow_tools = False

                if has_scoped_selector and not allow_tools and iteration > 1:
                    tokens = []
                    for token in self.brain.stream_chat(messages):
                        tokens.append(token)
                        yield token
                    final_reply = "".join(tokens).strip() or _FALLBACK_REPLY
                    answered = True
                    break

                data = self.brain.chat(
                    messages,
                    tools=tool_schemas if allow_tools else None,
                )
                message = data.get("message") or {}
                tool_calls = message.get("tool_calls") or []

                # ---- No tools requested: this is the answer ----------------- #
                if not tool_calls:
                    content = (message.get("content") or "").strip()
                    if content:
                        final_reply = content
                        answered = True
                        yield content
                    else:
                        final_reply = _FALLBACK_REPLY
                        answered = True
                        yield final_reply
                    break

                # ---- Tools requested: record the assistant turn, then run ---- #
                messages.append(
                    {
                        "role": "assistant",
                        "content": (message.get("content") or ""),
                        "tool_calls": tool_calls,
                    }
                )

                for call in tool_calls:
                    function = call.get("function") or {}
                    tool_name = function.get("name") or ""
                    arguments = self._parse_arguments(function.get("arguments"))

                    yield f"\n[Action: Executing {tool_name} with {arguments}...]\n"
                    logger.info("Tool call: %s(%s)", tool_name, arguments)

                    tool_output = self._truncate(str(self.tools.execute(tool_name, arguments)))
                    preview = tool_output[:250].replace("\n", " ")
                    yield f"[Result: {preview}{'...' if len(tool_output) > 250 else ''}]\n\n"

                    messages.append(
                        {
                            "role": "tool",
                            "tool_name": tool_name,
                            "content": tool_output,
                        }
                    )
            else:
                # Budget exhausted without a plain answer – force one last pass.
                logger.warning("Tool budget exhausted after %d rounds; forcing final answer.", budget)
                yield "\n[Action: Tool budget exhausted – summarising results]\n"
                final_reply = "".join(self.brain.stream_chat(messages)).strip()

                # A model with a pending tool call can echo a call instead of
                # prose; never show raw JSON to the user.
                if not final_reply or final_reply.startswith("{"):
                    final_reply = _FALLBACK_REPLY
                answered = True
                yield final_reply

        except BrainError as exc:
            final_reply = f"[Error: {exc}]"
            logger.error("Brain error during turn: %s", exc)
            yield final_reply
        except GeneratorExit:
            # The caller stopped consuming (GUI cancel / window closed).
            logger.debug("Turn cancelled by caller.")
            raise
        except Exception as exc:  # pragma: no cover - defensive
            final_reply = f"[Agent Error: {exc}]"
            logger.exception("Unexpected error in process_turn")
            yield final_reply
        finally:
            if answered:
                # Persist exactly once so the sliding window never desyncs.
                self.conversation.record_exchange(user_text, final_reply)
            else:
                # Errored or cancelled: keep the user's words, drop the noise.
                self.conversation.memory.save_turn("user", user_text)

        return final_reply or _FALLBACK_REPLY
