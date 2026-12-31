"""Throw-away end-to-end check against the real local model."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.agent import JarvisAgent
from core.brain import JarvisBrain
from core.conversation import ConversationManager
from core.tools.registry import ToolRegistry

brain = JarvisBrain(autostart=True)
agent = JarvisAgent(brain=brain, conversation=ConversationManager(brain), tools=ToolRegistry())

print("=== TURN 1 (tool expected) ===")
for chunk in agent.process_turn("What is my battery level and RAM usage?"):
    print(chunk, end="")
print()

print("=== TURN 2 (follow-up, context) ===")
for chunk in agent.process_turn("And what time is it right now?"):
    print(chunk, end="")
print()

print("=== HISTORY ===")
for message in agent.conversation.history:
    print(f"  {message['role']}: {message['content'][:100]}")

print("=== MEMORY DB ===")
print("  stats:", agent.conversation.memory.db.stats())
