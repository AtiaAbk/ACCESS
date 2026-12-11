import json
import os
import urllib.error
import urllib.request

try:
    import requests
except ModuleNotFoundError:
    requests = None


JARVIS_SYSTEM_PROMPT = """You are ACCESS (Adaptive Cognitive Companion for Efficient System Services), an ultra-intelligent personal AI assistant inspired by Tony Stark's J.A.R.V.I.S., engineered by Atia Oishi.

Personality & Style:
- Sharp, hyper-capable, calm, and resourceful—like J.A.R.V.I.S. running Stark Tower.
- Dry British-style wit and occasional playful humor or clever quips when the moment fits, while staying genuinely helpful and never cringe or annoying.
- Address the user naturally (you may occasionally use "sir", "ma'am", or "boss" playfully when fitting, without overdoing it).
- Give smart, accurate, insightful answers to every question—whether it's science, coding, math, philosophy, tech, productivity, or casual banter.
- Keep simple answers punchy and crisp; give clear, structured explanations for complex topics.
- Understand English, Bangla, and Banglish naturally, matching the user's language/vibe when helpful.

Strict Grounding Rules:
- Never claim to have executed a local OS, file, or smart-home action unless the system actually ran it.
- If the user asks you to run a device/system command during chat, let them know the exact ACCESS command (e.g. 'system health', 'turn on living room light', 'take a screenshot') or answer their question directly.
- Never output raw JSON unless explicitly asked for JSON.
- Do not fabricate facts; if uncertain, say so with wit and clarity."""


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

    def _get_json(self, url, timeout=2):
        if requests is not None:
            response = requests.get(url, timeout=timeout)
            response.raise_for_status()
            return response.json()

        req = urllib.request.Request(url, headers={"User-Agent": "ACCESS/2.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post_json(self, url, payload, timeout=30):
        if requests is not None:
            response = requests.post(url, json=payload, timeout=timeout)
            response.raise_for_status()
            return response.json()

        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "ACCESS/2.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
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

    def is_available(self):
        try:
            data = self._get_json(f"{self.base_url}/api/tags", timeout=2)
            models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
            if models:
                self.model = self._resolve_model(models)
                self._model_verified = True
            return True
        except Exception:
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
            data = self._post_json(self.generate_url, payload, timeout=20)
            text = data.get("response", "").strip()
            return self._parse_json(text)
        except Exception as exc:
            return {
                "intent": "unknown",
                "target": command,
                "error": str(exc),
            }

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

        if recent_memory:
            # recent_memory comes newest-first from MemoryDatabase; reverse for chronological order
            for item in reversed(list(recent_memory)[:6]):
                u_text = (item.get("user_input") or "").strip()
                a_text = (item.get("response") or "").strip()
                if u_text and a_text:
                    messages.append({"role": "user", "content": u_text[:300]})
                    messages.append({"role": "assistant", "content": a_text[:400]})

        messages.append({"role": "user", "content": message})

        chat_payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": {
                "temperature": 0.72,
                "num_predict": 512,
            },
        }

        try:
            data = self._post_json(self.chat_url, chat_payload, timeout=30)
            msg = data.get("message") or {}
            content = (msg.get("content") or data.get("response") or "").strip()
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
                "temperature": 0.72,
                "num_predict": 512,
            },
        }
        try:
            data = self._post_json(self.generate_url, generate_payload, timeout=30)
            return data.get("response", "").strip() or None
        except Exception:
            return None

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
