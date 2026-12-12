"""
ACCESS Intent Router
--------------------
Deterministic command parser for ACCESS.

Design goal:
- Normal sentences are NOT treated as commands.
- Explicit system commands are detected reliably.
- Commands can appear inside polite/natural-language prompts.
- Multiple explicit commands separated by "then" / "and then" can be
  returned by route_all().
"""

from dataclasses import dataclass
import re


@dataclass
class Intent:
    name: str
    target: str = ""
    confidence: float = 0.0


class IntentRouter:
    """Detect explicit desktop commands without hijacking normal chat."""

    APPLICATION_ALIASES = {
        "chrome": "Google Chrome",
        "google chrome": "Google Chrome",
        "calculator": "Calculator",
        "calc": "Calculator",
        "vscode": "Visual Studio Code",
        "vs code": "Visual Studio Code",
        "visual studio code": "Visual Studio Code",
        "terminal": "Terminal",
        "notepad": "Notepad",
        "file explorer": "File Explorer",
        "explorer": "File Explorer",
        "files": "File Explorer",
        "task manager": "Task Manager",
        "taskmgr": "Task Manager",
        "paint": "Paint",
        "safari": "Safari",
        "finder": "Finder",
    }

    _POLITE_PREFIX = re.compile(
        r"^(?:please|kindly|can you|could you|would you|"
        r"would you please|can you please|could you please)\s+",
        re.I,
    )

    _SYSTEM_COMMANDS = {
        "screenshot": "screenshot",
        "take screenshot": "screenshot",
        "take a screenshot": "screenshot",
        "capture screenshot": "screenshot",
        "capture a screenshot": "screenshot",

        "shutdown": "shutdown",
        "shut down": "shutdown",
        "power off": "shutdown",
        "power off computer": "shutdown",
        "power off the computer": "shutdown",
        "turn off computer": "shutdown",
        "turn off the computer": "shutdown",

        "restart": "restart",
        "restart computer": "restart",
        "restart the computer": "restart",
        "reboot": "restart",
        "reboot computer": "restart",
        "reboot the computer": "restart",

        "sleep": "sleep",
        "sleep computer": "sleep",
        "put computer to sleep": "sleep",
        "put the computer to sleep": "sleep",

        "lock": "lock_screen",
        "lock screen": "lock_screen",
        "lock the screen": "lock_screen",
        "lock computer": "lock_screen",
        "lock the computer": "lock_screen",

        "volume up": "volume_up",
        "increase volume": "volume_up",
        "increase the volume": "volume_up",
        "turn volume up": "volume_up",
        "turn the volume up": "volume_up",
        "louder": "volume_up",

        "volume down": "volume_down",
        "decrease volume": "volume_down",
        "decrease the volume": "volume_down",
        "turn volume down": "volume_down",
        "turn the volume down": "volume_down",
        "lower volume": "volume_down",
        "lower the volume": "volume_down",
        "quieter": "volume_down",

        "mute": "mute",
        "mute volume": "mute",
        "mute sound": "mute",
        "mute audio": "mute",

        "brightness up": "brightness_up",
        "increase brightness": "brightness_up",
        "increase the brightness": "brightness_up",
        "turn brightness up": "brightness_up",
        "turn the brightness up": "brightness_up",
        "brighter": "brightness_up",

        "brightness down": "brightness_down",
        "decrease brightness": "brightness_down",
        "decrease the brightness": "brightness_down",
        "turn brightness down": "brightness_down",
        "turn the brightness down": "brightness_down",
        "lower brightness": "brightness_down",
        "lower the brightness": "brightness_down",
        "darker": "brightness_down",

        "dark mode": "dark_mode",
        "darkmode": "dark_mode",
        "turn on dark mode": "dark_mode",
        "turn on darkmode": "dark_mode",
        "turn dark mode on": "dark_mode",
        "turn darkmode on": "dark_mode",
        "enable dark mode": "dark_mode",
        "enable darkmode": "dark_mode",
        "switch to dark mode": "dark_mode",
        "switch to darkmode": "dark_mode",

        "light mode": "light_mode",
        "lightmode": "light_mode",
        "white mode": "light_mode",
        "whitemode": "light_mode",
        "turn on light mode": "light_mode",
        "turn on lightmode": "light_mode",
        "turn on white mode": "light_mode",
        "turn on whitemode": "light_mode",
        "turn light mode on": "light_mode",
        "turn lightmode on": "light_mode",
        "turn white mode on": "light_mode",
        "turn whitemode on": "light_mode",
        "enable light mode": "light_mode",
        "enable lightmode": "light_mode",
        "enable white mode": "light_mode",
        "enable whitemode": "light_mode",
        "switch to light mode": "light_mode",
        "switch to lightmode": "light_mode",
        "switch to white mode": "light_mode",
        "switch to whitemode": "light_mode",
    }

    _EXACT_SPECIAL = {
        "who are you": "about",
        "what are you": "about",
        "introduce yourself": "about",
        "tell me about yourself": "about",
        "about": "about",
        "help": "help",
        "commands": "help",
        "status": "status",
        "system status": "system_status",
        "system health": "system_status",
        "health": "system_status",
        "battery": "battery_status",
        "battery status": "battery_status",
        "cpu": "cpu_status",
        "cpu usage": "cpu_status",
        "memory": "memory_status",
        "memory usage": "memory_status",
        "ram": "memory_status",
        "ram usage": "memory_status",
        "clear": "clear",
        "demo": "demo",
        "live demo": "demo",
        "start demo": "demo",
        "reminders": "list_reminders",
        "show reminders": "list_reminders",
        "list reminders": "list_reminders",
        "my reminders": "list_reminders",
        "rl stats": "rl_stats",
        "learning status": "rl_stats",
        "reinforcement learning": "rl_stats",
        "smart home": "smart_home",
        "smart home status": "smart_home",
        "home status": "smart_home",
        "house status": "smart_home",
        "security status": "security_status",
        "disarm security": "disarm_security",
        "emergency alarm": "emergency_alarm",
        "trigger alarm": "emergency_alarm",
        "test alarm": "emergency_alarm",
        "exit": "exit",
        "quit": "exit",
        "bye": "exit",
        "goodbye": "exit",
        "close access": "exit",
        "exit access": "exit",
        "quit access": "exit",
        "exit now": "exit",
        "please exit": "exit",
    }

    def _clean(self, text: str) -> str:
        text = " ".join((text or "").strip().split())
        text = self._POLITE_PREFIX.sub("", text).strip()
        return text.rstrip("?!.,").strip()

    def route_all(self, user_input: str) -> list[Intent]:
        """
        Return every explicit command in a prompt.

        We only split on strong command separators ("then", "and then",
        semicolon/newline). This prevents ordinary conversation containing
        the word "and" from being accidentally split into commands.
        """
        text = " ".join((user_input or "").strip().split())
        if not text:
            return [Intent(name="empty", confidence=1.0)]

        parts = re.split(r"\s+(?:and\s+then|then)\s+|[;\n]+", text, flags=re.I)
        intents = []

        for part in parts:
            part = part.strip()
            if not part:
                continue
            intent = self.route(part)
            if intent.name != "unknown":
                intents.append(intent)

        return intents

    def route(self, user_input: str) -> Intent:
        command = self._clean(user_input)

        if not command:
            return Intent("empty", confidence=1.0)

        lower = command.casefold()

        # Exact special commands only.
        if lower in self._EXACT_SPECIAL:
            return Intent(self._EXACT_SPECIAL[lower], confidence=1.0)

        # Exact known system commands.
        if lower in self._SYSTEM_COMMANDS:
            return Intent(self._SYSTEM_COMMANDS[lower], confidence=1.0)

        # A command can be embedded after a short natural-language prefix.
        # Avoid hijacking questions or explanatory sentences ("how do I open...", "why did it close...").
        normalized = re.sub(r"^[,:-]+\s*", "", lower)
        is_question = bool(
            re.match(r"^(?:what|why|how|when|where|who|which|explain|tell me about)\b", normalized, re.I)
            or normalized.endswith("?")
        )

        # Exact volume % ("set volume to 50", "volume 80%")
        vol_match = re.search(r"\b(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*%?\b", normalized, re.I)
        if vol_match:
            return Intent("set_volume", vol_match.group(1), 1.0)

        # Standard folders ("open downloads", "open desktop", "open documents")
        folder_match = re.search(r"\bopen\s+(?:my\s+|the\s+)?(downloads|download|desktop|documents|document|home)\b", normalized, re.I)
        if folder_match:
            return Intent("open_folder", folder_match.group(1).lower(), 1.0)

        # Web shortcuts & search ("open youtube", "open google", "search ...", "youtube ...")
        if re.search(r"\bopen\s+youtube\b", normalized, re.I):
            return Intent("open_url", "https://www.youtube.com", 1.0)
        if re.search(r"\bopen\s+google\b", normalized, re.I):
            return Intent("open_url", "https://www.google.com", 1.0)
        if re.search(r"\bopen\s+github\b", normalized, re.I):
            return Intent("open_url", "https://github.com", 1.0)
        if re.search(r"\bopen\s+gmail\b", normalized, re.I):
            return Intent("open_url", "https://mail.google.com", 1.0)

        yt_search = re.search(r"^(?:search\s+youtube\s+for|youtube\s+search|play\s+on\s+youtube)\s+(.+)$", normalized, re.I)
        if yt_search:
            return Intent("youtube_search", yt_search.group(1).strip(), 1.0)

        web_search = re.search(r"^(?:google|search\s+google\s+for|search\s+web\s+for|search\s+for)\s+(.+)$", normalized, re.I)
        if web_search:
            return Intent("web_search", web_search.group(1).strip(), 1.0)

        # Media controls
        if re.search(r"^(?:play|pause|resume)\s*(?:music|song|track)?$", normalized, re.I):
            return Intent("media_play_pause", "", 1.0)
        if re.search(r"^(?:next\s+(?:song|track)|skip\s+(?:song|track))$", normalized, re.I):
            return Intent("media_next", "", 1.0)
        if re.search(r"^(?:previous\s+(?:song|track)|last\s+(?:song|track))$", normalized, re.I):
            return Intent("media_previous", "", 1.0)

        # Application open/close (only for imperative requests, never questions).
        if not is_question:
            match = re.search(
                r"\b(?:open|launch|start)\s+(.+?)(?=\s+(?:and\s+then|then)\s+|[,!?;]|$)",
                normalized,
                re.I,
            )
            if match:
                target = match.group(1).strip()
                if target and not target.startswith(("a ", "an ", "to ", "explaining", "talking", "asking")):
                    target = self.APPLICATION_ALIASES.get(target.casefold(), target)
                    return Intent("open_application", target, 1.0)

            match = re.search(
                r"\b(?:close|quit|stop)\s+(.+?)(?=\s+(?:and\s+then|then)\s+|[,!?;]|$)",
                normalized,
                re.I,
            )
            if match:
                target = match.group(1).strip()
                if target and not target.startswith(("to ", "talking", "asking", "doing")):
                    target = self.APPLICATION_ALIASES.get(target.casefold(), target)
                    return Intent("close_application", target, 1.0)

        # File operations require the explicit word "file" for safety.
        match = re.search(
            r"\bcreate\s+(?:a\s+)?file\s+(.+?)(?=\s+(?:and\s+then|then)\s+|[,!?;]|$)",
            normalized,
            re.I,
        )
        if match:
            return Intent("create_file", match.group(1).strip(), 1.0)

        match = re.search(
            r"\bread\s+(?:the\s+)?file\s+(.+?)(?=\s+(?:and\s+then|then)\s+|[,!?;]|$)",
            normalized,
            re.I,
        )
        if match:
            return Intent("read_file", match.group(1).strip(), 1.0)

        match = re.search(
            r"\b(?:delete|remove)\s+(?:the\s+)?file\s+(.+?)(?=\s+(?:and\s+then|then)\s+|[,!?;]|$)",
            normalized,
            re.I,
        )
        if match:
            return Intent("delete_file", match.group(1).strip(), 1.0)

        match = re.search(
            r"\b(?:search|find)\s+(?:for\s+)?(?:the\s+)?file\s+(.+?)(?=\s+(?:and\s+then|then)\s+|[,!?;]|$)",
            normalized,
            re.I,
        )
        if match:
            return Intent("search_file", match.group(1).strip(), 1.0)

        match = re.search(
            r"\bcopy\s+(?:the\s+)?file\s+(.+?)\s+to\s+(.+?)(?:[,!?;]|$)",
            normalized,
            re.I,
        )
        if match:
            return Intent(
                "copy_file",
                f"{match.group(1).strip()}|{match.group(2).strip()}",
                1.0,
            )

        match = re.search(
            r"\bmove\s+(?:the\s+)?file\s+(.+?)\s+to\s+(.+?)(?:[,!?;]|$)",
            normalized,
            re.I,
        )
        if match:
            return Intent(
                "move_file",
                f"{match.group(1).strip()}|{match.group(2).strip()}",
                1.0,
            )

        match = re.search(
            r"\brename\s+(?:the\s+)?file\s+(.+?)\s+to\s+(.+?)(?:[,!?;]|$)",
            normalized,
            re.I,
        )
        if match:
            return Intent(
                "rename_file",
                f"{match.group(1).strip()}|{match.group(2).strip()}",
                1.0,
            )

        # Workspace presets
        if re.search(r"\bprepare\s+(?:my\s+)?development\s+workspace\b", normalized, re.I):
            return Intent("multi_step_plan", "development workspace", 1.0)
        if re.search(r"\bprepare\s+(?:my\s+)?writing\s+workspace\b", normalized, re.I):
            return Intent("multi_step_plan", "writing workspace", 1.0)
        if re.search(r"\bprepare\s+(?:my\s+)?presentation(?:\s+workspace)?\b", normalized, re.I):
            return Intent("multi_step_plan", "presentation workspace", 1.0)

        # Reminders
        if re.search(r"^remind\s+me\s+(?:in|at|tomorrow\s+at)\s+", normalized, re.I):
            return Intent("set_reminder", command, 1.0)
        cancel_reminder_match = re.search(r"^(?:cancel|delete)\s+reminder\s+([a-f0-9-]+)$", normalized, re.I)
        if cancel_reminder_match:
            return Intent("cancel_reminder", cancel_reminder_match.group(1), 1.0)

        # Smart Home & Security
        if re.search(r"\b(?:arm|set)\s+security\b", normalized, re.I):
            return Intent("arm_security", command, 1.0)
        if re.search(r"\b(?:disarm|deactivate)\s+security\b", normalized, re.I):
            return Intent("disarm_security", command, 1.0)
        if re.search(r"\b(?:lock|unlock)\s+(?:the\s+)?(?:front\s+)?door\b", normalized, re.I):
            return Intent("smart_home", command, 1.0)
        if re.search(r"\b(?:set|change|turn)?\s*(?:thermostat|ac|air conditioner|temp|temperature)\s*(?:to)?\s*\d{1,2}\b", normalized, re.I):
            return Intent("smart_home", command, 1.0)
        if re.search(r"\b(?:open|close)\s+(?:the\s+)?curtains?\b", normalized, re.I):
            return Intent("smart_home", command, 1.0)
        if re.search(r"\b(?:turn on|turn off|switch on|switch off)\s+(?:the\s+)?(?:living room|bedroom|kitchen|balcony|water pump|curtain|light|pump)\b", normalized, re.I):
            return Intent("smart_home", command, 1.0)

        # Brightness max/min/up/down (including common typo 'brighness')
        if re.search(r"\b(?:max|maximum|full|100%?)\b.*\bbrigh?t?ness\b|\bbrigh?t?ness\b.*\b(?:max|maximum|full|100%?)\b", normalized, re.I):
            return Intent("brightness_max", confidence=1.0)
        if re.search(r"\b(?:min|minimum|lowest)\b.*\bbrigh?t?ness\b|\bbrigh?t?ness\b.*\b(?:min|minimum|lowest)\b", normalized, re.I):
            return Intent("brightness_min", confidence=1.0)

        # Dark / Light mode with optional articles and "turn off" / "disable"
        if re.search(r"\b(?:turn\s+off|switch\s+off|disable)\s+(?:the\s+)?dark\s*mode\b|\bdark\s*mode\s+off\b", normalized, re.I):
            return Intent("light_mode", confidence=1.0)
        if re.search(r"\b(?:turn\s+on|switch\s+on|enable)\s+(?:the\s+)?dark\s*mode\b|\bdark\s*mode\s+on\b", normalized, re.I):
            return Intent("dark_mode", confidence=1.0)
        if re.search(r"\b(?:turn\s+off|switch\s+off|disable)\s+(?:the\s+)?(?:light|white)\s*mode\b|\b(?:light|white)\s*mode\s+off\b", normalized, re.I):
            return Intent("dark_mode", confidence=1.0)
        if re.search(r"\b(?:turn\s+on|switch\s+on|enable)\s+(?:the\s+)?(?:light|white)\s*mode\b|\b(?:light|white)\s*mode\s+on\b", normalized, re.I):
            return Intent("light_mode", confidence=1.0)

        # Direct Math
        math_calc_match = re.search(r"^(?:calculate|solve|what is)\s+([0-9\s\+\-\*\/\(\)\.\%\^]+)$", normalized, re.I)
        if math_calc_match:
            expr = math_calc_match.group(1).strip()
            if any(op in expr for op in "+-*/%^"):
                return Intent("calculate", expr, 1.0)

        # For short system commands embedded in a prompt, require a command
        # phrase plus a command-like cue. This avoids hijacking statements
        # such as "How does dark mode work?"
        cue = re.search(
            r"\b(?:please|can you|could you|would you|"
            r"turn|increase|decrease|enable|disable|switch|"
            r"put|make|set|take|capture|lock|mute|unmute)\b",
            normalized,
            re.I,
        )
        if cue:
            for phrase, intent_name in sorted(
                self._SYSTEM_COMMANDS.items(),
                key=lambda item: len(item[0]),
                reverse=True,
            ):
                if re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", normalized, re.I):
                    return Intent(intent_name, confidence=1.0)

        return Intent("unknown", target=command, confidence=0.0)
