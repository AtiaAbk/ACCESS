"""Git-tracked portable knowledge & custom instructions store for ACCESS.

Stored in ACCESS/knowledge/instructions.json (tracked in Git, not gitignored)
so any instructions or facts taught to ACCESS travel with the repository when
cloned from GitHub onto any machine.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path


class KnowledgeStore:
    """Persist user-taught instructions and facts in a Git-tracked JSON file."""

    _TEACH_PATTERN = re.compile(
        r"^(?:remember(?:\s+that)?|learn(?:\s+that)?|teach(?:\s+me)?|save\s+instruction|note\s+that)\s*[:,-]?\s+(.+)$",
        re.IGNORECASE,
    )
    _FORGET_PATTERN = re.compile(
        r"^(?:forget|remove\s+instruction|delete\s+instruction)\s*[:,-]?\s+(.+)$",
        re.IGNORECASE,
    )

    def __init__(self, storage_path: str | Path | None = None):
        if storage_path is None:
            storage_path = (
                Path(__file__).resolve().parent.parent / "knowledge" / "instructions.json"
            )
        self.storage_path = Path(storage_path)
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self._items: list[dict] = self._load()

    def _load(self) -> list[dict]:
        if not self.storage_path.exists():
            self._save([])
            return []
        try:
            data = json.loads(self.storage_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
        return []

    def _save(self, items: list[dict] | None = None) -> None:
        payload = self._items if items is None else items
        self.storage_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def add(self, instruction: str, category: str = "user_instruction") -> dict:
        text = " ".join((instruction or "").strip().split())
        for existing in self._items:
            if existing.get("instruction", "").casefold() == text.casefold():
                return existing
        entry = {
            "id": len(self._items) + 1,
            "instruction": text,
            "category": category,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        self._items.append(entry)
        self._save()
        return entry

    def remove(self, keyword: str) -> int:
        key = (keyword or "").strip().casefold()
        if not key:
            return 0
        before = len(self._items)
        self._items = [
            item for item in self._items if key not in item.get("instruction", "").casefold()
        ]
        removed = before - len(self._items)
        if removed:
            self._save()
        return removed

    def list_all(self) -> list[dict]:
        return list(self._items)

    def as_prompt_block(self, limit: int = 12) -> str:
        if not self._items:
            return ""
        recent = self._items[-limit:]
        lines = ["User-Taught Persistent Instructions (always follow these):"]
        for item in recent:
            lines.append(f"- {item.get('instruction', '')}")
        return "\n".join(lines)

    def handle_command(self, user_input: str) -> str | None:
        text = (user_input or "").strip()
        lower = text.lower()

        if lower in {
            "what did i teach you",
            "show learned knowledge",
            "my instructions",
            "learned instructions",
            "knowledge",
        }:
            if not self._items:
                return (
                    "I don't have any custom instructions saved yet. "
                    "Teach me anytime by saying: 'remember that ...' or 'learn: ...'."
                )
            lines = [f"📚 Saved Instructions ({len(self._items)} stored in ACCESS/knowledge/instructions.json):"]
            for item in self._items[-15:]:
                lines.append(f"  {item.get('id')}. {item.get('instruction')}")
            return "\n".join(lines)

        teach_match = self._TEACH_PATTERN.match(text)
        if teach_match:
            rule = teach_match.group(1).strip()
            if rule:
                entry = self.add(rule)
                return (
                    f"Got it—I've saved that to my permanent knowledge base (#{entry['id']}): "
                    f"\"{entry['instruction']}\""
                )

        forget_match = self._FORGET_PATTERN.match(text)
        if forget_match:
            kw = forget_match.group(1).strip()
            count = self.remove(kw)
            if count:
                return f"Removed {count} saved instruction(s) matching '{kw}'."
            return f"No saved instructions matched '{kw}'."

        return None
