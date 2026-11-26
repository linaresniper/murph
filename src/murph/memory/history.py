"""Guarda y recupera charlas de la CLI como archivos JSON."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any


class ConversationStore:
    def __init__(self, root: Path) -> None:
        self.directory = root / "data" / "conversations"
        self.directory.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _filename(name: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9ÁÉÍÓÚáéíóúñÑ_-]+", "_", name).strip("_")
        return (safe or "charla") + ".json"

    def _path(self, name: str) -> Path:
        return self.directory / self._filename(name)

    def save(self, name: str, messages: list[dict[str, Any]]) -> Path:
        path = self._path(name)
        payload = {
            "name": name,
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "messages": messages,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def load(self, name: str) -> list[dict[str, Any]]:
        path = self._path(name)
        if not path.exists():
            raise FileNotFoundError(f"No existe la charla '{name}'")
        data = json.loads(path.read_text(encoding="utf-8"))
        return list(data.get("messages", []))

    def exists(self, name: str) -> bool:
        return self._path(name).exists()

    def delete(self, name: str) -> bool:
        path = self._path(name)
        if not path.exists():
            return False
        path.unlink()
        return True

    def list(self) -> list[dict[str, Any]]:
        items = []
        for path in sorted(self.directory.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            messages = data.get("messages", [])
            preview = next(
                (str(m.get("content", ""))[:80] for m in messages if m.get("role") == "user"),
                "(sin mensajes)",
            )
            items.append(
                {
                    "name": data.get("name", path.stem),
                    "saved_at": data.get("saved_at", ""),
                    "messages": len(messages),
                    "preview": preview.replace("\n", " "),
                }
            )
        return items

    def latest(self) -> str | None:
        items = self.list()
        return items[0]["name"] if items else None

    @staticmethod
    def suggest_name() -> str:
        return "charla-" + datetime.now().strftime("%Y%m%d-%H%M%S")
