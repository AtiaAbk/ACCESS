"""Modern Stark-inspired Desktop GUI for ACCESS.

Features:
- Simultaneous VOICE mode + text input at startup
- Instant pre-cached female acknowledgments ("Yes Boss?", "Yes Ma'am?", etc.)
- Barge-in interrupt while ACCESS is speaking TTS
- Rule-based VOICE <-> TEXT switching ("OK Access bye" / "activate voice")
- Clean full exit ("Access quit the program" / "quit" / "exit")
"""

from __future__ import annotations

import queue
import re
import threading
import tkinter as tk
from datetime import datetime
from tkinter import ttk

from core.engine import AccessEngine
from core.state_manager import AssistantMode, AssistantState
from voice.tts_engine import TTSEngine
from voice.wake_listener import WakeWordListener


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
        "text": "#F8FAFC",
        "muted": "#94A3B8",
        "active": "#10B981",
        "standby": "#F59E0B",
        "danger": "#EF4444",
    }

    def __init__(self, root: tk.Tk | None = None, start_voice_listener: bool = True):
        self.root = root or tk.Tk()
        self.root.title("ACCESS — Adaptive Cognition Companion")
        self.root.geometry("1120x740")
        self.root.minsize(880, 580)
        self.root.configure(bg=self.COLORS["bg"])

        self.engine = AccessEngine()
        self.state = self.engine.state_manager
        self.tts = TTSEngine(self.state)
        self.listener = WakeWordListener(self.state, self.tts)

        if not (start_voice_listener and self.listener.can_listen):
            self.state.set_mode(AssistantMode.TEXT)

        self._ui_queue: queue.Queue[tuple] = queue.Queue()
        self._voice_thread: threading.Thread | None = None

        self._build_ui()
        self._bind_shortcuts()
        self.root.protocol("WM_DELETE_WINDOW", self._shutdown)

        # Pre-warm Ollama availability in background
        threading.Thread(target=self.engine.local_llm.is_available, daemon=True).start()

        self._add_message(
            "assistant",
            "ACCESS online. Voice & text are both ready—say 'Access' / 'Hey Access' to talk, "
            "'OK Access bye' for text-only mode, or 'Access quit the program' to exit.",
        )

        if self.state.mode == AssistantMode.VOICE:
            self._start_voice_loop()
        self._update_status_pill()
        self._refresh_telemetry()
        self.root.after(60, self._drain_ui_queue)

    # ------------------------------------------------------------------ UI Layout
    def _build_ui(self) -> None:
        c = self.COLORS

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
            title_box, text="  •  Adaptive Cognition Companion", fg=c["muted"], bg=c["panel"],
            font=("SF Pro Text", 12)
        ).pack(side="left", pady=(3, 0))

        controls = tk.Frame(header, bg=c["panel"])
        controls.pack(side="right", padx=18)

        self.status_pill = tk.Label(
            controls, text="● VOICE (Standby)", fg=c["standby"], bg=c["card"],
            font=("SF Pro Text", 11, "bold"), padx=12, pady=5
        )
        self.status_pill.pack(side="left", padx=(0, 10))

        self.mode_btn = tk.Button(
            controls,
            text="🎙️ Voice Mode" if self.state.mode == AssistantMode.VOICE else "⌨️ Text Mode",
            command=self._toggle_mode,
            bg=c["card"], fg=c["text"], activebackground=c["border"],
            activeforeground=c["text"], relief="flat", padx=12, pady=5, cursor="hand2",
            font=("SF Pro Text", 11),
        )
        self.mode_btn.pack(side="left")

        body = tk.Frame(self.root, bg=c["bg"])
        body.pack(fill="both", expand=True)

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
            tk.Button(
                sidebar, text=label, anchor="w",
                command=(self.clear_chat if cmd == "__clear__" else lambda q=cmd: self.submit_command(q, from_voice=False)),
                bg=c["card"], fg=c["text"], activebackground=c["border"],
                activeforeground=c["accent"], relief="flat", padx=12, pady=8,
                cursor="hand2", font=("SF Pro Text", 11),
            ).pack(fill="x", padx=14, pady=4)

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
            text="Voice Controls:\n• 'Access' / 'Hey Access' → Wake\n• 'OK Access bye' → Text Mode\n• 'activate voice' → Voice Mode\n• 'Access quit the program' → Exit",
            justify="left", fg=c["muted"], bg=c["panel"],
            font=("SF Pro Text", 10),
        ).pack(side="bottom", anchor="w", padx=16, pady=14)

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

        input_bar = tk.Frame(chat_col, bg=c["panel"], height=64, highlightthickness=1, highlightbackground=c["border"])
        input_bar.pack(fill="x", side="bottom")
        input_bar.pack_propagate(False)

        self.entry = tk.Entry(
            input_bar, bg=c["card"], fg=c["text"], insertbackground=c["accent"],
            relief="flat", font=("SF Pro Text", 13),
        )
        self.entry.pack(side="left", fill="both", expand=True, padx=(16, 10), pady=12, ipady=6)
        self.entry.focus_set()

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
        if self.state.mode == AssistantMode.TEXT:
            self.status_pill.configure(text="● TEXT MODE (Mic Off)", fg=c["muted"])
            self.mode_btn.configure(text="⌨️ Text Mode")
        elif self.state.awake:
            self.status_pill.configure(text="● VOICE ACTIVE", fg=c["active"])
            self.mode_btn.configure(text="🎙️ Voice Mode")
        else:
            self.status_pill.configure(text="● VOICE STANDBY ('Access')", fg=c["standby"])
            self.mode_btn.configure(text="🎙️ Voice Mode")

    def _add_message(self, sender: str, text: str) -> None:
        clean = _strip_rich(text)
        stamp = datetime.now().strftime("%I:%M %p")
        self.chat_text.configure(state="normal")
        if sender == "user":
            self.chat_text.insert("end", "You  ", "user_name")
            self.chat_text.insert("end", f"{stamp}\n", "meta")
        else:
            self.chat_text.insert("end", "ACCESS  ", "bot_name")
            self.chat_text.insert("end", f"{stamp}\n", "meta")
        self.chat_text.insert("end", f"{clean}\n\n", "msg_body")
        self.chat_text.configure(state="disabled")
        self.chat_text.see("end")

    def clear_chat(self) -> None:
        self.chat_text.configure(state="normal")
        self.chat_text.delete("1.0", "end")
        self.chat_text.configure(state="disabled")

    # ------------------------------------------------------------------ Mode & Command Handling
    def _toggle_mode(self) -> None:
        if self.state.mode == AssistantMode.VOICE:
            self.submit_command("ok access bye", from_voice=False)
        else:
            self.submit_command("activate voice", from_voice=False)

    def _submit_from_entry(self) -> None:
        cmd = self.entry.get().strip()
        if not cmd:
            return
        self.entry.delete(0, "end")
        self.submit_command(cmd, from_voice=False)

    def submit_command(self, command: str, from_voice: bool = False) -> None:
        self._add_message("user", command)
        threading.Thread(
            target=self._run_turn_worker,
            args=(command, from_voice),
            daemon=True,
        ).start()

    def _run_turn_worker(self, command: str, from_voice: bool) -> None:
        gen_id = self.state.start_turn()
        self.state.set_state(AssistantState.THINKING)

        intent = self.engine.command_router.route(command, from_voice=from_voice)
        if intent.name == "quit_program":
            reply = self.engine.process(command, from_voice=from_voice)
            self._ui_queue.put(("response", reply, False))
            if self.state.mode == AssistantMode.VOICE or from_voice:
                self.tts.speak(reply, gen_id=gen_id)
            self._ui_queue.put(("shutdown",))
            return

        if intent.name == "mode_text":
            reply = self.engine.process(command, from_voice=from_voice)
            self._ui_queue.put(("response", reply, False))
            self.tts.speak(reply, gen_id=gen_id)
            self.tts.stop_immediately()
            self._ui_queue.put(("sync_status",))
            return

        if intent.name == "mode_voice":
            reply = self.engine.process(command, from_voice=from_voice)
            self._ui_queue.put(("response", reply, False))
            self._ui_queue.put(("start_voice",))
            self.tts.speak(reply, gen_id=gen_id)
            return

        # Stream sentence-by-sentence in VOICE mode; plain text in TEXT mode
        chunks = []
        for sentence in self.engine.stream_process(command, from_voice=from_voice, gen_id=gen_id):
            if self.state.is_interrupted(gen_id):
                return
            chunks.append(sentence)

        if self.state.is_interrupted(gen_id):
            return

        full = " ".join(chunks)
        self._ui_queue.put(("response", full, False))
        if self.state.mode == AssistantMode.VOICE and chunks:
            self.tts.speak_stream(chunks, gen_id=gen_id)
        if not self.engine.running:
            self._ui_queue.put(("shutdown",))
        else:
            self.state.set_state(AssistantState.IDLE)

    # ------------------------------------------------------------------ Always-On Voice + Barge-In Loop
    def _start_voice_loop(self) -> None:
        if not self.listener.can_listen:
            return
        if self._voice_thread and self._voice_thread.is_alive():
            return
        self._voice_thread = threading.Thread(
            target=self._voice_loop_worker,
            name="access-voice-loop",
            daemon=True,
        )
        self._voice_thread.start()

    def _voice_loop_worker(self) -> None:
        while not self.state.shutdown_event.is_set():
            if self.state.mode != AssistantMode.VOICE:
                threading.Event().wait(0.25)
                continue

            # Always keep mic running (even during SPEAKING for barge-in)
            is_speaking = self.state.state == AssistantState.SPEAKING
            heard = self.listener.listen_once(
                timeout=2.5,
                phrase_time_limit=4.5 if (not self.state.awake or is_speaking) else 9.0,
                check_wake_alts=True,
            )
            if not heard or self.state.shutdown_event.is_set():
                continue
            if self.state.mode != AssistantMode.VOICE:
                continue

            # Check rule-based quit / mode-switch immediately
            if self.engine.command_router.is_quit_command(heard, from_voice=True):
                self.state.request_barge_in()
                self.tts.stop_immediately()
                self._ui_queue.put(("voice_command", heard))
                return

            if self.engine.command_router.match_mode_switch(heard) == "to_text":
                self.state.request_barge_in()
                self.tts.stop_immediately()
                self._ui_queue.put(("voice_command", heard))
                continue

            woke, trailing = self.listener.parse_wake_utterance(heard)

            # Barge-in while ACCESS is speaking
            if self.state.state == AssistantState.SPEAKING or self.tts.is_speaking:
                if woke:
                    self.state.request_barge_in()
                    self.tts.stop_immediately()
                    if trailing:
                        self._ui_queue.put(("voice_command", trailing))
                    else:
                        ack = self.tts.play_acknowledgment()
                        self._ui_queue.put(("ack", ack))
                continue

            # Standby -> wait for wake word
            if not self.state.awake:
                if not woke:
                    continue
                self.state.awake = True
                self._ui_queue.put(("sync_status",))
                if trailing:
                    self._ui_queue.put(("voice_command", trailing))
                else:
                    ack = self.tts.play_acknowledgment()
                    self._ui_queue.put(("ack", ack))
                continue

            # Already awake -> if wake word + command, strip wake word; else run directly
            cmd = trailing if (woke and trailing) else ("" if woke else heard)
            if not cmd:
                ack = self.tts.play_acknowledgment()
                self._ui_queue.put(("ack", ack))
                continue
            self._ui_queue.put(("voice_command", cmd))

    # ------------------------------------------------------------------ UI Queue & Telemetry
    def _drain_ui_queue(self) -> None:
        while True:
            try:
                item = self._ui_queue.get_nowait()
            except queue.Empty:
                break

            kind = item[0]
            if kind == "response":
                _, response, _ = item
                self._add_message("assistant", response)
                self._update_status_pill()
            elif kind == "ack":
                _, ack = item
                self._add_message("assistant", ack)
                self._update_status_pill()
            elif kind == "voice_command":
                _, cmd = item
                self.submit_command(cmd, from_voice=True)
            elif kind == "sync_status":
                self._update_status_pill()
            elif kind == "start_voice":
                self._start_voice_loop()
                self._update_status_pill()
            elif kind == "telemetry":
                _, txt = item
                self.telemetry_label.configure(text=txt)
            elif kind == "shutdown":
                self._shutdown()
                return

        if not self.state.shutdown_event.is_set():
            self.root.after(60, self._drain_ui_queue)

    def _refresh_telemetry(self) -> None:
        def _sample():
            try:
                snap = self.engine.monitor.snapshot()
                bat = f"{snap.battery_percent:.0f}%" if snap.battery_percent is not None else "AC"
                rules = len(self.engine.knowledge.list_all())
                sec = getattr(self.engine.smart_home, "security_mode", "Disarmed")
                txt = (
                    f"Mode:     {self.state.mode.value}\n"
                    f"CPU:      {snap.cpu_percent:.0f}%\n"
                    f"RAM:      {snap.memory_percent:.0f}%\n"
                    f"Battery:  {bat}\n"
                    f"Security: {sec}\n"
                    f"Rules:    {rules} saved"
                )
                self._ui_queue.put(("telemetry", txt))
            except Exception:
                pass

        threading.Thread(target=_sample, daemon=True).start()
        if not self.state.shutdown_event.is_set():
            self.root.after(5000, self._refresh_telemetry)

    def _shutdown(self) -> None:
        self.state.request_shutdown()
        self.engine.running = False
        self.tts.stop_immediately()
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
