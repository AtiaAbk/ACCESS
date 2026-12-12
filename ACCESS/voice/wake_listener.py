"""Always-on Wake Word + Streaming STT Listener with Barge-in and Echo Guard."""

from __future__ import annotations

import difflib
import importlib.util
import re
import time

from config.loader import load_voice_config
from core.state_manager import AssistantMode, AssistantState, StateManager
from voice.tts_engine import TTSEngine


class WakeWordListener:
    """Microphone wake-word and speech-to-text listener."""

    def __init__(
        self,
        state_manager: StateManager | None = None,
        tts_engine: TTSEngine | None = None,
        language: str = "en-US",
    ):
        self.state = state_manager or StateManager()
        self.tts = tts_engine or TTSEngine(self.state)
        self.language = language

        self.cfg = load_voice_config()
        self._recognizer = None
        self._base_energy: float | None = None
        self._last_calibrated_at: float = 0.0

    @property
    def can_listen(self) -> bool:
        return (
            importlib.util.find_spec("speech_recognition") is not None
            and importlib.util.find_spec("pyaudio") is not None
        )

    def reload_config(self) -> None:
        self.cfg = load_voice_config()

    def parse_wake_utterance(self, transcript: str) -> tuple[bool, str]:
        """
        Determine if `transcript` starts with a configured wake word.
        Ignores mid-sentence 'access' (e.g., 'give me access to this file')
        and known non-wake idioms ('access denied').
        Returns (woke_up, trailing_command).
        """
        cleaned = " ".join((transcript or "").strip().split())
        if not cleaned:
            return (False, "")

        lower = cleaned.lower()
        ignored = [p.lower() for p in self.cfg.get("ignored_idiom_phrases", [])]
        if any(lower == idiom or lower.startswith(idiom + " ") for idiom in ignored):
            return (False, "")

        wake_words = sorted(
            [w.lower() for w in self.cfg.get("wake_words", ["access", "hey access"])],
            key=len,
            reverse=True,
        )
        fuzzy_variants = [w.lower() for w in self.cfg.get("fuzzy_wake_variants", ["axes", "excess"])]
        all_triggers = wake_words + fuzzy_variants

        # 1. Exact start-of-utterance match
        for trig in all_triggers:
            pattern = rf"^{re.escape(trig)}(?:[\s,.:;!?-]+(.*))?$"
            m = re.match(pattern, lower, re.IGNORECASE)
            if m:
                trailing = cleaned[len(trig):].lstrip(" ,.:;!?-")
                return (True, trailing.strip())

        # 2. Fuzzy match on first token (or "hey <token>") ONLY at the start
        tokens = cleaned.split()
        lower_tokens = lower.split()
        if not tokens:
            return (False, "")

        if lower_tokens[0] in {"hey", "hi", "ok", "okay", "hello", "yo"} and len(tokens) >= 2:
            candidate = lower_tokens[1].strip(",.:;!?")
            if difflib.get_close_matches(candidate, ["access"] + fuzzy_variants, n=1, cutoff=0.78):
                trailing = " ".join(tokens[2:]).lstrip(" ,.:;!?-")
                return (True, trailing.strip())
        elif not self.cfg.get("require_wake_at_start", True):
            for trig in wake_words:
                if re.search(rf"\b{re.escape(trig)}\b", lower):
                    return (True, "")
        else:
            first = lower_tokens[0].strip(",.:;!?")
            if difflib.get_close_matches(first, ["access"] + fuzzy_variants, n=1, cutoff=0.80):
                trailing = " ".join(tokens[1:]).lstrip(" ,.:;!?-")
                return (True, trailing.strip())

        return (False, "")

    def _get_recognizer(self):
        import speech_recognition as sr

        if self._recognizer is None:
            rec = sr.Recognizer()
            rec.dynamic_energy_threshold = True
            rec.pause_threshold = 0.55
            rec.non_speaking_duration = 0.30
            rec.phrase_threshold = 0.20
            self._recognizer = rec
        return self._recognizer

    def listen_once(self, timeout: float = 3.0, phrase_time_limit: float = 8.0, check_wake_alts: bool = False) -> str:
        """Capture and transcribe one spoken phrase (returns '' on timeout/silence)."""
        if not self.can_listen or self.state.mode != AssistantMode.VOICE:
            return ""

        import speech_recognition as sr

        rec = self._get_recognizer()
        try:
            with sr.Microphone() as source:
                now = time.monotonic()
                if (now - self._last_calibrated_at) > 60.0:
                    rec.adjust_for_ambient_noise(source, duration=0.35)
                    self._base_energy = rec.energy_threshold
                    self._last_calibrated_at = now

                # Lower sensitivity while speaking to prevent self-echo triggers
                if self.state.state == AssistantState.SPEAKING and self._base_energy:
                    rec.energy_threshold = self._base_energy * 2.2
                elif self._base_energy:
                    rec.energy_threshold = self._base_energy

                audio = rec.listen(source, timeout=timeout, phrase_time_limit=phrase_time_limit)
        except sr.WaitTimeoutError:
            return ""
        except Exception:
            return ""

        transcript = self._transcribe(rec, audio, check_wake_alts=check_wake_alts)
        if not transcript:
            return ""
        if self.tts.is_self_echo(transcript):
            return ""
        return transcript

    def _transcribe(self, recognizer, audio, check_wake_alts: bool = False) -> str:
        import speech_recognition as sr

        try:
            if check_wake_alts:
                raw = recognizer.recognize_google(audio, language=self.language, show_all=True)
                if isinstance(raw, dict) and raw.get("alternative"):
                    alts = [
                        str(item.get("transcript", "")).strip()
                        for item in raw["alternative"]
                        if item.get("transcript")
                    ]
                    for alt in alts:
                        woke, _ = self.parse_wake_utterance(alt)
                        if woke:
                            return alt
                    if alts:
                        return alts[0]
            else:
                text = recognizer.recognize_google(audio, language=self.language)
                if text:
                    return str(text).strip()
        except sr.UnknownValueError:
            pass
        except Exception:
            pass

        try:
            text = recognizer.recognize_sphinx(audio, language=self.language)
            return str(text).strip() if text else ""
        except Exception:
            return ""
