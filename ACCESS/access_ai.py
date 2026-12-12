"""Reusable Python SDK for integrating ACCESS AI into any external project.

Example:
    from access_ai import AccessAI

    ai = AccessAI()
    print(ai.ask("Explain microservices simply"))
    ai.teach("Always respond concisely in bullet points")
    ai.feedback("great")
"""

from __future__ import annotations

import sys
from pathlib import Path

_PACKAGE_DIR = Path(__file__).resolve().parent
if str(_PACKAGE_DIR) not in sys.path:
    sys.path.insert(0, str(_PACKAGE_DIR))

from core.engine import AccessEngine
from voice import VoiceService


class AccessAI:
    """High-level portable AI client backed by ACCESS's LLM, RL, and Knowledge base."""

    def __init__(self, speak: bool = False):
        self.engine = AccessEngine()
        self.voice = VoiceService() if speak else None

    def ask(self, prompt: str, speak: bool | None = None) -> str:
        """Send any question, instruction, or command to ACCESS and get a response."""
        response = self.engine.process(prompt)
        should_speak = (self.voice is not None) if speak is None else speak
        if should_speak:
            voice = self.voice or VoiceService()
            voice.speak(response)
        return response

    def teach(self, instruction: str) -> str:
        """Save a persistent instruction into Git-tracked ACCESS/knowledge/instructions.json."""
        entry = self.engine.knowledge.add(instruction)
        return f"Saved instruction #{entry['id']}: {entry['instruction']}"

    def knowledge(self) -> list[dict]:
        """Return all saved persistent instructions."""
        return self.engine.knowledge.list_all()

    def feedback(self, text: str) -> float | None:
        """Apply a reinforcement-learning reward signal ('good', 'wrong', etc.)."""
        return self.engine.rl.observe_turn(text)

    def rl_stats(self) -> str:
        """Return the current Reinforcement Learning Q-table summary."""
        return self.engine.rl.get_stats()

    def speak(self, text: str) -> bool:
        """Speak text aloud using ACCESS's female voice."""
        if self.voice is None:
            self.voice = VoiceService()
        return self.voice.speak(text)
