"""Rule-based CommandRouter for ACCESS (mode switches, quit, and fast local commands).

Runs BEFORE the LLM so mode switches, quit commands, and known desktop
actions execute instantaneously and deterministically.
"""

from __future__ import annotations

import difflib
import re

from config.loader import load_voice_config
from core.router import Intent, IntentRouter


class CommandRouter:
    """High-priority rule-based router wrapping IntentRouter."""

    def __init__(self):
        self.cfg = load_voice_config()
        self.intent_router = IntentRouter()

    def reload_config(self) -> None:
        self.cfg = load_voice_config()

    @staticmethod
    def _norm(text: str) -> str:
        return " ".join((text or "").strip().lower().split())

    def match_mode_switch(self, text: str) -> str | None:
        """Return 'to_text' or 'to_voice' if text is a mode-switch command."""
        cleaned = self._norm(text).strip(".,!?")
        if not cleaned:
            return None

        modes = self.cfg.get("mode_switch_phrases", {})
        to_text = [self._norm(p) for p in modes.get("to_text", [])]
        to_voice = [self._norm(p) for p in modes.get("to_voice", [])]

        if cleaned in to_text or difflib.get_close_matches(cleaned, to_text, n=1, cutoff=0.84):
            return "to_text"
        if cleaned in to_voice or difflib.get_close_matches(cleaned, to_voice, n=1, cutoff=0.84):
            return "to_voice"
        return None

    def is_quit_command(self, text: str, from_voice: bool = False) -> bool:
        """Return True if text matches a configured quit phrase."""
        cleaned = self._norm(text).strip(".,!?")
        if not cleaned:
            return False

        quit_phrases = [self._norm(p) for p in self.cfg.get("quit_phrases", [])]
        if cleaned in quit_phrases or any(p in cleaned for p in quit_phrases):
            return True
        if difflib.get_close_matches(cleaned, quit_phrases, n=1, cutoff=0.84):
            return True

        if not from_voice:
            text_quits = [self._norm(p) for p in self.cfg.get("text_only_quit_phrases", ["quit", "exit", "close program"])]
            if cleaned in text_quits:
                return True

        # Regex safety net for Bangla / English variations
        if re.search(
            r"\b(?:access[, ]+)?(?:quit|exit|close|turn\s+off|shut\s*down)\s+(?:the\s+)?(?:program|yourself|app|access)\b",
            cleaned,
        ):
            return True
        if "প্রোগ্রাম" in cleaned and "বন্ধ" in cleaned:
            return True
        return False

    def route(self, text: str, from_voice: bool = False) -> Intent:
        """Route mode switches, quit commands, and known deterministic commands."""
        if self.is_quit_command(text, from_voice=from_voice):
            return Intent("quit_program", confidence=1.0)

        mode_action = self.match_mode_switch(text)
        if mode_action == "to_text":
            return Intent("mode_text", confidence=1.0)
        if mode_action == "to_voice":
            return Intent("mode_voice", confidence=1.0)

        return self.intent_router.route(text)
