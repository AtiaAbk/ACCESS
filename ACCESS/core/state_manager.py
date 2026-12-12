"""Thread-safe state machine for ACCESS: IDLE -> LISTENING -> THINKING -> SPEAKING."""

from __future__ import annotations

import threading
from enum import Enum


class AssistantMode(str, Enum):
    VOICE = "VOICE"
    TEXT = "TEXT"


class AssistantState(str, Enum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"


class StateManager:
    """Manage operating mode (VOICE/TEXT), lifecycle state, and barge-in interrupts."""

    def __init__(self, initial_mode: AssistantMode = AssistantMode.VOICE):
        self._lock = threading.RLock()
        self._mode: AssistantMode = initial_mode
        self._state: AssistantState = AssistantState.IDLE
        self.awake: bool = False  # True when actively engaged after wake word
        self.interrupt_event = threading.Event()
        self.shutdown_event = threading.Event()
        self.generation_id: int = 0

    @property
    def mode(self) -> AssistantMode:
        with self._lock:
            return self._mode

    @property
    def state(self) -> AssistantState:
        with self._lock:
            return self._state

    def set_mode(self, mode: AssistantMode) -> None:
        with self._lock:
            self._mode = mode
            if mode == AssistantMode.TEXT:
                self.awake = False

    def set_state(self, state: AssistantState) -> None:
        with self._lock:
            self._state = state

    def start_turn(self) -> int:
        """Begin a new response generation and clear any stale interrupt."""
        with self._lock:
            self.interrupt_event.clear()
            self.generation_id += 1
            return self.generation_id

    def is_interrupted(self, gen_id: int | None = None) -> bool:
        with self._lock:
            if self.interrupt_event.is_set() or self.shutdown_event.is_set():
                return True
            if gen_id is not None and gen_id != self.generation_id:
                return True
            return False

    def request_barge_in(self) -> int:
        """Interrupt active THINKING/SPEAKING immediately and advance generation_id."""
        with self._lock:
            self.interrupt_event.set()
            self.generation_id += 1
            self._state = AssistantState.LISTENING
            self.awake = True
            return self.generation_id

    def request_shutdown(self) -> None:
        with self._lock:
            self.interrupt_event.set()
            self.shutdown_event.set()
            self._state = AssistantState.IDLE
            self.awake = False
