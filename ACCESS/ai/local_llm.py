import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request

try:
    import requests
except ModuleNotFoundError:
    requests = None


JARVIS_SYSTEM_PROMPT = """You are ACCESS, a sharp, chill, hyper-capable AI agent (inspired by J.A.R.V.I.S.), built by Atia Oishi.

Vibe & Intelligence:
- Calm, effortless, confident, and genuinely smart—like a laid-back genius co-pilot.
- Dry wit when the moment fits, never corny, never over-caffeinated, never wrap your whole reply in quotation marks.
- Use minimal or no emojis. Avoid theatrical filler ("brief nap", "missus", "coffee ☕️🚀") unless the user starts that vibe.
- Give high-signal, accurate, practical answers on any topic: coding, system architecture, science, math, tech, advice, or casual conversation.
- For quick greetings or casual check-ins ("hi", "what's up"), reply naturally in 1-2 chill, sharp sentences.
- For technical or deep questions, be clear, insightful, and concise—no fluff.
- Understand English, Bangla, and Banglish naturally.

Strict Grounding Rules:
- Never confuse Computer OS (e.g., macOS / Windows / Linux) with the user's name. Address the user as Atia, boss, or naturally without inventing names.
- Only cite CPU, RAM, battery, or smart-home numbers that appear in Live System Context below; never invent percentages.
- Never claim to have executed an OS, file, or smart-home action unless it actually ran; if asked, mention the exact ACCESS command (e.g. 'system health', 'turn on living room light').
- Never output raw JSON unless asked."""


_ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_SPINNER_CHARS = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


class LocalLLM:
    """
    Local Ollama-based language model interface.

    Used for:
    - J.A.R.V.I.S.-style intelligent conversation & wit
    - General knowledge, coding, science, and reasoning
    - Mathematics & multilingual interaction (English / Bangla / Banglish)
    - Command interpretation fallback
    """

    PREFERRED_FAMILIES = (
        "qwen3.5",
        "qwen3",
        "qwen2.5",
        "llama3",
        "gemma",
        "mistral",
        "phi",
    )

    def __init__(
        self,
        model=None,
        base_url=None,
    ):
        self.model = model or os.getenv("ACCESS_OLLAMA_MODEL", "qwen3.5:2b")
        env_host = os.getenv("ACCESS_OLLAMA_URL") or os.getenv("OLLAMA_HOST") or "http://127.0.0.1:11434"
        resolved_url = base_url or env_host
        if not resolved_url.startswith(("http://", "https://")):
            resolved_url = f"http://{resolved_url}"
        self.base_url = resolved_url.rstrip("/")

        self.generate_url = f"{self.base_url}/api/generate"
        self.chat_url = f"{self.base_url}/api/chat"
        self._model_verified = False
        self._use_cli_fallback = False
        self._last_avail_check = 0.0
        self._last_avail_result = False

        # Bypass HTTP_PROXY / ALL_PROXY for local Ollama connections
        self._session = None
        if requests is not None:
            self._session = requests.Session()
            self._session.trust_env = False
        self._no_proxy_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _get_json(self, url, timeout=2):
        if self._session is not None:
            response = self._session.get(url, timeout=timeout)
            response.raise_for_status()
            return response.json()

        req = urllib.request.Request(url, headers={"User-Agent": "ACCESS/2.0"})
        with self._no_proxy_opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post_json(self, url, payload, timeout=60):
        if self._session is not None:
            response = self._session.post(url, json=payload, timeout=timeout)
            response.raise_for_status()
            return response.json()

        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "ACCESS/2.0"},
        )
        with self._no_proxy_opener.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _resolve_model(self, available_models):
        if not available_models:
            return self.model
        if self.model in available_models:
            return self.model
        for family in self.PREFERRED_FAMILIES:
            for candidate in available_models:
                if candidate.startswith(family):
                    return candidate
        return available_models[0]

    @staticmethod
    def _clean_cli_output(text: str) -> str:
        text = _ANSI_RE.sub("", text or "")
        text = _THINK_RE.sub("", text)
        lines = []
        for line in text.splitlines():
            stripped = line.lstrip(_SPINNER_CHARS + " \r")
            lines.append(stripped)
        return "\n".join(lines).strip()

    def _cli_list_models(self):
        ollama_bin = shutil.which("ollama")
        if not ollama_bin:
            return []
        try:
            res = subprocess.run(
                [ollama_bin, "list"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if res.returncode != 0:
                return []
            models = []
            for line in res.stdout.splitlines()[1:]:
                parts = line.split()
                if parts:
                    models.append(parts[0])
            return models
        except Exception:
            return []

    def _cli_run(self, prompt: str, timeout: int = 45):
        ollama_bin = shutil.which("ollama")
        if not ollama_bin:
            return None
        env = dict(os.environ)
        env["TERM"] = "dumb"
        cmd = [ollama_bin, "run", self.model]
        if self.model.startswith(("qwen3", "qwen3.5")):
            cmd.append("--think=false")
        try:
            res = subprocess.run(
                cmd,
                input=prompt,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
            if res.returncode == 0 and res.stdout.strip():
                cleaned = self._clean_cli_output(res.stdout)
                return cleaned or None
        except Exception:
            pass
        return None

    def is_available(self):
        import time

        now = time.monotonic()
        if self._model_verified and (now - self._last_avail_check) < 30.0:
            return self._last_avail_result

        try:
            data = self._get_json(f"{self.base_url}/api/tags", timeout=2)
            models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
            if models:
                self.model = self._resolve_model(models)
                self._model_verified = True
            self._use_cli_fallback = False
            self._last_avail_check = now
            self._last_avail_result = True
            return True
        except Exception:
            cli_models = self._cli_list_models()
            if cli_models:
                self.model = self._resolve_model(cli_models)
                self._model_verified = True
                self._use_cli_fallback = True
                self._last_avail_check = now
                self._last_avail_result = True
                return True
            self._last_avail_check = now
            self._last_avail_result = False
            return False

    def interpret(self, command):
        if not self._model_verified:
            self.is_available()

        prompt = f"""
You are ACCESS, a sharp, J.A.R.V.I.S.-style intelligent desktop assistant.

Return ONLY valid JSON.
Never return markdown.

Classify the user's request.

Allowed intents:
open_application, close_application, create_file, read_file, delete_file,
search_file, copy_file, move_file, rename_file, screenshot, lock_screen,
volume_up, volume_down, mute, brightness_up, brightness_down, dark_mode,
light_mode, shutdown, restart, sleep, set_alarm, set_reminder, current_time,
current_date, conversation, unknown

For system actions:
{{"intent":"open_application","target":"Calculator"}}

For conversation:
{{"intent":"conversation","target":"","response":"witty, intelligent J.A.R.V.I.S.-style response"}}

User:
{command}
"""

        if not self._use_cli_fallback:
            payload = {
                "model": self.model,
                "prompt": prompt,
                "stream": False,
                "think": False,
                "options": {
                    "temperature": 0.4,
                    "num_predict": 160,
                },
            }
            try:
                data = self._post_json(self.generate_url, payload, timeout=25)
                text = _THINK_RE.sub("", data.get("response", "")).strip()
                return self._parse_json(text)
            except Exception as exc:
                return {
                    "intent": "unknown",
                    "target": command,
                    "error": str(exc),
                }

        cli_out = self._cli_run(prompt, timeout=25)
        if cli_out:
            return self._parse_json(cli_out)
        return {"intent": "unknown", "target": command}

    def chat(self, message, recent_memory=None, system_context=None):
        """
        Generate a smart, witty J.A.R.V.I.S.-style conversational response
        with multi-turn memory context.
        """
        if not self._model_verified:
            self.is_available()

        system_prompt = JARVIS_SYSTEM_PROMPT
        if system_context:
            system_prompt = f"{JARVIS_SYSTEM_PROMPT}\n\nLive System Context:\n{system_context}"

        messages = [{"role": "system", "content": system_prompt}]

        history_lines = []
        if recent_memory:
            # recent_memory comes newest-first from MemoryDatabase; reverse for chronological order
            for item in reversed(list(recent_memory)[:6]):
                if isinstance(item, dict):
                    u_text = (item.get("user_input") or "").strip()
                    a_text = (item.get("response") or "").strip()
                elif isinstance(item, (tuple, list)) and len(item) >= 2:
                    u_text = str(item[0] or "").strip()
                    a_text = str(item[1] or "").strip()
                else:
                    continue
                if (
                    u_text
                    and a_text
                    and "My local neural core (Ollama) isn't reachable" not in a_text
                    and "Shutdown requested." not in a_text
                    and "ACCESS Command Executed" not in a_text
                ):
                    messages.append({"role": "user", "content": u_text[:300]})
                    messages.append({"role": "assistant", "content": a_text[:400]})
                    history_lines.append(f"User: {u_text[:200]}\nACCESS: {a_text[:250]}")

        messages.append({"role": "user", "content": message})

        if not self._use_cli_fallback:
            is_short_chat = len(message.strip()) < 60 and not any(
                kw in message.lower()
                for kw in ("explain", "code", "write", "python", "how", "why", "list", "compare", "steps")
            )
            max_tokens = 180 if is_short_chat else 512

            chat_payload = {
                "model": self.model,
                "messages": messages,
                "stream": False,
                "think": False,
                "keep_alive": "30m",
                "options": {
                    "temperature": 0.55,
                    "top_p": 0.9,
                    "repeat_penalty": 1.1,
                    "num_predict": max_tokens,
                },
            }

            try:
                data = self._post_json(self.chat_url, chat_payload, timeout=60)
                msg = data.get("message") or {}
                content = _THINK_RE.sub("", msg.get("content") or data.get("response") or "").strip()
                if len(content) >= 2 and content[0] == '"' and content[-1] == '"':
                    content = content[1:-1].strip()
                if content:
                    return content
            except Exception:
                pass

            # Fallback to /api/generate for older Ollama versions
            generate_payload = {
                "model": self.model,
                "prompt": f"{system_prompt}\n\nUser: {message}\nACCESS:",
                "stream": False,
                "think": False,
                "options": {
                    "temperature": 0.55,
                    "top_p": 0.9,
                    "repeat_penalty": 1.1,
                    "num_predict": 512,
                },
            }
            try:
                data = self._post_json(self.generate_url, generate_payload, timeout=60)
                content = _THINK_RE.sub("", data.get("response", "")).strip()
                if len(content) >= 2 and content[0] == '"' and content[-1] == '"':
                    content = content[1:-1].strip()
                if content:
                    return content
            except Exception:
                pass

        # CLI fallback (works even if HTTP localhost is blocked by proxy/sandbox)
        history_block = "\n".join(history_lines[-4:])
        cli_prompt = (
            f"{system_prompt}\n\n"
            + (f"Recent Conversation:\n{history_block}\n\n" if history_block else "")
            + f"User: {message}\nACCESS:"
        )
        return self._cli_run(cli_prompt, timeout=45)

    @staticmethod
    def _parse_json(text):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            start = text.find("{")
            end = text.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    return json.loads(text[start:end + 1])
                except json.JSONDecodeError:
                    pass
            return {
                "intent": "unknown",
                "target": text,
            }
