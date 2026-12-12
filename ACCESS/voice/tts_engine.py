"""Streaming, interruptible TTS engine with pre-cached acknowledgment audio."""

from __future__ import annotations

import hashlib
import platform
import queue
import random
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Iterable
from pathlib import Path

from config.loader import load_voice_config
from core.state_manager import AssistantState, StateManager


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+")
_RICH_TAG_RE = re.compile(r"\[/?[a-zA-Z0-9_ ]+\]")


class TTSEngine:
    """Female-voiced, sentence-streaming, barge-in-interruptible TTS engine."""

    def __init__(
        self,
        state_manager: StateManager | None = None,
        cache_dir: Path | None = None,
    ):
        self.state = state_manager or StateManager()
        cfg = load_voice_config()
        tts_cfg = cfg.get("tts", {})
        self.rate: int = int(tts_cfg.get("rate", 195))
        self.mac_female_voices: tuple[str, ...] = tuple(
            tts_cfg.get("mac_female_voices", ["Samantha", "Karen", "Moira", "Tessa"])
        )
        self.voice_id: str | None = (
            self._pick_mac_female_voice() if platform.system() == "Darwin" else None
        )
        self.acknowledgments: list[str] = list(
            cfg.get("acknowledgments", ["Yes Boss?", "Yes Ma'am?", "Yes, Atia?", "Ji Boss?", "Bolen."])
        )

        self.cache_dir = Path(
            cache_dir or (Path(__file__).resolve().parent.parent / "data" / "tts_cache")
        )
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._ack_cache: dict[str, Path] = {}

        self._proc_lock = threading.Lock()
        self._active_proc: subprocess.Popen | None = None
        self._queue: queue.Queue[tuple[str, int] | None] = queue.Queue()
        self._worker_thread: threading.Thread | None = None

        self.current_spoken_text: str = ""
        self.last_spoke_at: float = 0.0
        self._speaking = threading.Event()

        if platform.system() == "Darwin" and shutil.which("say") and shutil.which("afplay"):
            threading.Thread(
                target=self._precache_acknowledgments,
                name="access-tts-cache",
                daemon=True,
            ).start()

    @property
    def can_speak(self) -> bool:
        if platform.system() == "Darwin" and shutil.which("say"):
            return True
        if platform.system() == "Windows" and shutil.which("powershell"):
            return True
        if platform.system() == "Linux" and shutil.which("espeak"):
            return True
        return False

    @property
    def is_speaking(self) -> bool:
        return self._speaking.is_set() or not self._queue.empty()

    def _pick_mac_female_voice(self) -> str:
        try:
            res = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=2)
            available = {line.split()[0] for line in res.stdout.splitlines() if line.strip()}
            for candidate in self.mac_female_voices:
                if candidate in available:
                    return candidate
        except Exception:
            pass
        return "Samantha"

    def _precache_acknowledgments(self) -> None:
        for phrase in self.acknowledgments:
            digest = hashlib.sha1(f"{self.voice_id}:{phrase}".encode("utf-8")).hexdigest()[:12]
            out_path = self.cache_dir / f"ack_{digest}.aiff"
            if not out_path.exists():
                cmd = ["say", "-r", str(self.rate)]
                if self.voice_id:
                    cmd.extend(["-v", self.voice_id])
                cmd.extend(["-o", str(out_path), phrase])
                try:
                    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception:
                    continue
            self._ack_cache[phrase] = out_path

    @staticmethod
    def clean_for_speech(text: str) -> str:
        value = str(text or "")
        value = re.sub(r"```.*?```", " Code block omitted. ", value, flags=re.DOTALL)
        value = _RICH_TAG_RE.sub("", value)
        value = re.sub(r"[`*_#>]", "", value)
        value = re.sub(r"https?://\S+", "link", value)
        return re.sub(r"\s+", " ", value).strip()

    def play_acknowledgment(self) -> str:
        """Play a random pre-cached acknowledgment phrase with zero LLM delay."""
        phrase = random.choice(self.acknowledgments)
        cached = self._ack_cache.get(phrase)
        self.current_spoken_text = phrase
        self.last_spoke_at = time.monotonic()

        if cached and cached.exists() and shutil.which("afplay"):
            self._play_file_sync(cached)
        else:
            self._speak_chunk_sync(phrase, gen_id=self.state.generation_id)
        return phrase

    def speak(self, text: str, gen_id: int | None = None) -> None:
        """Speak text sentence-by-sentence (interruptible)."""
        cleaned = self.clean_for_speech(text)
        if not cleaned or not self.can_speak:
            return
        gid = self.state.generation_id if gen_id is None else gen_id
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(cleaned) if s.strip()]
        if not sentences:
            sentences = [cleaned]
        self.speak_stream(sentences, gen_id=gid)

    def speak_stream(self, chunks: Iterable[str], gen_id: int | None = None) -> None:
        """Stream and speak sentence chunks synchronously, aborting instantly on interrupt."""
        gid = self.state.generation_id if gen_id is None else gen_id
        self.state.set_state(AssistantState.SPEAKING)
        self._speaking.set()
        try:
            for chunk in chunks:
                if self.state.is_interrupted(gid):
                    break
                cleaned = self.clean_for_speech(chunk)
                if not cleaned:
                    continue
                self.current_spoken_text = cleaned
                self._speak_chunk_sync(cleaned, gen_id=gid)
                self.last_spoke_at = time.monotonic()
        finally:
            self._speaking.clear()
            if self.state.state == AssistantState.SPEAKING:
                self.state.set_state(AssistantState.IDLE)

    def stop_immediately(self) -> None:
        """Immediately halt active audio playback and clear queued utterances."""
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        with self._proc_lock:
            if self._active_proc is not None:
                try:
                    self._active_proc.terminate()
                except Exception:
                    pass
                self._active_proc = None
        self._speaking.clear()

    def is_self_echo(self, transcript: str) -> bool:
        """Reject transcripts that mirror what ACCESS is speaking / just spoke."""
        if not self.current_spoken_text:
            return False
        if not self.is_speaking and (time.monotonic() - self.last_spoke_at) > 4.0:
            return False
        heard_words = set(re.findall(r"[a-z0-9]+", (transcript or "").lower()))
        spoken_words = set(re.findall(r"[a-z0-9]+", self.current_spoken_text.lower()))
        if len(heard_words) < 2 or not spoken_words:
            return False
        overlap = len(heard_words & spoken_words) / len(heard_words)
        return overlap >= 0.55

    def _play_file_sync(self, path: Path) -> None:
        self._speaking.set()
        try:
            proc = subprocess.Popen(
                ["afplay", str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            with self._proc_lock:
                self._active_proc = proc
            proc.wait()
        finally:
            with self._proc_lock:
                self._active_proc = None
            self.last_spoke_at = time.monotonic()
            self._speaking.clear()

    def _speak_chunk_sync(self, text: str, gen_id: int) -> None:
        if self.state.is_interrupted(gen_id):
            return
        proc: subprocess.Popen | None = None
        try:
            if platform.system() == "Darwin":
                cmd = ["say", "-r", str(self.rate)]
                if self.voice_id:
                    cmd.extend(["-v", self.voice_id])
                cmd.append(text)
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif platform.system() == "Windows":
                escaped = text.replace('"', '`"').replace("'", "''")
                ps_cmd = (
                    "Add-Type -AssemblyName System.Speech; "
                    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                    "try { $s.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::Female) } catch {}; "
                    f"$s.Speak('{escaped}');"
                )
                proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-Command", ps_cmd],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            elif platform.system() == "Linux" and shutil.which("espeak"):
                proc = subprocess.Popen(["espeak", text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            if proc is None:
                return
            with self._proc_lock:
                self._active_proc = proc
            while proc.poll() is None:
                if self.state.is_interrupted(gen_id):
                    proc.terminate()
                    break
                time.sleep(0.03)
        except Exception:
            pass
        finally:
            with self._proc_lock:
                self._active_proc = None
