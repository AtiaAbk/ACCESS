"""LLMBrain: streaming chat + strict validated JSON tool calling for lite LLMs."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator

from ai.local_llm import LocalLLM
from config.loader import load_system_prompt
from core.state_manager import StateManager
from tools.desktop_tools import DesktopToolbox


_TOOL_FEW_SHOT = """You can EITHER reply normally OR call ONE tool using strict JSON.
Available tools:
- open_app: {"tool": "open_app", "args": {"app": "Chrome"}}
- close_app: {"tool": "close_app", "args": {"app": "Safari"}}
- search_web: {"tool": "search_web", "args": {"query": "python", "site": "google"}}
- open_url: {"tool": "open_url", "args": {"url": "https://youtube.com"}}
- set_volume: {"tool": "set_volume", "args": {"level": 50}}
- set_brightness: {"tool": "set_brightness", "args": {"level": 80}}
- media_control: {"tool": "media_control", "args": {"action": "play_pause"}}
- type_text: {"tool": "type_text", "args": {"text": "hello"}}
- press_keys: {"tool": "press_keys", "args": {"keys": "cmd+c"}}
- open_folder: {"tool": "open_folder", "args": {"folder": "downloads"}}
- clipboard_get: {"tool": "clipboard_get", "args": {}}
- clipboard_set: {"tool": "clipboard_set", "args": {"text": "hi"}}
- window_manage: {"tool": "window_manage", "args": {"action": "minimize"}}

Examples:
User: "ক্রোম খোলো" -> {"tool": "open_app", "args": {"app": "Google Chrome"}}
User: "ভলিউম ৫০ করো" -> {"tool": "set_volume", "args": {"level": 50}}
User: "youtube e lo-fi search koro" -> {"tool": "search_web", "args": {"query": "lo-fi", "site": "youtube"}}
User: "copy koro" -> {"tool": "press_keys", "args": {"keys": "cmd+c"}}
User: "what's the capital of France?" -> {"tool": null, "reply": "Paris, Boss."}

Return ONLY valid JSON with either {"tool": "...", "args": {...}} or {"tool": null, "reply": "..."}."""


class LLMBrain:
    """Short-history, streaming & tool-calling LLM interface."""

    def __init__(
        self,
        local_llm: LocalLLM | None = None,
        state_manager: StateManager | None = None,
    ):
        self.local_llm = local_llm or LocalLLM()
        self.state = state_manager or StateManager()

    def get_system_prompt(self, extra_context: str = "") -> str:
        base = load_system_prompt()
        if extra_context:
            return f"{base}\n\nContext:\n{extra_context}"
        return base

    @staticmethod
    def _extract_json(raw: str) -> dict | None:
        text = (raw or "").strip()
        try:
            obj = json.loads(text)
            return obj if isinstance(obj, dict) else None
        except Exception:
            start = text.find("{")
            end = text.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    obj = json.loads(text[start:end + 1])
                    return obj if isinstance(obj, dict) else None
                except Exception:
                    return None
        return None

    @staticmethod
    def _validate_tool_obj(obj: dict | None) -> dict | None:
        if not isinstance(obj, dict):
            return None
        tool = obj.get("tool")
        if tool is None:
            reply = obj.get("reply")
            if isinstance(reply, str) and reply.strip():
                return {"tool": None, "reply": reply.strip()}
            return None
        if tool in DesktopToolbox.ALLOWED_TOOLS and isinstance(obj.get("args", {}), dict):
            return {"tool": tool, "args": obj.get("args", {})}
        return None

    def plan_tool_or_reply(self, user_input: str, history: list | None = None, extra_context: str = "") -> dict | None:
        """
        Ask the lite LLM for strict JSON (tool call or short reply) with temperature=0.25.
        Retries once if malformed JSON is returned.
        """
        if not self.local_llm.is_available():
            return None

        system = f"{self.get_system_prompt(extra_context)}\n\n{_TOOL_FEW_SHOT}"
        messages = [{"role": "system", "content": system}]
        for item in reversed(list(history or [])[:6]):
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                messages.append({"role": "user", "content": str(item[0])[:200]})
                messages.append({"role": "assistant", "content": str(item[1])[:250]})
        messages.append({"role": "user", "content": user_input})

        for attempt in range(2):
            prompt_msgs = list(messages)
            if attempt == 1:
                prompt_msgs.append(
                    {"role": "user", "content": "Format error. Return ONLY valid JSON matching the schema."}
                )
            raw = self._call_ollama_chat(prompt_msgs, temperature=0.25, max_tokens=140)
            parsed = self._validate_tool_obj(self._extract_json(raw))
            if parsed is not None:
                return parsed
        return None

    def _call_ollama_chat(self, messages: list[dict], temperature: float = 0.45, max_tokens: int = 120) -> str:
        if self.local_llm._use_cli_fallback:
            prompt = "\n".join(f"{m['role']}: {m['content']}" for m in messages)
            return self.local_llm._cli_run(prompt, timeout=30) or ""
        payload = {
            "model": self.local_llm.model,
            "messages": messages,
            "stream": False,
            "think": False,
            "keep_alive": "30m",
            "options": {
                "temperature": temperature,
                "top_p": 0.9,
                "repeat_penalty": 1.1,
                "num_predict": max_tokens,
            },
        }
        try:
            data = self.local_llm._post_json(self.local_llm.chat_url, payload, timeout=45)
            msg = data.get("message") or {}
            return str(msg.get("content") or data.get("response") or "").strip()
        except Exception:
            return ""

    def stream_chat_sentences(
        self,
        user_input: str,
        history: list | None = None,
        extra_context: str = "",
        gen_id: int | None = None,
    ) -> Iterator[str]:
        """
        Stream LLM output sentence-by-sentence so TTS can start speaking on the
        first complete sentence and abort immediately on barge-in.
        """
        system = self.get_system_prompt(extra_context)
        messages = [{"role": "system", "content": system}]
        for item in reversed(list(history or [])[:6]):
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                u, a = str(item[0] or "").strip(), str(item[1] or "").strip()
                if u and a and "Shutdown requested" not in a:
                    messages.append({"role": "user", "content": u[:200]})
                    messages.append({"role": "assistant", "content": a[:250]})
        messages.append({"role": "user", "content": user_input})

        # Try streaming HTTP from Ollama
        if self.local_llm.is_available() and not self.local_llm._use_cli_fallback and self.local_llm._session is not None:
            payload = {
                "model": self.local_llm.model,
                "messages": messages,
                "stream": True,
                "think": False,
                "keep_alive": "30m",
                "options": {
                    "temperature": 0.45,
                    "top_p": 0.9,
                    "repeat_penalty": 1.1,
                    "num_predict": 140,
                },
            }
            try:
                with self.local_llm._session.post(
                    self.local_llm.chat_url, json=payload, stream=True, timeout=45
                ) as resp:
                    resp.raise_for_status()
                    buf = ""
                    for raw_line in resp.iter_lines(decode_unicode=True):
                        if self.state.is_interrupted(gen_id):
                            return
                        if not raw_line:
                            continue
                        try:
                            chunk = json.loads(raw_line)
                        except Exception:
                            continue
                        token = (chunk.get("message") or {}).get("content") or ""
                        buf += token
                        # Yield complete sentences immediately
                        while True:
                            m = re.search(r"^(.*?[.!?।])(?:\s+|$)", buf, re.DOTALL)
                            if not m:
                                break
                            sentence = m.group(1).strip()
                            buf = buf[m.end():]
                            if sentence:
                                yield sentence
                        if chunk.get("done"):
                            break
                    if buf.strip() and not self.state.is_interrupted(gen_id):
                        yield buf.strip()
                    return
            except Exception:
                pass

        # Fallback: non-streaming reply chunked by sentence
        raw = self.local_llm.chat(user_input, recent_memory=history, system_context=extra_context)
        if raw and not self.state.is_interrupted(gen_id):
            for part in re.split(r"(?<=[.!?।])\s+", raw.strip()):
                if part.strip():
                    yield part.strip()
