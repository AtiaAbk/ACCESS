"""Speech-to-text & typo auto-corrector for ACCESS.

Repairs common microphone transcription slips, phonetic homophones, and
user typing mistakes before intent routing and AI reasoning.
"""

from __future__ import annotations

import difflib
import re


_PHRASE_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bdark\s+mood\b", re.I), "dark mode"),
    (re.compile(r"\blight\s+mood\b", re.I), "light mode"),
    (re.compile(r"\bwhite\s+mood\b", re.I), "light mode"),
    (re.compile(r"\bbrigh?t?nes+\b", re.I), "brightness"),
    (re.compile(r"\btemprature\b|\btempereture\b", re.I), "temperature"),
    (re.compile(r"\bcalculater\b|\bcalcultor\b", re.I), "calculator"),
    (re.compile(r"\bscrenshot\b|\bscreenshoot\b", re.I), "screenshot"),
    (re.compile(r"\bintroduse\b", re.I), "introduce"),
    (re.compile(r"\byourslf\b|\byour\s+self\b", re.I), "yourself"),
    (re.compile(r"\bhe\s+is\s+injurious\b", re.I), "introduce yourself"),
    (re.compile(r"\bhey\s+(?:axis|excess|axes)\b", re.I), "hey access"),
    (re.compile(r"\bbye\s+(?:axis|excess|axes)\b", re.I), "bye access"),
)

_KNOWN_COMMANDS: tuple[str, ...] = (
    "introduce yourself",
    "who are you",
    "system health",
    "smart home",
    "security status",
    "turn on dark mode",
    "turn off dark mode",
    "turn on light mode",
    "maximum brightness",
    "minimum brightness",
    "increase volume",
    "decrease volume",
    "mute volume",
    "take a screenshot",
    "open calculator",
    "open terminal",
    "rl stats",
    "what did i teach you",
    "help",
    "status",
    "demo",
)


def correct_input(text: str) -> str:
    """Return a cleaned/corrected version of user text or voice transcript."""
    cleaned = " ".join((text or "").strip().split())
    if not cleaned:
        return ""

    for pattern, replacement in _PHRASE_REPLACEMENTS:
        cleaned = pattern.sub(replacement, cleaned)

    lower = cleaned.lower()
    # High-threshold fuzzy match only for short command-like utterances
    if len(lower) <= 32 and "?" not in lower:
        matches = difflib.get_close_matches(lower, _KNOWN_COMMANDS, n=1, cutoff=0.86)
        if matches:
            return matches[0]

    return cleaned
