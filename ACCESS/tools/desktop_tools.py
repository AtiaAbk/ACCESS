"""Validated desktop tool suite for ACCESS (used by CommandRouter and LLMBrain)."""

from __future__ import annotations

import platform
import shutil
import subprocess
from pathlib import Path

from tools.system_tools import SystemControl


class DesktopToolbox:
    """Unified, validated desktop action tools with concise confirmations."""

    ALLOWED_TOOLS = {
        "open_app",
        "close_app",
        "search_web",
        "open_url",
        "set_volume",
        "set_brightness",
        "media_control",
        "screenshot",
        "type_text",
        "press_keys",
        "open_folder",
        "system_info",
        "get_time_date",
        "clipboard_get",
        "clipboard_set",
        "window_manage",
    }

    DANGEROUS_TOOLS = {"delete_file", "shutdown", "restart"}

    def __init__(self, system: SystemControl | None = None):
        self.system = system or SystemControl()
        self.os_name = platform.system()

    def set_brightness(self, percent: int) -> str:
        level = max(5, min(100, int(percent)))
        if self.os_name == "Darwin":
            if shutil.which("brightness") is None:
                return "Brightness tool isn't installed, Boss."
            try:
                subprocess.run(["brightness", f"{level / 100.0:.2f}"], check=True)
                return f"Brightness set to {level}%."
            except Exception:
                return "Couldn't adjust brightness, Boss."
        return f"Brightness control isn't supported on {self.os_name}."

    def type_text(self, text: str) -> str:
        content = str(text or "")
        if not content:
            return "Nothing to type, Boss."
        try:
            import pyautogui

            pyautogui.write(content, interval=0.02)
            return "Typed."
        except Exception:
            if self.os_name == "Darwin":
                try:
                    subprocess.run(
                        [
                            "osascript",
                            "-e",
                            "on run argv",
                            "-e",
                            'tell application "System Events" to keystroke (item 1 of argv)',
                            "-e",
                            "end run",
                            content,
                        ],
                        check=True,
                    )
                    return "Typed."
                except Exception:
                    pass
        return "Couldn't type text, Boss."

    def press_keys(self, keys: str) -> str:
        combo = [k.strip().lower() for k in str(keys or "").replace("-", "+").split("+") if k.strip()]
        if not combo:
            return "No keys specified."
        key_map = {"cmd": "command", "ctrl": "control", "alt": "option", "win": "command"}
        mapped = [key_map.get(k, k) for k in combo]
        try:
            import pyautogui

            pyautogui.hotkey(*mapped)
            return "Done, Boss."
        except Exception:
            return "Couldn't press those keys, Boss."

    def clipboard_get(self) -> str:
        try:
            if self.os_name == "Darwin":
                res = subprocess.run(["pbpaste"], capture_output=True, text=True, check=True)
                val = res.stdout.strip()
                return val if val else "Clipboard's empty, Boss."
            import pyperclip

            val = pyperclip.paste()
            return val if val else "Clipboard's empty, Boss."
        except Exception:
            return "Couldn't read clipboard, Boss."

    def clipboard_set(self, text: str) -> str:
        val = str(text or "")
        try:
            if self.os_name == "Darwin":
                subprocess.run(["pbcopy"], input=val, text=True, check=True)
                return "Copied to clipboard."
            import pyperclip

            pyperclip.copy(val)
            return "Copied to clipboard."
        except Exception:
            return "Couldn't copy to clipboard, Boss."

    def window_manage(self, action: str) -> str:
        act = (action or "").strip().lower()
        if self.os_name != "Darwin":
            return f"Window control isn't supported on {self.os_name}."
        scripts = {
            "minimize": 'tell application "System Events" to keystroke "m" using command down',
            "switch": 'tell application "System Events" to key code 48 using command down',
            "hide": 'tell application "System Events" to keystroke "h" using command down',
            "maximize": 'tell application "System Events" to keystroke "f" using {command down, control down}',
        }
        script = scripts.get(act)
        if not script:
            return "Try minimize, maximize, hide, or switch."
        try:
            subprocess.run(["osascript", "-e", script], check=True)
            return "Done, Boss."
        except Exception:
            return "Couldn't manage that window, Boss."

    def execute_tool(self, tool_name: str, args: dict) -> str:
        """Execute a validated tool call from LLMBrain."""
        if tool_name not in self.ALLOWED_TOOLS:
            return "Unknown tool."
        args = args or {}

        if tool_name == "open_app":
            res = self.system.open_application(str(args.get("app", "")))
            if "not found" in res.lower() or "unable" in res.lower():
                return f"Couldn't open that, Boss. {res}"
            return "Opened." if "Opening" in res else res

        if tool_name == "close_app":
            return self.system.close_application(str(args.get("app", "")))

        if tool_name == "search_web":
            return self.system.web_search(str(args.get("query", "")), site=str(args.get("site", "google")))

        if tool_name == "open_url":
            return self.system.open_url(str(args.get("url", "")))

        if tool_name == "set_volume":
            return self.system.set_volume(int(args.get("level", 50)))

        if tool_name == "set_brightness":
            return self.set_brightness(int(args.get("level", 70)))

        if tool_name == "media_control":
            return self.system.media_control(str(args.get("action", "play_pause")))

        if tool_name == "type_text":
            return self.type_text(str(args.get("text", "")))

        if tool_name == "press_keys":
            return self.press_keys(str(args.get("keys", "")))

        if tool_name == "open_folder":
            return self.system.open_folder(str(args.get("folder", "downloads")))

        if tool_name == "clipboard_get":
            return self.clipboard_get()

        if tool_name == "clipboard_set":
            return self.clipboard_set(str(args.get("text", "")))

        if tool_name == "window_manage":
            return self.window_manage(str(args.get("action", "minimize")))

        return "Done, Boss."
