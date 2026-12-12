"""Modern Stark-inspired Desktop GUI for ACCESS with female voice wake-word control.

Supports the full always-on voice state machine:
- STANDBY: listens silently in background for "Hey Access"
- ACTIVE: responds to spoken commands and speaks with a female voice
- "Bye Access": returns to STANDBY (stops responding, keeps listening)
- "Access, quit the program" / "Quit the program": shuts down completely
"""

from __future__ import annotations

import queue
import re
import threading
import tkinter as tk
from datetime import datetime
from tkinter import ttk

from core.engine import AccessEngine
from voice import VoiceError, VoiceService


_RICH_TAG_RE = re.compile(r"\[/?[a-zA-Z0-9_ ]+\]")


def _strip_rich(text: str) -> str:
    return _RICH_TAG_RE.sub("", text or "")


class AccessGUI:
    """Thread-safe Tkinter desktop interface for ACCESS."""

    COLORS = {
        "bg": "#090D16",
        "panel": "#111827",
        "card": "#162033",
        "border": "#23314D",
        "accent": "#38BDF8",
        "accent_hover": "#0EA5E9",
        "user_bubble": "#1D4ED8",
        "bot_bubble": "#151F32",
        "text": "#F8FAFC",
        "muted": "#94A3B8",
        "active": "#10B981",
        "standby": "#F59E0B",
        "danger": "#EF4444",
    }

    def __init__(self, root: tk.Tk | None = None, start_voice_listener: bool = True):
        self.root = root or tk.Tk()
        self.root.title("ACCESS — Adaptive Cognitive Companion")
        self.root.geometry("1120x740")
        self.root.minsize(880, 580)
        self.root.configure(bg=self.COLORS["bg"])

        self.engine = AccessEngine()
        self.voice = VoiceService()
        self.voice_output_enabled = True
        self.wake_listener_enabled = bool(start_voice_listener and self.voice.can_listen)
        self.assistant_active = False  # False = STANDBY ("Hey Access" wakes), True = ACTIVE

        self._stop_event = threading.Event()
        self._ui_queue: queue.Queue[tuple] = queue.Queue()
        self._wake_thread: threading.Thread | None = None

        self._build_ui()
        self._bind_shortcuts()
        self.root.protocol("WM_DELETE_WINDOW", self._shutdown)

        # Pre-warm Ollama availability in background
        threading.Thread(target=self.engine.local_llm.is_available, daemon=True).start()

        self._add_message(
            "assistant",
            "ACCESS is online. Type anytime, or say 'Hey Access' to wake voice mode, "
            "'Bye Access' for standby, and 'Access, quit the program' to exit completely.",
        )

        if self.wake_listener_enabled:
            self._start_wake_listener()
        self._update_status_pill()
        self._refresh_telemetry()
        self.root.after(80, self._drain_ui_queue)

    # ------------------------------------------------------------------ UI Layout
    def _build_ui(self) -> None:
        c = self.COLORS

        # Header
        header = tk.Frame(self.root, bg=c["panel"], height=64, highlightthickness=1, highlightbackground=c["border"])
        header.pack(fill="x", side="top")
        header.pack_propagate(False)

        title_box = tk.Frame(header, bg=c["panel"])
        title_box.pack(side="left", padx=20, pady=10)
        tk.Label(
            title_box, text="ACCESS", fg=c["accent"], bg=c["panel"],
            font=("SF Pro Display", 18, "bold")
        ).pack(side="left")
        tk.Label(
            title_box, text="  •  Cognitive Companion", fg=c["muted"], bg=c["panel"],
            font=("SF Pro Text", 12)
        ).pack(side="left", pady=(3, 0))

        controls = tk.Frame(header, bg=c["panel"])
        controls.pack(side="right", padx=18)

        self.status_pill = tk.Label(
            controls, text="● STANDBY", fg=c["standby"], bg=c["card"],
            font=("SF Pro Text", 11, "bold"), padx=12, pady=5
        )
        self.status_pill.pack(side="left", padx=(0, 10))

        self.wake_btn = tk.Button(
            controls,
            text="🎙️ Wake: ON" if self.wake_listener_enabled else "🎙️ Wake: OFF",
            command=self._toggle_wake_listener,
            bg=c["card"], fg=c["text"], activebackground=c["border"],
            activeforeground=c["text"], relief="flat", padx=10, pady=5, cursor="hand2",
            font=("SF Pro Text", 11),
        )
        self.wake_btn.pack(side="left", padx=(0, 8))

        self.speak_btn = tk.Button(
            controls,
            text="🔊 Voice: Female",
            command=self._toggle_voice_output,
            bg=c["card"], fg=c["text"], activebackground=c["border"],
            activeforeground=c["text"], relief="flat", padx=10, pady=5, cursor="hand2",
            font=("SF Pro Text", 11),
        )
        self.speak_btn.pack(side="left")

        # Main Body
        body = tk.Frame(self.root, bg=c["bg"])
        body.pack(fill="both", expand=True)

        # Sidebar
        sidebar = tk.Frame(body, bg=c["panel"], width=250, highlightthickness=1, highlightbackground=c["border"])
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        tk.Label(
            sidebar, text="QUICK ACTIONS", fg=c["muted"], bg=c["panel"],
            font=("SF Pro Text", 10, "bold")
        ).pack(anchor="w", padx=16, pady=(16, 8))

        actions = [
            ("⚡ System Health", "system health"),
            ("🏠 Smart Home", "smart home"),
            ("🧠 RL Policy Stats", "rl stats"),
            ("📚 Learned Rules", "what did i teach you"),
            ("🌟 Live Demo", "demo"),
            ("🧹 Clear Chat", "__clear__"),
        ]
        for label, cmd in actions:
            btn = tk.Button(
                sidebar, text=label, anchor="w",
                command=(self.clear_chat if cmd == "__clear__" else lambda q=cmd: self.submit_command(q)),
                bg=c["card"], fg=c["text"], activebackground=c["border"],
                activeforeground=c["accent"], relief="flat", padx=12, pady=8,
                cursor="hand2", font=("SF Pro Text", 11),
            )
            btn.pack(fill="x", padx=14, pady=4)

        # Telemetry Card
        tk.Label(
            sidebar, text="SYSTEM TELEMETRY", fg=c["muted"], bg=c["panel"],
            font=("SF Pro Text", 10, "bold")
        ).pack(anchor="w", padx=16, pady=(20, 6))

        self.telemetry_label = tk.Label(
            sidebar, text="Sampling...", justify="left", anchor="nw",
            fg=c["text"], bg=c["card"], padx=12, pady=10,
            font=("SF Mono", 10),
        )
        self.telemetry_label.pack(fill="x", padx=14, pady=4)

        tk.Label(
            sidebar,
            text="Voice Commands:\n• 'Hey Access' → Wake\n• 'Bye Access' → Standby\n• 'Quit the program' → Exit",
            justify="left", fg=c["muted"], bg=c["panel"],
            font=("SF Pro Text", 10),
        ).pack(side="bottom", anchor="w", padx=16, pady=14)

        # Chat Column
        chat_col = tk.Frame(body, bg=c["bg"])
        chat_col.pack(side="right", fill="both", expand=True)

        self.chat_text = tk.Text(
            chat_col, bg=c["bg"], fg=c["text"], wrap="word",
            relief="flat", padx=22, pady=16, state="disabled",
            font=("SF Pro Text", 13), spacing3=6, cursor="arrow",
        )
        scrollbar = ttk.Scrollbar(chat_col, command=self.chat_text.yview)
        self.chat_text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.chat_text.pack(fill="both", expand=True)

        self.chat_text.tag_configure("user_name", foreground=c["accent"], font=("SF Pro Text", 11, "bold"))
        self.chat_text.tag_configure("bot_name", foreground=c["active"], font=("SF Pro Text", 11, "bold"))
        self.chat_text.tag_configure("meta", foreground=c["muted"], font=("SF Pro Text", 10))
        self.chat_text.tag_configure("msg_body", foreground=c["text"], font=("SF Pro Text", 13))

        # Input Bar
        input_bar = tk.Frame(chat_col, bg=c["panel"], height=64, highlightthickness=1, highlightbackground=c["border"])
        input_bar.pack(fill="x", side="bottom")
        input_bar.pack_propagate(False)

        self.entry = tk.Entry(
            input_bar, bg=c["card"], fg=c["text"], insertbackground=c["accent"],
            relief="flat", font=("SF Pro Text", 13),
        )
        self.entry.pack(side="left", fill="both", expand=True, padx=(16, 10), pady=12, ipady=6)
        self.entry.focus_set()

        self.mic_btn = tk.Button(
            input_bar, text="🎙️", command=self.listen_once,
            bg=c["card"], fg=c["text"], activebackground=c["border"],
            relief="flat", padx=12, pady=6, cursor="hand2", font=("SF Pro Text", 13),
        )
        self.mic_btn.pack(side="left", padx=(0, 8), pady=12)

        self.send_btn = tk.Button(
            input_bar, text="Send", command=self._submit_from_entry,
            bg=c["accent"], fg="#04101E", activebackground=c["accent_hover"],
            relief="flat", padx=18, pady=6, cursor="hand2", font=("SF Pro Text", 12, "bold"),
        )
        self.send_btn.pack(side="right", padx=(0, 16), pady=12)

    def _bind_shortcuts(self) -> None:
        self.entry.bind("<Return>", lambda _e: self._submit_from_entry())
        self.root.bind("<Escape>", lambda _e: self.entry.focus_set())

    # ------------------------------------------------------------------ Helpers
    def _update_status_pill(self) -> None:
        c = self.COLORS
        if not self.wake_listener_enabled:
            self.status_pill.configure(text="● VOICE OFF (Text Ready)", fg=c["muted"])
        elif self.assistant_active:
            self.status_pill.configure(text="● ACTIVE (Listening)", fg=c["active"])
        else:
            self.status_pill.configure(text="● STANDBY ('Hey Access')", fg=c["standby"])

    def _add_message(self, sender: str, text: str) -> None:
        clean = _strip_rich(text)
        stamp = datetime.now().strftime("%I:%M %p")
        self.chat_text.configure(state="normal")
        if sender == "user":
            self.chat_text.insert("end", f"You  ", "user_name")
            self.chat_text.insert("end", f"{stamp}\n", "meta")
        else:
            self.chat_text.insert("end", f"ACCESS  ", "bot_name")
            self.chat_text.insert("end", f"{stamp}\n", "meta")
        self.chat_text.insert("end", f"{clean}\n\n", "msg_body")
        self.chat_text.configure(state="disabled")
        self.chat_text.see("end")

    def clear_chat(self) -> None:
        self.chat_text.configure(state="normal")
        self.chat_text.delete("1.0", "end")
        self.chat_text.configure(state="disabled")

    def _speak_if_enabled(self, text: str) -> None:
        if self.voice_output_enabled and self.voice.can_speak:
            self.voice.speak(text)

    # ------------------------------------------------------------------ Command Processing
    def _submit_from_entry(self) -> None:
        cmd = self.entry.get().strip()
        if not cmd:
            return
        self.entry.delete(0, "end")
        self.submit_command(cmd)

    def submit_command(self, command: str, from_voice: bool = False) -> None:
        if VoiceService.is_quit_phrase(command):
            self._handle_quit_program()
            return
        if from_voice and VoiceService.is_sleep_phrase(command):
            self.assistant_active = False
            self._update_status_pill()
            msg = "Going on standby. Say 'Hey Access' when you need me."
            self._add_message("assistant", msg)
            self._speak_if_enabled(msg)
            return

        self._add_message("user", command)
        threading.Thread(
            target=self._run_engine_worker,
            args=(command, from_voice),
            daemon=True,
        ).start()

    def _run_engine_worker(self, command: str, from_voice: bool) -> None:
        response = self.engine.process(command)
        self._ui_queue.put(("response", response, from_voice))

    def listen_once(self) -> None:
        if not self.voice.can_listen:
            self._add_message("assistant", "Microphone support is unavailable.")
            return
        self.assistant_active = True
        self._update_status_pill()

        def _worker():
            try:
                transcript = self.voice.listen(timeout=6.0, phrase_time_limit=10.0)
                self._ui_queue.put(("voice_transcript", transcript))
            except VoiceError as err:
                self._ui_queue.put(("info", str(err)))

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------------ Wake-Word Loop
    def _toggle_wake_listener(self) -> None:
        if not self.voice.can_listen:
            self._add_message("assistant", "Microphone support is unavailable.")
            return
        self.wake_listener_enabled = not self.wake_listener_enabled
        if self.wake_listener_enabled:
            self.wake_btn.configure(text="🎙️ Wake: ON")
            self._start_wake_listener()
        else:
            self.wake_btn.configure(text="🎙️ Wake: OFF")
            self.assistant_active = False
        self._update_status_pill()

    def _toggle_voice_output(self) -> None:
        self.voice_output_enabled = not self.voice_output_enabled
        self.speak_btn.configure(
            text="🔊 Voice: Female" if self.voice_output_enabled else "🔇 Voice: Muted"
        )
        if not self.voice_output_enabled:
            self.voice.stop()

    def _start_wake_listener(self) -> None:
        if self._wake_thread and self._wake_thread.is_alive():
            return
        self._wake_thread = threading.Thread(
            target=self._wake_loop_worker,
            name="access-wake-listener",
            daemon=True,
        )
        self._wake_thread.start()

    def _wake_loop_worker(self) -> None:
        while not self._stop_event.is_set() and self.wake_listener_enabled:
            self.voice.wait_until_done(cooldown=0.45)
            if self._stop_event.is_set() or not self.wake_listener_enabled:
                break
            try:
                if not self.assistant_active:
                    woke, trailing = self.voice.listen_for_wake_word(timeout=2.5, phrase_time_limit=4.0)
                    if not woke or self.voice.is_self_echo(trailing):
                        continue
                    if VoiceService.is_quit_phrase(trailing):
                        self._ui_queue.put(("quit_program",))
                        return
                    self._ui_queue.put(("wake", trailing))
                else:
                    spoken = self.voice.listen(timeout=4.0, phrase_time_limit=9.0)
                    if self.voice.is_self_echo(spoken):
                        continue
                    self._ui_queue.put(("voice_transcript", spoken))
            except VoiceError:
                continue
            except Exception:
                continue

    # ------------------------------------------------------------------ Queue & Lifecycle
    def _drain_ui_queue(self) -> None:
        while True:
            try:
                item = self._ui_queue.get_nowait()
            except queue.Empty:
                break

            kind = item[0]
            if kind == "response":
                _, response, from_voice = item
                self._add_message("assistant", response)
                if from_voice or self.voice_output_enabled:
                    self._speak_if_enabled(response)
                if not self.engine.running:
                    self._shutdown()
                    return
            elif kind == "wake":
                _, trailing = item
                self.assistant_active = True
                self._update_status_pill()
                if trailing:
                    self.submit_command(trailing, from_voice=True)
                else:
                    msg = "Yes, I'm listening."
                    self._add_message("assistant", msg)
                    self._speak_if_enabled(msg)
            elif kind == "voice_transcript":
                _, transcript = item
                self.submit_command(transcript, from_voice=True)
            elif kind == "info":
                _, msg = item
                self._add_message("assistant", msg)
            elif kind == "telemetry":
                _, txt = item
                self.telemetry_label.configure(text=txt)
            elif kind == "quit_program":
                self._handle_quit_program()
                return

        if not self._stop_event.is_set():
            self.root.after(80, self._drain_ui_queue)

    def _refresh_telemetry(self) -> None:
        def _sample():
            try:
                snap = self.engine.monitor.snapshot()
                bat = f"{snap.battery_percent:.0f}%" if snap.battery_percent is not None else "AC"
                rules = len(self.engine.knowledge.list_all())
                sec = getattr(self.engine.smart_home, "security_mode", "Disarmed")
                txt = (
                    f"CPU:      {snap.cpu_percent:.0f}%\n"
                    f"RAM:      {snap.memory_percent:.0f}%\n"
                    f"Battery:  {bat}\n"
                    f"Security: {sec}\n"
                    f"Rules:    {rules} saved"
                )
                self._ui_queue.put(("telemetry", txt))
            except Exception:
                pass

        # Sample in background so UI stays silky smooth
        threading.Thread(target=_sample, daemon=True).start()
        if not self._stop_event.is_set():
            self.root.after(5000, self._refresh_telemetry)

    def _handle_quit_program(self) -> None:
        msg = "Shutting down ACCESS. Goodbye."
        self._add_message("assistant", msg)
        self._speak_if_enabled(msg)
        self.root.after(900, self._shutdown)

    def _shutdown(self) -> None:
        self._stop_event.set()
        self.wake_listener_enabled = False
        self.engine.running = False
        try:
            self.voice.stop()
        except Exception:
            pass
        try:
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> None:
        self.root.mainloop()


def start_gui() -> None:
    AccessGUI().run()


if __name__ == "__main__":
    start_gui()
