"""Optional offline speech recognition and text-to-speech services."""

from __future__ import annotations

import importlib.util
import queue
import re
import threading


import platform
import shutil
import subprocess
import time


class VoiceError(RuntimeError):
    """Base class for recoverable voice errors."""


class VoiceUnavailable(VoiceError):
    """The required voice backend or audio device is unavailable."""


class VoiceTimeout(VoiceError):
    """No speech started before the listening timeout."""


class VoiceNotUnderstood(VoiceError):
    """Audio was captured, but it could not be transcribed."""


class VoiceService:
    """Provide offline microphone transcription and queued speech output."""

    FEMALE_MAC_VOICES = ("Samantha", "Karen", "Moira", "Tessa", "Kathy")

    def __init__(
        self,
        language: str = "en-US",
        rate: int = 185,
        volume: float = 1.0,
        voice_id: str | None = None,
        microphone_index: int | None = None,
    ):
        self.language = language
        self.rate = rate
        self.volume = max(0.0, min(1.0, volume))
        if voice_id is None and platform.system() == "Darwin":
            voice_id = self._default_mac_female_voice()
        self.voice_id = voice_id
        self.microphone_index = microphone_index
        self._speech_queue: queue.Queue[str | None] = queue.Queue()
        self._speech_thread: threading.Thread | None = None
        self._thread_lock = threading.Lock()
        self._speaking = threading.Event()
        self.last_spoken_text: str = ""
        self.last_spoke_at: float = 0.0
        self._speech_proc: subprocess.Popen | None = None
        self._recognizer = None
        self._last_calibrated_at: float = 0.0

    @property
    def is_speaking(self) -> bool:
        return self._speaking.is_set() or not self._speech_queue.empty()

    def wait_until_done(self, timeout: float = 20.0, cooldown: float = 0.4) -> None:
        """Block until queued speech finishes plus a short echo-tail cooldown."""
        deadline = time.monotonic() + timeout
        while self.is_speaking and time.monotonic() < deadline:
            time.sleep(0.05)
        if cooldown > 0:
            time.sleep(cooldown)

    def is_self_echo(self, transcript: str) -> bool:
        """Return True if transcript closely matches what ACCESS just spoke aloud."""
        if not self.last_spoken_text or (time.monotonic() - self.last_spoke_at) > 12.0:
            return False
        heard_words = set(re.findall(r"[a-z0-9]+", (transcript or "").lower()))
        spoken_words = set(re.findall(r"[a-z0-9]+", self.last_spoken_text.lower()))
        if len(heard_words) < 3 or not spoken_words:
            return False
        overlap = len(heard_words & spoken_words) / len(heard_words)
        return overlap >= 0.60

    @classmethod
    def _default_mac_female_voice(cls) -> str:
        try:
            res = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=2)
            available = {line.split()[0] for line in res.stdout.splitlines() if line.strip()}
            for candidate in cls.FEMALE_MAC_VOICES:
                if candidate in available:
                    return candidate
        except Exception:
            pass
        return "Samantha"

    @property
    def can_listen(self) -> bool:
        return (
            importlib.util.find_spec("speech_recognition") is not None
            and importlib.util.find_spec("pyaudio") is not None
        )

    @property
    def can_speak(self) -> bool:
        if importlib.util.find_spec("pyttsx3") is not None:
            return True
        if platform.system() == "Darwin" and shutil.which("say"):
            return True
        if platform.system() == "Windows" and shutil.which("powershell"):
            return True
        if platform.system() == "Linux" and shutil.which("espeak"):
            return True
        return False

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

    def _capture_audio(self, timeout: float, phrase_time_limit: float):
        import speech_recognition as sr

        recognizer = self._get_recognizer()
        with sr.Microphone(device_index=self.microphone_index) as source:
            now = time.monotonic()
            if (now - self._last_calibrated_at) > 60.0:
                recognizer.adjust_for_ambient_noise(source, duration=0.35)
                self._last_calibrated_at = now
            return recognizer, recognizer.listen(
                source,
                timeout=timeout,
                phrase_time_limit=phrase_time_limit,
            )

    def _transcribe(self, recognizer, audio, check_wake_alternatives: bool = False) -> str:
        """Prefer Google STT (including top alternatives for wake words); fallback to PocketSphinx."""
        import speech_recognition as sr

        try:
            if check_wake_alternatives:
                raw = recognizer.recognize_google(audio, language=self.language, show_all=True)
                if isinstance(raw, dict) and raw.get("alternative"):
                    alts = [
                        str(item.get("transcript", "")).strip()
                        for item in raw["alternative"]
                        if item.get("transcript")
                    ]
                    for alt in alts:
                        woke, _ = self.extract_wake_command(alt)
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

    def listen(self, timeout: float = 5, phrase_time_limit: float = 10) -> str:
        """Capture one phrase and transcribe it accurately (Google online -> PocketSphinx offline)."""

        if not self.can_listen:
            raise VoiceUnavailable(
                "Offline microphone support is not installed. Reinstall the project requirements."
            )

        import speech_recognition as sr

        try:
            recognizer, audio = self._capture_audio(timeout, phrase_time_limit)
        except sr.WaitTimeoutError as error:
            raise VoiceTimeout("I didn't hear anything. Please try again.") from error
        except (AttributeError, OSError) as error:
            raise VoiceUnavailable(
                "No working microphone was found. Check the device and microphone permission."
            ) from error

        transcript = self._transcribe(recognizer, audio, check_wake_alternatives=True)
        if not transcript:
            raise VoiceNotUnderstood("I couldn't understand that. Please try again.")
        return transcript

    _WAKE_PATTERN = re.compile(
        r"(?:^|\b)(?:hey|hi|ok|okay|hello|yo)?\s*(?:access|excess|axes|অ্যাক্সেস|একসেস|এক্সেস)\b[\s,.:;!?-]*(.*)$",
        re.IGNORECASE,
    )
    _SLEEP_PATTERN = re.compile(
        r"\b(?:ok|okay)?\s*(?:access|excess)\s+(?:bye|sleep|standby)\b"
        r"|\b(?:bye|goodbye|good\s+bye|sleep|standby)\s+(?:access|excess)\b"
        r"|ওকে\s+অ্যাক্সেস\s+বাই|অ্যাক্সেস\s+বাই",
        re.IGNORECASE,
    )
    _QUIT_PATTERN = re.compile(
        r"\b(?:access[, ]+)?(?:quit|exit|close|turn\s+off|terminate|shut\s*down)\s+(?:the\s+)?(?:program|application|app|yourself|access)\b"
        r"|প্রোগ্রামটা?\s*বন্ধ\s*করো",
        re.IGNORECASE,
    )

    @classmethod
    def extract_wake_command(cls, transcript: str) -> tuple[bool, str]:
        """
        Check whether a transcript starts with a 'Hey ACCESS' wake phrase.
        Returns (woke_up, trailing_command).
        """
        cleaned = " ".join((transcript or "").strip().split())
        if not cleaned:
            return (False, "")
        match = cls._WAKE_PATTERN.match(cleaned)
        if not match:
            return (False, "")
        trailing = (match.group(1) or "").strip()
        return (True, trailing)

    @classmethod
    def is_sleep_phrase(cls, transcript: str) -> bool:
        """Return True if the user said 'Bye Access' / standby phrase."""
        cleaned = " ".join((transcript or "").strip().split())
        return bool(cleaned and cls._SLEEP_PATTERN.search(cleaned))

    @classmethod
    def is_quit_phrase(cls, transcript: str) -> bool:
        """Return True if the user said 'Quit the program' / 'Access, quit the program'."""
        cleaned = " ".join((transcript or "").strip().split())
        return bool(cleaned and cls._QUIT_PATTERN.search(cleaned))

    def listen_for_wake_word(self, timeout: float = 2.5, phrase_time_limit: float = 4.0) -> tuple[bool, str]:
        """Listen briefly and return (True, trailing_command) if 'Hey ACCESS' is heard."""
        if not self.can_listen:
            raise VoiceUnavailable(
                "Microphone support is not installed. Reinstall the project requirements."
            )

        import speech_recognition as sr

        try:
            recognizer, audio = self._capture_audio(timeout, phrase_time_limit)
        except sr.WaitTimeoutError:
            return (False, "")
        except (AttributeError, OSError) as error:
            raise VoiceUnavailable(
                "No working microphone was found. Check the device and microphone permission."
            ) from error

        transcript = self._transcribe(recognizer, audio, check_wake_alternatives=True)
        if not transcript:
            return (False, "")
        return self.extract_wake_command(transcript)

    def speak(self, text: str) -> bool:
        """Queue text for non-blocking offline speech output."""

        if not self.can_speak:
            return False
        spoken_text = self._prepare_for_speech(text)
        if not spoken_text:
            return False
        self.last_spoken_text = spoken_text
        self._ensure_speech_worker()
        self._speech_queue.put(spoken_text)
        return True

    def configure(
        self,
        *,
        language: str | None = None,
        rate: int | None = None,
        volume: float | None = None,
        voice_id: str | None = None,
        microphone_index: int | None = None,
    ) -> None:
        """Apply voice preferences used by future listen/speak operations."""

        if language:
            self.language = language
        if rate is not None:
            self.rate = max(80, min(320, int(rate)))
        if volume is not None:
            self.volume = max(0.0, min(1.0, float(volume)))
        self.voice_id = voice_id or None
        self.microphone_index = microphone_index

    def microphones(self) -> list[tuple[int, str]]:
        if not self.can_listen:
            return []
        try:
            import speech_recognition as sr

            return list(enumerate(sr.Microphone.list_microphone_names()))
        except Exception:
            return []

    def voices(self) -> list[tuple[str, str]]:
        if not self.can_speak:
            return []
        try:
            import pyttsx3

            engine = pyttsx3.init()
            voices = [
                (str(item.id), str(getattr(item, "name", item.id)))
                for item in engine.getProperty("voices")
            ]
            engine.stop()
            return voices
        except Exception:
            if platform.system() == "Darwin":
                try:
                    result = subprocess.run(["say", "-v", "?"], capture_output=True, text=True)
                    voices = []
                    for line in result.stdout.strip().splitlines():
                        parts = line.split()
                        if parts:
                            voices.append((parts[0], parts[0]))
                    return voices
                except Exception:
                    pass
            return []

    def stop(self) -> None:
        """Discard queued speech, interrupt active TTS immediately, and stop worker."""

        while True:
            try:
                self._speech_queue.get_nowait()
            except queue.Empty:
                break
        if self._speech_proc is not None:
            try:
                self._speech_proc.terminate()
            except Exception:
                pass
            self._speech_proc = None
        if self._speech_thread and self._speech_thread.is_alive():
            self._speech_queue.put(None)

    def _ensure_speech_worker(self) -> None:
        with self._thread_lock:
            if self._speech_thread and self._speech_thread.is_alive():
                return
            self._speech_thread = threading.Thread(
                target=self._speech_worker,
                name="access-speech",
                daemon=True,
            )
            self._speech_thread.start()

    def _speech_worker(self) -> None:
        engine = None
        try:
            import pyttsx3

            engine = pyttsx3.init()
        except Exception:
            engine = None

        while True:
            text = self._speech_queue.get()
            if text is None:
                self._speaking.clear()
                if engine is not None:
                    try:
                        engine.stop()
                    except Exception:
                        pass
                return

            self._speaking.set()
            try:
                self._speak_text(engine, text)
            finally:
                self.last_spoke_at = time.monotonic()
                self._speaking.clear()

    def _speak_text(self, engine, text: str) -> None:
        """Execute speech synthesis synchronously for a single utterance."""
        if True:
            # Backend 1: pyttsx3
            if engine is not None:
                try:
                    engine.setProperty("rate", self.rate)
                    engine.setProperty("volume", self.volume)
                    if self.voice_id:
                        engine.setProperty("voice", self.voice_id)
                    engine.say(text)
                    engine.runAndWait()
                    return
                except Exception:
                    pass

            # Backend 2: native macOS say command (interruptible via Popen)
            if platform.system() == "Darwin":
                try:
                    cmd = ["say"]
                    if self.rate:
                        cmd.extend(["-r", str(self.rate)])
                    if self.voice_id:
                        cmd.extend(["-v", self.voice_id])
                    cmd.append(text)
                    self._speech_proc = subprocess.Popen(
                        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                    )
                    self._speech_proc.wait()
                    self._speech_proc = None
                    return
                except Exception:
                    self._speech_proc = None
                    pass

            # Backend 3: Windows PowerShell speech (female voice preferred)
            if platform.system() == "Windows":
                try:
                    escaped = text.replace('"', '`"').replace("'", "''")
                    ps_cmd = (
                        "Add-Type -AssemblyName System.Speech; "
                        "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                        "try { $synth.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::Female) } catch {}; "
                        f"$synth.Speak('{escaped}');"
                    )
                    subprocess.run(
                        ["powershell", "-NoProfile", "-Command", ps_cmd],
                        check=True,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    return
                except Exception:
                    pass

            # Backend 4: Linux espeak
            if platform.system() == "Linux":
                try:
                    subprocess.run(["espeak", text], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return
                except Exception:
                    pass

    @staticmethod
    def _prepare_for_speech(text: str) -> str:
        """Remove visual formatting and bound unusually long responses."""

        value = str(text or "")
        value = re.sub(r"```.*?```", " Code block omitted. ", value, flags=re.DOTALL)
        value = re.sub(r"\[/?[a-zA-Z0-9_ ]+\]", "", value)
        value = re.sub(r"[`*_#>]", "", value)
        value = re.sub(r"https?://\S+", "link", value)
        value = re.sub(r"\s+", " ", value).strip()
        if len(value) > 600:
            value = value[:597].rsplit(" ", 1)[0] + "..."
        return value
