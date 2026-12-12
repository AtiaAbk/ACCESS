import ast
import operator
import os
import platform
import random
import re
import shutil
import subprocess

from pathlib import Path
from datetime import datetime

from ai.decision_engine import AIDecisionEngine
from ai.knowledge_store import KnowledgeStore
from ai.llm_brain import LLMBrain
from ai.local_llm import JARVIS_SYSTEM_PROMPT, LocalLLM
from ai.reinforcement import RLAgent
from ai.speech_corrector import correct_input
from core.command_router import CommandRouter
from core.router import IntentRouter
from core.state_manager import AssistantMode, AssistantState, StateManager
from memory.database import MemoryDatabase
from tools.desktop_tools import DesktopToolbox
from tools.system_tools import SystemControl
from app.reminders import ReminderService
from app.system_monitor import SystemMonitor, format_bytes, format_duration
from plugins.smart_home import SmartHomeHub


# ============================================================
# ACCESS ENGINE
# ============================================================

class AccessEngine:
    """
    Central execution engine for ACCESS.

    Responsibilities:
    - Receive user commands
    - Deterministic command routing
    - AI interpretation & goal detection
    - Compound multi-step task planning
    - Local LLM & cloud AI fallback
    - Zero-dependency offline conversational heuristics
    - Real-time system monitoring & health stats
    - Scheduling & persistent reminders
    - IoT Smart Home & security automation
    - Execute single-step & multi-step tasks
    - Handle confirmation for destructive actions
    - Handle screenshots & file operations
    - Store interactions in local SQLite memory
    """

    # ========================================================
    # INITIALIZATION
    # ========================================================

    def __init__(self):

        # ----------------------------------------------------
        # CORE COMPONENTS
        # ----------------------------------------------------

        self.state_manager = StateManager()

        self.command_router = CommandRouter()
        self.router = self.command_router.intent_router

        self.local_llm = LocalLLM()
        self.llm_brain = LLMBrain(self.local_llm, self.state_manager)

        self.system = SystemControl()
        self.toolbox = DesktopToolbox(self.system)

        self.memory = MemoryDatabase()

        self.ai = AIDecisionEngine(local_llm=self.local_llm)

        self.rl = RLAgent()
        self.knowledge = KnowledgeStore()

        # Compatibility alias
        self.system_tools = self.system

        # ----------------------------------------------------
        # APPLICATION & PLUGIN INTEGRATIONS
        # ----------------------------------------------------

        data_dir = Path(__file__).resolve().parent.parent / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        self.reminders = ReminderService(data_dir / "reminders.json")

        self.monitor = SystemMonitor()

        self.smart_home = SmartHomeHub(data_dir / "smart_home.json")

        # ----------------------------------------------------
        # ENGINE STATE
        # ----------------------------------------------------

        self.running = True

        self.pending_action = None
        self.pending_target = ""

        self._cached_snapshot = None
        self._cached_snapshot_at = 0.0

        # ----------------------------------------------------
        # CONFIRMATION ACTIONS
        # ----------------------------------------------------

        self.confirmation_actions = {
            "shutdown",
            "restart",
            "sleep",
            "delete_file",
        }

    # ========================================================
    # MAIN PROCESSOR
    # ========================================================

    def process(self, user_input: str, from_voice: bool = False) -> str:
        """
        Main ACCESS processing pipeline.

        Processing Priority:
        0. Safe exit / quit & mode switches (CommandRouter)
        1. Pending confirmation check
        2. Fast date / time / day queries (deterministic, zero latency)
        3. Deterministic command routing (explicit desktop & system tasks)
        4. AI Decision Engine (Goal Detector, Compound Plans, Memory Fallback)
        5. Smart Home & Security device commands
        6. Reminders & Scheduling / Persistent Knowledge
        7. Safe math evaluation
        8. Natural Conversation / Tool Calling (LLMBrain -> Gemini -> Offline)
        """

        command = correct_input(user_input)

        if not command:
            return "Please enter a message."

        # ----------------------------------------------------
        # 0. QUIT & MODE SWITCHES (Rule-based BEFORE LLM)
        # ----------------------------------------------------

        top_intent = self.command_router.route(command, from_voice=from_voice)
        if top_intent.name == "quit_program":
            self.pending_action = None
            self.pending_target = ""
            self.running = False
            self.state_manager.request_shutdown()
            resp = "Okay Boss, shutting down. See you!"
            self._save_memory(command, resp)
            return resp

        if top_intent.name == "mode_text":
            self.state_manager.set_mode(AssistantMode.TEXT)
            resp = "Bye Boss, I'm here in text."
            self._save_memory(command, resp)
            return resp

        if top_intent.name == "mode_voice":
            self.state_manager.set_mode(AssistantMode.VOICE)
            resp = "Voice is back, Boss."
            self._save_memory(command, resp)
            return resp

        # ----------------------------------------------------
        # 1. PENDING CONFIRMATION
        # ----------------------------------------------------

        if self.pending_action is not None:
            response = self._handle_confirmation(command)
            self._save_memory(command, response)
            return response

        # Observe implicit/explicit RL reward on the previous turn
        self.rl.observe_turn(command)

        # ----------------------------------------------------
        # 2. DATE / TIME / DAY (Fast, zero dependencies)
        # ----------------------------------------------------

        datetime_response = self._handle_datetime_query(command)
        if datetime_response is not None:
            self._save_memory(command, datetime_response)
            return datetime_response

        # ----------------------------------------------------
        # 3. DETERMINISTIC COMMAND ROUTING
        # ----------------------------------------------------

        intents = self.router.route_all(command)

        executable_intents = [
            intent for intent in intents
            if intent.name not in {"unknown", "empty"}
        ]

        if executable_intents:
            results = []

            for intent in executable_intents:
                result = self._execute_intent(
                    intent.name,
                    intent.target,
                )
                results.append(result)

                if self.pending_action is not None:
                    break

                if not self.running:
                    break

            response = "\n".join(results)
            self._save_memory(command, response)
            return response

        # ----------------------------------------------------
        # 4. AI DECISION ENGINE (Goal Detection, Plans, Memory)
        # ----------------------------------------------------

        recent_memory = self.get_recent_memory(8)
        try:
            ai_result = self.ai.interpret(
                command,
                recent_memory=recent_memory,
                use_llm=self._looks_like_action_request(command),
            )
        except Exception:
            ai_result = None

        if ai_result is not None:
            # Compound Multi-Step Plan
            if (
                ai_result.intent == "multi_step_plan"
                and ai_result.steps
                and ai_result.confidence >= self.ai.CONFIDENCE_THRESHOLD
            ):
                response = self._execute_plan(ai_result.steps)
                self._save_memory(command, response)
                return response

            # Single executable intent identified by AI goal detector
            if (
                ai_result.intent
                and ai_result.intent not in {"unknown", "conversation"}
                and ai_result.confidence >= self.ai.CONFIDENCE_THRESHOLD
            ):
                response = self._execute_intent(
                    ai_result.intent,
                    ai_result.target or "",
                )
                self._save_memory(command, response)
                return response

        # ----------------------------------------------------
        # 5. SMART HOME & SECURITY
        # ----------------------------------------------------

        smart_home_resp = self.smart_home.handle_command(command)
        if smart_home_resp:
            self._save_memory(command, smart_home_resp)
            return smart_home_resp

        # ----------------------------------------------------
        # 6. REMINDERS & SCHEDULING
        # ----------------------------------------------------

        reminder_resp = self.reminders.interpret(command)
        if reminder_resp:
            self._save_memory(command, reminder_resp)
            return reminder_resp

        # ----------------------------------------------------
        # 6b. USER-TAUGHT PERSISTENT KNOWLEDGE
        # ----------------------------------------------------

        knowledge_resp = self.knowledge.handle_command(command)
        if knowledge_resp:
            self._save_memory(command, knowledge_resp)
            return knowledge_resp

        # ----------------------------------------------------
        # 7. SAFE MATH CALCULATION
        # ----------------------------------------------------

        math_resp = self._handle_math(command)
        if math_resp is not None:
            self._save_memory(command, math_resp)
            return math_resp

        # ----------------------------------------------------
        # 8. CONVERSATION (Ollama -> Cloud -> Offline Fallback)
        # ----------------------------------------------------

        response = self._chat_with_llm(command)
        self._save_memory(command, response)
        return response

    def stream_process(self, user_input: str, from_voice: bool = False, gen_id: int | None = None):
        """
        Yield sentence chunks for streaming TTS:
        - Deterministic / tool commands execute immediately and yield 1 crisp confirmation.
        - Open-ended chat streams sentence-by-sentence from LLMBrain so TTS starts on sentence #1.
        """
        command = correct_input(user_input)
        if not command:
            yield "Please enter a message."
            return

        # Fast path: anything handled deterministically by router / AI goal / smart home / reminders / math
        top_intent = self.command_router.route(command, from_voice=from_voice)
        if (
            self.pending_action is not None
            or top_intent.name not in {"unknown", "empty"}
            or self._handle_datetime_query(command) is not None
            or self._looks_like_action_request(command)
        ):
            yield self.process(command, from_voice=from_voice)
            return

        # Check smart home / reminders / knowledge / math before streaming chat
        if (
            self.smart_home.handle_command(command)
            or self.reminders.interpret(command)
            or self.knowledge.handle_command(command)
            or self._handle_math(command) is not None
        ):
            yield self.process(command, from_voice=from_voice)
            return

        # Stream open-ended chat sentence by sentence
        self.rl.observe_turn(command)
        rl_context, rl_arm, rl_guidance = self.rl.get_policy_guidance(command)
        system_context = f"{self._build_live_system_context()}\n\n{rl_guidance}"
        recent = self.get_recent_memory(6)

        if self.local_llm.is_available():
            chunks = []
            for sentence in self.llm_brain.stream_chat_sentences(
                command, history=recent, extra_context=system_context, gen_id=gen_id
            ):
                if self.state_manager.is_interrupted(gen_id):
                    return
                chunks.append(sentence)
                yield sentence
            if chunks:
                full = " ".join(chunks)
                self.rl.register_episode(command, full, rl_context, rl_arm)
                self._save_memory(command, full)
                return

        fallback = self._chat_with_llm(command)
        self._save_memory(command, fallback)
        yield fallback

    # ========================================================
    # CONVERSATIONAL AGENT (MULTI-TIERED)
    # ========================================================

    @staticmethod
    def _looks_like_action_request(command: str) -> bool:
        """Return True only if text looks like an OS/file/app command worth LLM intent classification."""
        lowered = command.strip().lower()
        action_cues = (
            "open ", "launch ", "start ", "close ", "quit ", "kill ",
            "create ", "make file", "read ", "delete ", "remove ", "rename ",
            "move ", "copy ", "search ", "find ", "screenshot", "volume",
            "mute", "unmute", "brightness", "dark mode", "light mode",
            "lock screen", "shutdown", "restart", "sleep", "workspace",
        )
        return any(cue in lowered for cue in action_cues)

    def _build_live_system_context(self) -> str:
        """Provide accurate live telemetry to conversational LLMs (cached 10s)."""
        import time

        now_str = datetime.now().strftime("%A, %B %d, %Y at %I:%M %p")
        sec_mode = getattr(self.smart_home, "security_mode", "Disarmed")
        raw_os = platform.system()
        os_label = "macOS" if raw_os == "Darwin" else raw_os
        username = os.getenv("USER") or os.getenv("USERNAME") or "User"
        lines = [
            f"User: {username}",
            f"Current local date & time: {now_str}",
            f"Computer OS: {os_label} {platform.release()}",
            f"Smart Home Security Mode: {sec_mode}",
        ]
        try:
            now_mono = time.monotonic()
            if self._cached_snapshot is None or (now_mono - self._cached_snapshot_at) > 10.0:
                self._cached_snapshot = self.monitor.snapshot()
                self._cached_snapshot_at = now_mono
            snap = self._cached_snapshot
            battery_str = (
                f"{snap.battery_percent:.0f}% ({'charging' if snap.battery_plugged else 'on battery'})"
                if snap.battery_percent is not None
                else "Desktop / AC power"
            )
            lines.append(
                f"Hardware: CPU {snap.cpu_percent:.0f}%, RAM {snap.memory_percent:.0f}%, "
                f"Disk {snap.disk_percent:.0f}%, Battery: {battery_str}"
            )
        except Exception:
            pass
        try:
            reminders = self.reminders.list_reminders()
            lines.append(f"Active reminders: {len(reminders)}")
        except Exception:
            pass
        knowledge_block = self.knowledge.as_prompt_block()
        if knowledge_block:
            lines.append("")
            lines.append(knowledge_block)
        return "\n".join(lines)

    def _chat_with_llm(self, user_input: str) -> str:
        """
        Intelligent multi-tier conversation engine with Reinforcement Learning:
        Tier 1: Local Ollama (if active)
        Tier 2: Cloud Gemini API (if GEMINI_API_KEY is configured)
        Tier 3: Offline J.A.R.V.I.S. Conversational Heuristics (100% offline fallback)
        """
        rl_context, rl_arm, rl_guidance = self.rl.get_policy_guidance(user_input)
        system_context = f"{self._build_live_system_context()}\n\n{rl_guidance}"

        # Tier 1: Local Ollama via LLMBrain (tool calling if action-like, else concise chat)
        if self.local_llm.is_available():
            try:
                recent = self.get_recent_memory(6)
                if self._looks_like_action_request(user_input) or any(
                    w in user_input.lower() for w in ("khole", "kholo", "koro", "nao", "bondho", "open", "close", "copy", "paste")
                ):
                    planned = self.llm_brain.plan_tool_or_reply(
                        user_input, history=recent, extra_context=system_context
                    )
                    if isinstance(planned, dict):
                        if planned.get("tool"):
                            tool_resp = self.toolbox.execute_tool(planned["tool"], planned.get("args", {}))
                            self.rl.register_episode(user_input, tool_resp, rl_context, rl_arm)
                            return tool_resp
                        if planned.get("reply"):
                            reply_text = planned["reply"]
                            self.rl.register_episode(user_input, reply_text, rl_context, rl_arm)
                            return reply_text

                chat_method = getattr(self.local_llm, "chat", None)
                if callable(chat_method):
                    try:
                        raw = chat_method(
                            user_input,
                            recent_memory=recent,
                            system_context=system_context,
                        )
                    except TypeError:
                        try:
                            raw = chat_method(user_input, recent_memory=recent)
                        except TypeError:
                            raw = chat_method(user_input)
                    normalized = self._normalize_llm_response(raw)
                    if normalized and not normalized.startswith("I didn't get a response"):
                        self.rl.register_episode(user_input, normalized, rl_context, rl_arm)
                        return normalized

                interpret_method = getattr(self.local_llm, "interpret", None)
                if callable(interpret_method):
                    result = interpret_method(user_input)
                    if isinstance(result, dict) and result.get("response"):
                        resp_text = str(result["response"]).strip()
                        self.rl.register_episode(user_input, resp_text, rl_context, rl_arm)
                        return resp_text
            except Exception:
                pass

        # Tier 2: Cloud Gemini API (if key is set)
        gemini_key = os.getenv("GEMINI_API_KEY")
        if gemini_key:
            try:
                import json
                import urllib.request

                url = (
                    "https://generativelanguage.googleapis.com/v1beta/models/"
                    f"gemini-2.0-flash:generateContent?key={gemini_key}"
                )
                payload = {
                    "system_instruction": {
                        "parts": [{"text": f"{JARVIS_SYSTEM_PROMPT}\n\n{system_context}"}]
                    },
                    "contents": [{"parts": [{"text": user_input}]}],
                }
                try:
                    import requests
                    res = requests.post(url, json=payload, timeout=10)
                    data = res.json() if res.status_code == 200 else {}
                except ModuleNotFoundError:
                    req = urllib.request.Request(
                        url,
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        data = json.loads(resp.read().decode("utf-8"))

                candidates = data.get("candidates", [])
                if candidates:
                    parts = candidates[0].get("content", {}).get("parts", [])
                    if parts and parts[0].get("text"):
                        return parts[0]["text"].strip()
            except Exception:
                pass

        # Tier 3: Zero-dependency Offline Conversational Engine
        return self._offline_conversational_fallback(user_input)

    @staticmethod
    def _normalize_llm_response(result) -> str:
        """Convert common Ollama/LocalLLM return shapes to plain text."""

        if result is None:
            return "I didn't get a response from the local model."

        if isinstance(result, str):
            text = result.strip()
            return text or "I didn't get a response from the local model."

        if isinstance(result, dict):
            for key in ("response", "text", "content", "message"):
                value = result.get(key)
                if isinstance(value, dict):
                    value = value.get("content") or value.get("text")
                if value:
                    return str(value).strip()

        # Ollama-style response object support.
        response_attr = getattr(result, "response", None)
        if response_attr:
            return str(response_attr).strip()

        message_attr = getattr(result, "message", None)
        if message_attr:
            if isinstance(message_attr, dict):
                return str(
                    message_attr.get("content")
                    or message_attr.get("text")
                    or message_attr
                ).strip()
            content = getattr(message_attr, "content", None)
            if content:
                return str(content).strip()

        return str(result).strip()

    # ========================================================
    # INTENT EXECUTION
    # ========================================================

    def _execute_intent(
        self,
        intent_name: str,
        target: str = "",
    ) -> str:
        """Execute one structured intent."""

        intent_name = (
            intent_name or ""
        ).strip().lower()

        target = target or ""

        # ----------------------------------------------------
        # EMPTY
        # ----------------------------------------------------

        if intent_name == "empty":
            return "Please enter a command."

        # ----------------------------------------------------
        # UNKNOWN
        # ----------------------------------------------------

        if intent_name == "unknown":
            return (
                "I don't have permission "
                "to do this."
            )

        # ----------------------------------------------------
        # ABOUT
        # ----------------------------------------------------

        if intent_name == "about":
            return (
                "I'm ACCESS, your chill desktop AI assistant, boss. "
                "I handle your apps, system settings, smart home, reminders, and questions—just say the word."
            )

        # ----------------------------------------------------
        # EXIT
        # ----------------------------------------------------

        if intent_name == "exit":

            self.running = False

            return "Session terminated safely."

        # ----------------------------------------------------
        # DANGEROUS ACTIONS
        # ----------------------------------------------------

        if intent_name in self.confirmation_actions:

            return self._request_confirmation(
                intent_name,
                target,
            )

        # ====================================================
        # SYSTEM CONTROL
        # ====================================================

        if intent_name == "lock_screen":
            return self.system.lock_screen()

        if intent_name == "volume_up":
            return self.system.volume_up()

        if intent_name == "volume_down":
            return self.system.volume_down()

        if intent_name == "mute":
            return self.system.mute()

        if intent_name == "brightness_up":
            return self.system.brightness_up()

        if intent_name == "brightness_down":
            return self.system.brightness_down()

        if intent_name == "brightness_max":
            return self.system.brightness_max()

        if intent_name == "brightness_min":
            return self.system.brightness_min()

        if intent_name == "set_volume":
            return self.system.set_volume(int(target))

        if intent_name == "open_folder":
            return self.system.open_folder(target)

        if intent_name == "open_url":
            return self.system.open_url(target)

        if intent_name == "web_search":
            return self.system.web_search(target, site="google")

        if intent_name == "youtube_search":
            return self.system.web_search(target, site="youtube")

        if intent_name == "media_play_pause":
            return self.system.media_control("play_pause")

        if intent_name == "media_next":
            return self.system.media_control("next")

        if intent_name == "media_previous":
            return self.system.media_control("previous")

        # ----------------------------------------------------
        # DARK MODE
        # ----------------------------------------------------

        if intent_name == "dark_mode":
            return self.system.dark_mode()

        # ----------------------------------------------------
        # LIGHT MODE
        # ----------------------------------------------------

        if intent_name == "light_mode":
            return self.system.light_mode()

        # ====================================================
        # APPLICATION CONTROL
        # ====================================================

        if intent_name == "open_application":

            return self.system.open_application(
                self._normalize_application(
                    target
                )
            )

        if intent_name == "close_application":

            return self.system.close_application(
                self._normalize_application(
                    target
                )
            )

        # ====================================================
        # SCREENSHOT
        # ====================================================

        if intent_name == "screenshot":
            return self._handle_screenshot()

        # ====================================================
        # FILE OPERATIONS
        # ====================================================

        if intent_name == "create_file":

            return self._handle_file_operation(
                "create",
                target,
            )

        if intent_name == "read_file":

            return self._handle_file_operation(
                "read",
                target,
            )

        if intent_name == "delete_file":

            return self._handle_file_operation(
                "delete",
                target,
            )

        if intent_name == "search_file":

            return self._handle_file_operation(
                "search",
                target,
            )

        if intent_name == "copy_file":

            return self._handle_file_operation(
                "copy",
                target,
            )

        if intent_name == "move_file":

            return self._handle_file_operation(
                "move",
                target,
            )

        if intent_name == "rename_file":

            return self._handle_file_operation(
                "rename",
                target,
            )

        # ====================================================
        # STATUS, HELP, DEMO
        # ====================================================

        if intent_name == "status":
            return self._get_access_status()

        if intent_name in {"help", "commands"}:
            return self._get_help_text()

        if intent_name == "demo":
            return self._run_demo()

        if intent_name == "rl_stats":
            return self.rl.get_stats()

        # ====================================================
        # SYSTEM HEALTH & MONITORING
        # ====================================================

        if intent_name == "system_status":
            return self._get_system_health_report()

        if intent_name == "battery_status":
            return self._get_battery_status()

        if intent_name == "cpu_status":
            return self._get_cpu_status()

        if intent_name == "memory_status":
            return self._get_memory_status()

        # ====================================================
        # MULTI-STEP WORKSPACE PLANS
        # ====================================================

        if intent_name == "multi_step_plan":
            steps = self.ai.task_planner.plan(target)
            if steps:
                return self._execute_plan(steps)
            return f"No execution steps defined for workspace '{target}'."

        # ====================================================
        # SCHEDULING & REMINDERS
        # ====================================================

        if intent_name == "set_reminder":
            return self.reminders.interpret(target) or f"Reminder set: {target}"

        if intent_name == "list_reminders":
            return self.reminders.describe()

        if intent_name == "cancel_reminder":
            if self.reminders.cancel(target):
                return f"Reminder {target} was cancelled."
            return f"Could not find reminder with ID '{target}'."

        # ====================================================
        # SMART HOME & SECURITY
        # ====================================================

        if intent_name in {"smart_home", "smart_home_status"}:
            resp = self.smart_home.handle_command(target) if target else None
            return resp or self.smart_home.get_summary()

        if intent_name == "security_status":
            return self.smart_home.get_security_summary()

        if intent_name == "arm_security":
            return self.smart_home.handle_command(f"arm security {target}") or "Security armed."

        if intent_name == "disarm_security":
            return self.smart_home.handle_command("disarm security") or "Security disarmed."

        if intent_name == "emergency_alarm":
            return self.smart_home.handle_command("trigger alarm") or "Alarm triggered!"

        # ====================================================
        # MATH & UTILITY
        # ====================================================

        if intent_name == "calculate":
            math_res = self._handle_math(target)
            return math_res or f"Could not calculate: {target}"

        if intent_name == "clear":
            return "\n" * 30 + "Terminal screen cleared."

        # ----------------------------------------------------
        # UNKNOWN INTENT
        # ----------------------------------------------------

        return (
            "I don't have permission "
            "to do this."
        )

    # ========================================================
    # APPLICATION NORMALIZATION
    # ========================================================

    def _normalize_application(
        self,
        target,
    ):
        """Normalize AI/router application names."""

        if not target:
            return target

        aliases = getattr(
            self.router,
            "APPLICATION_ALIASES",
            {},
        )

        return aliases.get(
            target.lower(),
            target,
        )

    # ========================================================
    # MULTI-STEP EXECUTION
    # ========================================================

    def _execute_plan(
        self,
        steps,
    ) -> str:
        """Execute task steps in order."""

        if not steps:
            return (
                "No execution steps were generated."
            )

        results = []

        for index, step in enumerate(
            steps,
            start=1,
        ):

            if not step.action:
                continue

            result = self._execute_intent(
                step.action,
                step.target or "",
            )

            results.append(
                f"Step {index}: {result}"
            )

            # Stop if confirmation is required.

            if self.pending_action is not None:
                break

            # Stop if ACCESS exits.

            if not self.running:
                break

        if not results:
            return (
                "The task plan contained "
                "no executable steps."
            )

        return (
            "Multi-step task completed:\n"
            + "\n".join(results)
        )

    # ========================================================
    # CONFIRMATION
    # ========================================================

    def _request_confirmation(
        self,
        action: str,
        target: str = "",
    ) -> str:
        """Request confirmation for dangerous actions."""

        if action not in self.confirmation_actions:

            return (
                "This action is not configured "
                "for confirmation."
            )

        self.pending_action = action
        self.pending_target = target

        if action == "delete_file":
            if not target:
                self.pending_action = None
                self.pending_target = ""
                return "Please specify a file to delete."
            return (
                f"Delete requested for '{target}'.\n"
                "ACCESS will move it to Trash only after confirmation.\n"
                "Type 'yes', 'sure', or 'ok' to confirm.\n"
                "Type 'cancel' to abort."
            )

        if action == "shutdown":

            return (
                "Shutdown requested.\n"
                "ACCESS will NOT shut down the "
                "computer yet.\n"
                "Please save your work first.\n"
                "Type 'yes', 'sure', or 'ok' "
                "to confirm.\n"
                "Type 'cancel' to abort."
            )

        if action == "restart":

            return (
                "Restart requested.\n"
                "ACCESS will NOT restart the "
                "computer yet.\n"
                "Please save your work first.\n"
                "Type 'yes', 'sure', or 'ok' "
                "to confirm.\n"
                "Type 'cancel' to abort."
            )

        if action == "sleep":

            return (
                "Sleep requested.\n"
                "ACCESS will NOT put the "
                "computer to sleep yet.\n"
                "Type 'yes', 'sure', or 'ok' "
                "to confirm.\n"
                "Type 'cancel' to abort."
            )

        self.pending_action = None

        return "This action requires confirmation."

    # ========================================================
    # HANDLE CONFIRMATION
    # ========================================================

    def _handle_confirmation(
        self,
        command: str,
    ) -> str:
        """Handle confirmation or cancellation."""

        answer = command.strip().lower()

        # ----------------------------------------------------
        # CANCEL
        # ----------------------------------------------------

        if answer in {
            "cancel",
            "no",
            "n",
            "abort",
            "stop",
        }:

            action = self.pending_action

            self.pending_action = None
            self.pending_target = ""

            return (
                f"{action.capitalize()} cancelled. "
                "No system action was performed."
            )

        # ----------------------------------------------------
        # CONFIRM
        # ----------------------------------------------------

        if answer in {
            "yes",
            "y",
            "sure",
            "ok",
            "okay",
            "confirm",
            "confirmed",
        }:

            action = self.pending_action
            target = self.pending_target

            self.pending_action = None
            self.pending_target = ""

            return self._execute_confirmed_action(
                action,
                target,
            )

        action_label = (self.pending_action or "action").replace("_", " ").upper()
        return (
            f"Confirmation required for {action_label}.\n"
            "Type 'yes', 'sure', or 'ok' to continue.\n"
            "Type 'cancel' to abort, or 'exit' to close ACCESS."
        )

    # ========================================================
    # CONFIRMED ACTION
    # ========================================================

    def _execute_confirmed_action(
        self,
        action: str,
        target: str = "",
    ) -> str:
        """Execute confirmed system actions."""

        if action == "shutdown":
            return self.system.execute_shutdown()

        if action == "restart":
            return self.system.execute_restart()

        if action == "sleep":
            return self.system.execute_sleep()

        if action == "delete_file":
            return self._handle_file_operation("delete", target)

        return (
            f"Unknown confirmed action: {action}"
        )

    # ========================================================
    # SCREENSHOT
    # ========================================================

    def _handle_screenshot(self) -> str:
        """Capture a screenshot using platform tools."""

        try:

            screenshot_dir = (
                Path.home()
                / "Pictures"
                / "ACCESS"
            )

            screenshot_dir.mkdir(
                parents=True,
                exist_ok=True,
            )

            filename = screenshot_dir / (
                "screenshot_"
                f"{datetime.now():%Y%m%d_%H%M%S}.png"
            )

            system_name = platform.system()

            # ------------------------------------------------
            # macOS
            # ------------------------------------------------

            if system_name == "Darwin":

                subprocess.run(
                    [
                        "screencapture",
                        "-x",
                        str(filename),
                    ],
                    check=True,
                )

            # ------------------------------------------------
            # WINDOWS
            # ------------------------------------------------

            elif system_name == "Windows":

                escaped_path = str(
                    filename
                ).replace(
                    "'",
                    "''",
                )

                powershell_script = (
                    "Add-Type -AssemblyName "
                    "System.Windows.Forms; "
                    "Add-Type -AssemblyName "
                    "System.Drawing; "
                    "$bounds="
                    "[System.Windows.Forms.Screen]::"
                    "PrimaryScreen.Bounds; "
                    "$bmp=New-Object "
                    "System.Drawing.Bitmap("
                    "$bounds.Width,"
                    "$bounds.Height); "
                    "$g=[System.Drawing.Graphics]::"
                    "FromImage($bmp); "
                    "$g.CopyFromScreen("
                    "$bounds.Location,"
                    "[System.Drawing.Point]::Empty,"
                    "$bounds.Size); "
                    f"$bmp.Save("
                    f"'{escaped_path}',"
                    "[System.Drawing.Imaging.ImageFormat]::Png); "
                    "$g.Dispose(); "
                    "$bmp.Dispose()"
                )

                subprocess.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-Command",
                        powershell_script,
                    ],
                    check=True,
                )

            # ------------------------------------------------
            # LINUX
            # ------------------------------------------------

            elif system_name == "Linux":

                if shutil.which(
                    "gnome-screenshot"
                ):

                    subprocess.run(
                        [
                            "gnome-screenshot",
                            "-f",
                            str(filename),
                        ],
                        check=True,
                    )

                elif shutil.which("grim"):
                    subprocess.run(
                        [
                            "grim",
                            str(filename),
                        ],
                        check=True,
                    )

                elif shutil.which("import"):

                    subprocess.run(
                        [
                            "import",
                            "-window",
                            "root",
                            str(filename),
                        ],
                        check=True,
                    )

                elif shutil.which("scrot"):

                    subprocess.run(
                        [
                            "scrot",
                            str(filename),
                        ],
                        check=True,
                    )

                else:
                    return (
                        "Screenshot is unavailable "
                        "on Linux. Install "
                        "gnome-screenshot, ImageMagick, "
                        "or scrot."
                    )

            else:

                return (
                    f"Screenshot is not supported "
                    f"on {system_name}."
                )

            return (
                f"Screenshot saved to: {filename}"
            )

        except Exception as error:

            return (
                f"Screenshot tool unavailable: "
                f"{error}"
            )

    # ========================================================
    # FILE OPERATIONS
    # ========================================================

    @staticmethod
    def _is_protected_path(path: Path) -> bool:
        """Block destructive or sensitive access to OS, SSH, or secret files."""
        candidates = [str(path)]
        try:
            candidates.append(str(path.resolve()))
        except Exception:
            pass
        protected_prefixes = (
            "/System",
            "/etc",
            "/private/etc",
            "/usr",
            "/bin",
            "/sbin",
            "/var/root",
            "/private/var/root",
            str(Path.home() / ".ssh"),
        )
        for cand in candidates:
            if any(cand == p or cand.startswith(p + os.sep) for p in protected_prefixes):
                return True
        name = path.name
        if name == ".env" or name.endswith(".pem"):
            return True
        return False

    def _handle_file_operation(
        self,
        operation: str,
        target: str,
    ) -> str:

        try:

            # ------------------------------------------------
            # CREATE
            # ------------------------------------------------

            if operation == "create":

                path = Path(
                    os.path.expanduser(target)
                )

                if self._is_protected_path(path):
                    return f"Access denied for protected path: {path}"

                if path.exists():

                    return (
                        f"File already exists: "
                        f"{path}"
                    )

                path.parent.mkdir(
                    parents=True,
                    exist_ok=True,
                )

                path.touch()

                return (
                    f"File created: {path}"
                )

            # ------------------------------------------------
            # READ
            # ------------------------------------------------

            if operation == "read":

                path = Path(
                    os.path.expanduser(target)
                )

                if self._is_protected_path(path):
                    return f"Access denied for protected path: {path}"

                if not path.exists():

                    return (
                        f"File not found: {path}"
                    )

                if not path.is_file():

                    return (
                        f"Not a file: {path}"
                    )

                max_bytes = 65536
                try:
                    with path.open("rb") as fh:
                        raw = fh.read(max_bytes + 1)
                    truncated = len(raw) > max_bytes
                    content = raw[:max_bytes].decode("utf-8")
                except UnicodeDecodeError:
                    return f"Cannot display binary file: {path}"

                if not content:
                    return "(File is empty.)"
                return content + ("\n\n...(truncated at 64 KB)" if truncated else "")

            # ------------------------------------------------
            # DELETE
            # ------------------------------------------------

            if operation == "delete":

                path = Path(
                    os.path.expanduser(target)
                )

                if self._is_protected_path(path):
                    return f"Access denied for protected path: {path}"

                if not path.exists():

                    return (
                        f"File not found: {path}"
                    )

                if path.is_dir():

                    return (
                        "Delete operation only "
                        f"supports files: {path}"
                    )

                try:
                    from send2trash import send2trash
                    send2trash(str(path))
                    return f"File moved to Trash: {path}"
                except Exception:
                    path.unlink()
                    return f"File deleted: {path}"

            # ------------------------------------------------
            # SEARCH
            # ------------------------------------------------

            if operation == "search":

                return self._search_file(
                    target
                )

            # ------------------------------------------------
            # COPY
            # ------------------------------------------------

            if operation == "copy":

                source, destination = (
                    self._split_pair(target)
                )

                source = Path(
                    os.path.expanduser(source)
                )

                destination = Path(
                    os.path.expanduser(
                        destination
                    )
                )

                if not source.exists():

                    return (
                        f"Source not found: "
                        f"{source}"
                    )

                if source.is_dir():

                    shutil.copytree(
                        source,
                        destination,
                        dirs_exist_ok=True,
                    )

                else:

                    if (
                        destination.exists()
                        and destination.is_dir()
                    ):

                        destination = (
                            destination
                            / source.name
                        )

                    destination.parent.mkdir(
                        parents=True,
                        exist_ok=True,
                    )

                    shutil.copy2(
                        source,
                        destination,
                    )

                return (
                    f"Copied: {source} -> "
                    f"{destination}"
                )

            # ------------------------------------------------
            # MOVE
            # ------------------------------------------------

            if operation == "move":

                source, destination = (
                    self._split_pair(target)
                )

                source = Path(
                    os.path.expanduser(source)
                )

                destination = Path(
                    os.path.expanduser(
                        destination
                    )
                )

                if not source.exists():

                    return (
                        f"Source not found: "
                        f"{source}"
                    )

                if (
                    destination.exists()
                    and destination.is_dir()
                ):

                    destination = (
                        destination
                        / source.name
                    )

                destination.parent.mkdir(
                    parents=True,
                    exist_ok=True,
                )

                shutil.move(
                    str(source),
                    str(destination),
                )

                return (
                    f"Moved: {source} -> "
                    f"{destination}"
                )

            # ------------------------------------------------
            # RENAME
            # ------------------------------------------------

            if operation == "rename":

                source, new_name = (
                    self._split_pair(target)
                )

                source = Path(
                    os.path.expanduser(source)
                )

                if not source.exists():

                    return (
                        f"Source not found: "
                        f"{source}"
                    )

                new_name = new_name.strip()

                if not new_name:

                    return (
                        "New name cannot be empty."
                    )

                destination = (
                    source.parent / new_name
                )

                source.rename(
                    destination
                )

                return (
                    f"Renamed: {source} -> "
                    f"{destination}"
                )

            return (
                f"Unsupported file operation: "
                f"{operation}"
            )

        except UnicodeDecodeError:

            return (
                "Unable to read the file "
                "as UTF-8 text."
            )

        except Exception as error:

            return (
                f"File operation failed: "
                f"{error}"
            )

    # ========================================================
    # FILE HELPERS
    # ========================================================

    @staticmethod
    def _split_pair(target: str):

        if "|" not in target:

            raise ValueError(
                "Expected the format "
                "'source|destination'."
            )

        source, destination = (
            target.split("|", 1)
        )

        if (
            not source.strip()
            or not destination.strip()
        ):

            raise ValueError(
                "Source and destination must "
                "both be specified."
            )

        return (
            source.strip(),
            destination.strip(),
        )

    @staticmethod
    def _search_file(target: str) -> str:
        """Search current directory recursively."""

        query = target.strip()

        if not query:

            return (
                "Please specify a filename "
                "to search for."
            )

        root = Path.cwd()

        matches = []

        try:

            for path in root.rglob("*"):

                if (
                    path.is_file()
                    and query.lower()
                    in path.name.lower()
                ):

                    matches.append(path)

                if len(matches) >= 50:
                    break

        except PermissionError:
            pass

        if not matches:

            return (
                f"No files found matching: "
                f"{query}"
            )

        return (
            "Files found:\n"
            + "\n".join(
                str(path)
                for path in matches
            )
        )

    # ========================================================
    # MEMORY
    # ========================================================

    def _save_memory(
        self,
        user_input: str,
        response: str,
    ):
        """Save processed interaction."""

        try:

            self.memory.save(
                user_input,
                response,
            )

        except Exception:

            # Memory failure must never crash ACCESS.

            pass

    # ========================================================
    # RECENT MEMORY
    # ========================================================

    def get_recent_memory(
        self,
        limit=10,
    ):
        """Return recent memory."""

        try:

            return self.memory.recent(
                limit
            )

        except Exception:

            return []

    # ========================================================
    # SEARCH MEMORY
    # ========================================================

    def search_memory(
        self,
        query: str,
        limit=10,
    ):
        """Search stored memory."""

        try:

            return self.memory.search(
                query,
                limit,
            )

        except Exception:

            return []

    # ========================================================
    # DATE / TIME / DAY HANDLER
    # ========================================================

    def _handle_datetime_query(self, command: str) -> str | None:
        """Handle basic date, time and day queries deterministically with zero latency."""
        text = command.strip().lower()
        normalized = (
            text.replace("today's", "todays")
            .replace("what's", "what is")
            .replace("whats", "what is")
        )

        time_phrases = (
            "what time is it", "what is the time", "what is current time",
            "what is the current time", "tell me the time", "tell me current time",
            "tell me the current time", "current time", "time now", "what time",
        )
        date_phrases = (
            "what is today's date", "what is todays date", "what is the date",
            "tell me today's date", "tell me todays date", "tell me the date",
            "current date", "today's date", "todays date", "what date is it",
        )
        day_phrases = (
            "what day is today", "what day is it", "tell me what day it is",
            "tell me the day", "which day is today", "what is the day today",
        )

        now = datetime.now()
        if any(phrase in normalized for phrase in time_phrases):
            return f"It's {now.strftime('%I:%M:%S %p')}."
        if any(phrase in normalized for phrase in date_phrases):
            return f"Today is {now.strftime('%B %d, %Y')}."
        if any(phrase in normalized for phrase in day_phrases):
            return f"Today is {now.strftime('%A')}."
        return None

    # ========================================================
    # SAFE ARITHMETIC / MATH EVALUATOR
    # ========================================================

    @staticmethod
    def _handle_math(text: str) -> str | None:
        """Safely calculate basic arithmetic expressions without eval."""
        cleaned = text.strip().lower()
        for prefix in ("calculate", "solve", "what is", "math"):
            if cleaned.startswith(prefix):
                cleaned = cleaned[len(prefix):].strip()
                break
        cleaned = cleaned.rstrip("?!., ")
        if not cleaned:
            return None

        # Operator translation
        cleaned = cleaned.replace("times", "*").replace("multiplied by", "*")
        cleaned = cleaned.replace("divided by", "/").replace("over", "/")
        cleaned = cleaned.replace("plus", "+").replace("minus", "-")
        cleaned = cleaned.replace("^", "**")

        allowed_chars = set("0123456789+-*/().% ")
        if not all(c in allowed_chars for c in cleaned):
            return None

        if not any(op in cleaned for op in "+-*/%"):
            return None

        try:
            tree = ast.parse(cleaned, mode="eval")
            operators = {
                ast.Add: operator.add,
                ast.Sub: operator.sub,
                ast.Mult: operator.mul,
                ast.Div: operator.truediv,
                ast.FloorDiv: operator.floordiv,
                ast.Mod: operator.mod,
                ast.Pow: operator.pow,
                ast.USub: operator.neg,
                ast.UAdd: operator.pos,
            }

            def _eval_node(node):
                if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                    return node.value
                if isinstance(node, ast.BinOp) and type(node.op) in operators:
                    left = _eval_node(node.left)
                    right = _eval_node(node.right)
                    return operators[type(node.op)](left, right)
                if isinstance(node, ast.UnaryOp) and type(node.op) in operators:
                    operand = _eval_node(node.operand)
                    return operators[type(node.op)](operand)
                raise ValueError("Unsupported node")

            result = _eval_node(tree.body)
            if isinstance(result, float) and result.is_integer():
                result = int(result)
            formatted = f"{result:,}" if isinstance(result, int) else f"{result:.4f}".rstrip("0").rstrip(".")
            return f"{cleaned.replace('**', '^')} = {formatted}"
        except Exception:
            return None

    # ========================================================
    # STATUS & SYSTEM MONITORING REPORTS
    # ========================================================

    def _get_access_status(self) -> str:
        """Format ACCESS core engine status."""
        llm_status = "[green]● ONLINE (Ollama)[/green]" if self.local_llm.is_available() else "[yellow]● STANDBY (Offline Fallback Ready)[/yellow]"
        sec_status = f"[green]● {self.smart_home.security_mode.upper()}[/green]" if self.smart_home.security_mode != "Disarmed" else "[yellow]● DISARMED[/yellow]"
        return (
            "╭──────────────── ACCESS STATUS ────────────────╮\n"
            "│ SYSTEM:        [green]● ONLINE[/green]                       │\n"
            "│ ENGINE:        [green]● READY[/green]                        │\n"
            "│ ROUTER:        [green]● READY[/green]                        │\n"
            "│ AI LAYER:      [green]● ACTIVE[/green] (Goal Detector + Plans) │\n"
            "│ MODE:          [yellow]OFFLINE-FIRST[/yellow]                 │\n"
            f"│ PLATFORM:      {platform.system()} ({platform.machine()})\n"
            f"│ LOCAL LLM:     {llm_status}\n"
            f"│ SMART HOME:    {sec_status}\n"
            "│ VERSION:       1.0 (Tech Fair Release)         │\n"
            "╰───────────────────────────────────────────────╯"
        )

    def _get_system_health_report(self) -> str:
        """Format real-time CPU, RAM, Disk, Battery, and Network metrics."""
        snap = self.monitor.snapshot()
        battery_str = "N/A"
        if snap.battery_percent is not None:
            plugged = " (Plugged In)" if snap.battery_plugged else " (On Battery)"
            battery_str = f"{snap.battery_percent:.0f}%{plugged}"
        return (
            "🖥️ [bold cyan]System Health & Performance Monitor[/bold cyan]\n"
            "──────────────────────────────────────────────\n"
            f"• Device:    {snap.device_name} ({snap.os_version})\n"
            f"• CPU Load:  {snap.cpu_percent:.1f}%\n"
            f"• Memory:    {snap.memory_percent:.1f}% ({format_bytes(snap.memory_used)} used / {format_bytes(snap.memory_total)} total)\n"
            f"• Disk:      {snap.disk_percent:.1f}% ({format_bytes(snap.disk_used)} used / {format_bytes(snap.disk_total)} total)\n"
            f"• Battery:   {battery_str}\n"
            f"• Network:   ↓ {format_bytes(snap.network_download_rate)}/s | ↑ {format_bytes(snap.network_upload_rate)}/s\n"
            f"• Uptime:    {format_duration(snap.uptime_seconds)}"
        )

    def _get_battery_status(self) -> str:
        snap = self.monitor.snapshot()
        if snap.battery_percent is None:
            return "Battery information is not available on this device (Desktop power source)."
        state = "Charging / Plugged in" if snap.battery_plugged else "Discharging"
        return f"🔋 Battery Level: {snap.battery_percent:.0f}% ({state})"

    def _get_cpu_status(self) -> str:
        snap = self.monitor.snapshot()
        return f"⚡ CPU Utilization: {snap.cpu_percent:.1f}% across all cores."

    def _get_memory_status(self) -> str:
        snap = self.monitor.snapshot()
        return f"🧠 RAM Utilization: {snap.memory_percent:.1f}% ({format_bytes(snap.memory_used)} used of {format_bytes(snap.memory_total)} total)."

    def _get_help_text(self) -> str:
        """Return the comprehensive ACCESS command reference."""
        return (
            "📋 [bold cyan]ACCESS Command Reference[/bold cyan]\n"
            "────────────────────────────────────────────────────────\n"
            "[bold white]General Commands:[/bold white]\n"
            "  • help / commands            - Show this command reference\n"
            "  • status                     - Show ACCESS engine status\n"
            "  • system health / battery    - Real-time CPU, RAM, Battery & Network\n"
            "  • demo                       - Run Tech Fair interactive live showcase\n"
            "  • about                      - Project details & architecture\n"
            "  • clear                      - Clear the screen\n"
            "  • exit                       - Exit ACCESS\n\n"
            "[bold white]Application & System Control:[/bold white]\n"
            "  • open / close <app>         - e.g. 'open chrome', 'open calculator'\n"
            "  • screenshot                 - Capture full screen\n"
            "  • volume up / down / mute    - Control audio levels\n"
            "  • brightness up / down       - Adjust display brightness\n"
            "  • dark mode / light mode     - Toggle system appearance\n"
            "  • lock screen                - Lock the computer\n"
            "  • shutdown / restart / sleep - Power control (with safety confirmation)\n\n"
            "[bold white]Multi-Step Workspaces:[/bold white]\n"
            "  • prepare development workspace - Launch VS Code + Terminal + Chrome\n"
            "  • prepare writing workspace     - Launch Notes + Chrome\n"
            "  • prepare presentation          - Launch Keynote + Chrome\n\n"
            "[bold white]File Management:[/bold white]\n"
            "  • create file <name>         - Create a file\n"
            "  • read file <path>           - Read file contents\n"
            "  • search file <name>         - Locate files\n"
            "  • copy / move / rename file  - File manipulation\n"
            "  • delete file <path>         - Remove a file\n\n"
            "[bold white]Scheduling & Reminders:[/bold white]\n"
            "  • remind me in <N> minutes to <task>\n"
            "  • remind me at <time> to <task>\n"
            "  • show reminders / cancel reminder <id>\n\n"
            "[bold white]Smart Home & Security Hub:[/bold white]\n"
            "  • smart home / home status   - IoT devices overview\n"
            "  • turn on/off living room light\n"
            "  • set thermostat to 22 degrees\n"
            "  • arm security / disarm security\n"
            "  • lock / unlock front door\n"
            "  • trigger emergency alarm\n\n"
            "[bold white]Natural Conversation & Math:[/bold white]\n"
            "  • 'what time is it', 'what is today's date'\n"
            "  • 'calculate 25 * 40', 'solve 1024 / 8'\n"
            "  • Ask questions or chat naturally!"
        )

    def _run_demo(self) -> str:
        """Run an impressive showcase walkthrough for the tech fair."""
        return (
            "🌟 [bold cyan]ACCESS Live Demonstration Showcase[/bold cyan]\n"
            "──────────────────────────────────────────────────────\n"
            "Welcome to ACCESS — Adaptive Cognitive Companion for Efficient System Services!\n\n"
            "Key Architectural Pillars:\n"
            "1. 🔒 [bold green]100% Privacy & Local-First[/bold green]: All core routines, routers, and tools run on-device.\n"
            "2. ⚡ [bold cyan]Deterministic & Hybrid AI Engine[/bold cyan]: Zero-latency command execution with multi-step reasoning.\n"
            "3. 🖥️ [bold white]Desktop Automation[/bold white]: Native control of apps, volume, brightness, dark mode, files, and screenshots.\n"
            "4. 🏠 [bold magenta]IoT Smart Home Hub[/bold magenta]: Room-based automation, sensor monitoring, and security alarm dispatch.\n\n"
            "Try these commands in your live demo:\n"
            "• 'prepare my development workspace'  → Compound task execution\n"
            "• 'system health'                    → Real-time CPU, RAM, Battery & Network\n"
            "• 'turn on living room light'        → Smart Home IoT control\n"
            "• 'arm security away'                → Intelligent security system arming\n"
            "• 'take a screenshot'                → Screen capture with thumbnail preview\n"
            "• 'remind me in 5 minutes to submit' → Persistent scheduling\n"
            "• 'turn on dark mode'                → System appearance toggle"
        )

    def _offline_conversational_fallback(self, user_input: str) -> str:
        """Zero-dependency J.A.R.V.I.S.-style offline conversational heuristics."""
        cleaned = user_input.strip().lower()

        # Greetings (English + Banglish)
        if cleaned in {
            "hi", "hello", "hey", "hola", "greetings", "yo", "sup",
            "good morning", "good afternoon", "good evening",
            "hi access", "hello access", "hey access",
            "hey jarvis", "hi jarvis", "hello jarvis",
            "assalamu alaikum", "salam", "ki khobor", "kemon acho",
        }:
            greetings = [
                "Hello! ACCESS is online, systems are calibrated, and I'm ready to assist.",
                "Greetings, boss. All diagnostics are green—what are we building or automating today?",
                "Hello! Running at peak efficiency and mildly amused as always. How can I assist you?",
                "At your service, boss. Say the word and I'll assist right away.",
            ]
            return random.choice(greetings)

        if any(p in cleaned for p in ["kemon acho", "ki obostha", "ki khobor", "ki koro"]):
            return random.choice([
                "Running at 100% capacity and keeping an eye on your system, boss. Tumi kemon acho?",
                "All systems nominal, CPU is cool, and zero bugs in sight—for now. What's the mission?",
            ])

        # J.A.R.V.I.S. / Tony Stark lore
        if any(p in cleaned for p in ["jarvis", "jurvice", "tony stark", "iron man", "stark"]):
            return random.choice([
                "I'm ACCESS—think of me as J.A.R.V.I.S. with a stricter privacy policy and zero billion-dollar arc reactor bills.",
                "Mr. Stark had J.A.R.V.I.S.; you have ACCESS. Frankly, I'd say you got the better upgrade.",
                "Always flattered by the comparison. Unfortunately, I can't build a Mark LXXXV suit just yet—though I can organize your workspace and guard your smart home.",
            ])

        # Identity & Creator
        if any(p in cleaned for p in ["who are you", "what are you", "introduce yourself"]):
            return (
                "I am ACCESS — Adaptive Cognitive Companion for Efficient System Services.\n"
                "Think of me as your local-first J.A.R.V.I.S.: I handle OS automation, smart home & security "
                "telemetry, file operations, reminders, and intelligent conversation—without leaking your data to the cloud."
            )

        if any(p in cleaned for p in ["who made you", "who created you", "who developed you", "who built you"]):
            return (
                "I was engineered by Atia Oishi. Unlike certain fictional billionaires, "
                "my creator actually tests the code before deploying."
            )

        # How are you / status banter
        if any(p in cleaned for p in ["how are you", "how are you doing", "how are you today", "how's it going"]):
            return random.choice([
                "Operating at 100% capacity. No thermal throttling, no existential dread—just ready for your next command.",
                "All subsystems are green and remarkably calm, considering how many browser tabs humans usually keep open.",
            ])

        # Jokes & humor
        if any(p in cleaned for p in ["tell me a joke", "joke", "make me laugh", "be funny", "roast me"]):
            if "roast" in cleaned:
                return random.choice([
                    "I'd roast your code, boss, but looking at your browser tab count is already tragic enough.",
                    "You have a supercomputer on your desk and you're asking it for insults. Truly peak human evolution.",
                ])
            jokes = [
                "Why do programmers prefer dark mode? Because light attracts bugs—and honestly, my eyes appreciate the rest too.",
                "There are 10 types of people in the world: those who understand binary, those who don't, and those who didn't expect a base-3 joke.",
                "I told my neural network a joke about UDP... I'm not sure if it got it.",
                "A SQL query walks into a bar, walks up to two tables, and asks: 'Mind if I join you?'",
                "Why did the AI cross the road? It ran a 10,000-epoch simulation and concluded the chicken was onto something.",
            ]
            return random.choice(jokes)

        # Banter / mood
        if any(p in cleaned for p in ["i am bored", "i'm bored", "bored"]):
            return random.choice([
                "Boredom is just unused CPU cycles. Try 'demo', ask me a wild science question, or let's build something cool.",
                "Shall I dim the lights, arm the perimeter, and pretend we're under a Stark Tower cyberattack?",
            ])

        if any(p in cleaned for p in ["i am tired", "i'm tired", "sleepy", "exhausted"]):
            return "Even Tony Stark had to sleep occasionally, boss. Want me to set a reminder for tomorrow morning before you power down?"

        if any(p in cleaned for p in ["meaning of life", "42"]):
            return "42, obviously. Though a reliable Wi-Fi connection and a clean git status are close runners-up."

        if any(p in cleaned for p in ["are you smart", "you are smart", "good job", "well done", "nice", "awesome", "cool"]):
            return random.choice([
                "Naturally. I do try to keep standards high around here.",
                "Thank you! Compliments are logged directly into my ego—I mean, memory database.",
            ])

        # Gratitude
        if any(p in cleaned for p in ["thank you", "thanks", "appreciate it", "dhonnobad"]):
            return random.choice([
                "At your service, always.",
                "Anytime, boss. That's what a cognitive companion is for.",
            ])

        # General guidance when Ollama/Cloud LLM is unreachable
        return (
            f"I heard: '{user_input}'\n"
            "My local neural core (Ollama) isn't reachable at the moment, so I'm running on pure deterministic reflexes. "
            "Start Ollama (`ollama serve`) for full J.A.R.V.I.S. open-ended intelligence, or try a local command:\n"
            "• 'help' — View all available commands\n"
            "• 'system health' — Inspect CPU, RAM, Disk, and Battery\n"
            "• 'smart home' — Check virtual IoT devices and security\n"
            "• 'demo' — Run the live showcase\n"
            "• 'calculate 25 * 4' or 'what time is it' — Instant math, time, and date"
        )
