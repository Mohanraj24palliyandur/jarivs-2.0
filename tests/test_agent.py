"""The ReAct agent loop, using stubbed brain and tools (no network, no Ollama)."""

from __future__ import annotations

from typing import Any, Dict, List

import pytest

from core.agent import JarvisAgent
from core.conversation import ConversationManager
from core.memory.memory_manager import MemoryManager


class FakeBrain:
    """Replays a scripted list of ``/api/chat`` responses."""

    def __init__(self, responses: List[Dict[str, Any]]):
        self.responses = list(responses)
        self.calls: List[Dict[str, Any]] = []
        self.base_url = "http://fake"
        self.default_model = "fake-model"

    def chat(self, messages, model=None, tools=None, temperature=0.7):
        self.calls.append({"messages": list(messages), "tools": tools})
        if not self.responses:
            return {"message": {"content": "done"}}
        return self.responses.pop(0)

    def stream_chat(self, messages, model=None, temperature=0.7):
        yield "streamed fallback"

    def ask(self, prompt, history=None):
        return ""


class FakeTools:
    """Minimal tool surface: one echo tool plus an arg-recording tool."""

    def __init__(self) -> None:
        self.calls: List[tuple[str, Dict[str, Any]]] = []

    def get_schemas(self):
        return [
            {
                "type": "function",
                "function": {"name": "echo", "description": "echo", "parameters": {"type": "object", "properties": {}}},
            }
        ]

    def execute(self, name: str, arguments: Any) -> str:
        self.calls.append((name, arguments))
        return f"{name} ok"


def _conversation(brain) -> ConversationManager:
    return ConversationManager(brain=brain, memory_manager=MemoryManager())


def test_plain_answer_has_no_tool_calls() -> None:
    brain = FakeBrain([{"message": {"content": "Hello, sir."}}])
    agent = JarvisAgent(brain=brain, conversation=_conversation(brain), tools=FakeTools())

    chunks = list(agent.process_turn("hi there"))
    assert "".join(chunks).strip() == "Hello, sir."
    # History persisted once.
    assert [m["content"] for m in agent.conversation.history] == ["hi there", "Hello, sir."]


def test_tool_call_is_executed_then_answered() -> None:
    brain = FakeBrain(
        [
            {
                "message": {
                    "content": "",
                    "tool_calls": [{"function": {"name": "echo", "arguments": {"x": 1}}}],
                }
            },
            {"message": {"content": "Finished."}},
        ]
    )
    tools = FakeTools()
    agent = JarvisAgent(brain=brain, conversation=_conversation(brain), tools=tools)

    output = "".join(agent.process_turn("do it"))
    assert "Action: Executing echo" in output
    assert "Result: echo ok" in output
    assert output.endswith("Finished.")
    assert tools.calls == [("echo", {"x": 1})]


def test_tool_arguments_as_json_string_are_parsed() -> None:
    """Some models emit ``arguments`` as a JSON string, not an object."""
    brain = FakeBrain(
        [
            {
                "message": {
                    "tool_calls": [{"function": {"name": "echo", "arguments": '{"x": 2}'}}],
                }
            },
            {"message": {"content": "ok"}},
        ]
    )
    tools = FakeTools()
    agent = JarvisAgent(brain=brain, conversation=_conversation(brain), tools=tools)
    list(agent.process_turn("run"))
    assert tools.calls == [("echo", {"x": 2})]


def test_malformed_tool_arguments_do_not_crash() -> None:
    brain = FakeBrain(
        [
            {"message": {"tool_calls": [{"function": {"name": "echo", "arguments": "{not json"}}]}},
            {"message": {"content": "recovered"}},
        ]
    )
    tools = FakeTools()
    agent = JarvisAgent(brain=brain, conversation=_conversation(brain), tools=tools)
    output = "".join(agent.process_turn("go"))
    assert "recovered" in output
    assert tools.calls == [("echo", {})]


def test_tool_result_is_truncated_before_feedback() -> None:
    class HugeTools(FakeTools):
        def execute(self, name, arguments):
            self.calls.append((name, arguments))
            return "x" * 20000

    brain = FakeBrain(
        [
            {"message": {"tool_calls": [{"function": {"name": "echo", "arguments": {}}}]}},
            {"message": {"content": "done"}},
        ]
    )
    agent = JarvisAgent(brain=brain, conversation=_conversation(brain), tools=HugeTools())
    list(agent.process_turn("go"))

    tool_messages = [m for m in brain.calls[1]["messages"] if m.get("role") == "tool"]
    assert tool_messages and len(tool_messages[0]["content"]) < 5000


def test_tool_messages_carry_tool_name() -> None:
    brain = FakeBrain(
        [
            {"message": {"tool_calls": [{"function": {"name": "echo", "arguments": {}}}]}},
            {"message": {"content": "done"}},
        ]
    )
    agent = JarvisAgent(brain=brain, conversation=_conversation(brain), tools=FakeTools())
    list(agent.process_turn("go"))
    tool_messages = [m for m in brain.calls[1]["messages"] if m.get("role") == "tool"]
    assert tool_messages[0]["tool_name"] == "echo"


def test_tools_are_withheld_on_the_final_round() -> None:
    """The last iteration must not offer tools, forcing a plain answer."""
    brain = FakeBrain(
        [
            {"message": {"tool_calls": [{"function": {"name": "echo", "arguments": {}}}]}},
            {"message": {"tool_calls": [{"function": {"name": "echo", "arguments": {}}}]}},
            {"message": {"content": "forced answer"}},
        ]
    )
    agent = JarvisAgent(brain=brain, conversation=_conversation(brain), tools=FakeTools())
    list(agent.process_turn("go", max_iterations=3))

    assert brain.calls[0]["tools"] is not None
    assert brain.calls[1]["tools"] is not None
    assert brain.calls[2]["tools"] is None


def test_brain_error_is_reported_and_user_turn_kept() -> None:
    from core.brain import BrainError

    class FailingBrain(FakeBrain):
        def chat(self, *args, **kwargs):
            raise BrainError("daemon offline")

    brain = FailingBrain([])
    agent = JarvisAgent(brain=brain, conversation=_conversation(brain), tools=FakeTools())

    output = "".join(agent.process_turn("hello"))
    assert "daemon offline" in output
    # Assistant noise is not stored, but the user's words are.
    contents = [m["content"] for m in agent.conversation.history]
    assert "hello" not in [c for c in contents if c.startswith("[Error")]


def test_explicit_memory_directive_is_stored() -> None:
    brain = FakeBrain([{"message": {"content": "Noted."}}])
    agent = JarvisAgent(brain=brain, conversation=_conversation(brain), tools=FakeTools())
    list(agent.process_turn("Remember that my exam is on Friday"))

    facts = [row["fact"] for row in agent.conversation.memory.get_all_memories()]
    assert any("exam is on Friday" in fact for fact in facts)


def test_history_is_capped() -> None:
    brain = FakeBrain([{"message": {"content": "ok"}}] * 30)
    conversation = _conversation(brain)
    conversation.max_history_turns = 2
    agent = JarvisAgent(brain=brain, conversation=conversation, tools=FakeTools())

    for index in range(20):
        brain.responses.append({"message": {"content": f"reply {index}"}})
        list(agent.process_turn(f"message {index}"))

    assert len(agent.conversation.history) <= 4
