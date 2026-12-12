"""Configuration loaders for editable prompts and voice/command rules."""

from __future__ import annotations

import json
from pathlib import Path

CONFIG_DIR = Path(__file__).resolve().parent
VOICE_CONFIG_PATH = CONFIG_DIR / "voice_config.json"
SYSTEM_PROMPT_PATH = CONFIG_DIR / "system_prompt.txt"


def load_voice_config(path: Path | None = None) -> dict:
    target = path or VOICE_CONFIG_PATH
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return {
            "wake_words": ["access", "hey access"],
            "fuzzy_wake_variants": ["axes", "excess"],
            "require_wake_at_start": True,
            "ignored_idiom_phrases": ["access denied"],
            "acknowledgments": ["Yes Boss?", "Yes Ma'am?", "Yes, Atia?", "Ji Boss?", "Bolen."],
            "mode_switch_phrases": {
                "to_text": ["ok access bye", "okay access bye", "access bye"],
                "to_voice": ["activate voice", "turn on voice", "voice on"],
            },
            "quit_phrases": ["access quit the program", "access exit", "quit the program"],
            "text_only_quit_phrases": ["quit", "exit", "close program"],
            "tts": {"mac_female_voices": ["Samantha", "Karen"], "rate": 195},
        }


def load_system_prompt(path: Path | None = None) -> str:
    target = path or SYSTEM_PROMPT_PATH
    try:
        text = target.read_text(encoding="utf-8").strip()
        if text:
            return text
    except Exception:
        pass
    return (
        "You are ACCESS, a chill, smart female-voiced desktop assistant for your boss Atia. "
        "Reply in 1-2 short natural sentences matching the user's language (English, Bangla, or Banglish)."
    )
