"""Carga de configuración y resolución de proveedores disponibles."""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

DEFAULT_CONFIG = Path("config/murph.yaml")


def load_dotenv(path: str | Path = ".env") -> None:
    """Carga un .env simple sin dependencias extra. No sobrescribe variables existentes."""
    file = Path(path)
    if not file.exists():
        return
    for raw in file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def _port_open(url: str, timeout: float = 0.2) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


@dataclass
class ProviderConfig:
    name: str
    model: str
    api_key_env: str | None = None
    base_url_env: str | None = None
    base_url_default: str | None = None

    @property
    def api_key(self) -> str | None:
        return os.getenv(self.api_key_env) if self.api_key_env else None

    @property
    def base_url(self) -> str | None:
        if not self.base_url_env:
            return self.base_url_default
        return os.getenv(self.base_url_env) or self.base_url_default

    @property
    def is_mock(self) -> bool:
        return self.name == "mock"

    @property
    def available(self) -> bool:
        if self.is_mock:
            return True
        if self.api_key_env and not self.api_key:
            return False
        return not (self.base_url_env and not _port_open(self.base_url or ""))

    def litellm_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {"model": self.model}
        if self.api_key:
            params["api_key"] = self.api_key
        if self.base_url:
            params["api_base"] = self.base_url
        return params


@dataclass
class Settings:
    root: Path
    raw: dict[str, Any]
    persona_path: Path

    @property
    def agent(self) -> dict[str, Any]:
        return self.raw.get("agent", {})

    @property
    def tools(self) -> dict[str, Any]:
        return self.raw.get("tools", {})

    @property
    def voice(self) -> dict[str, Any]:
        return self.raw.get("voice", {})

    @property
    def providers(self) -> dict[str, ProviderConfig]:
        result: dict[str, ProviderConfig] = {}
        for name, data in self.raw.get("models", {}).get("providers", {}).items():
            result[name] = ProviderConfig(name=name, **data)
        return result

    @property
    def aliases(self) -> dict[str, list[str]]:
        return self.raw.get("models", {}).get("aliases", {})

    @property
    def workspace(self) -> Path:
        value = self.tools.get("workspace", ".")
        path = Path(value).expanduser()
        return path if path.is_absolute() else (self.root / path).resolve()

    def persona(self) -> str:
        path = self.persona_path
        if not path.is_absolute():
            path = self.root / path
        return path.read_text(encoding="utf-8")

    def resolve_alias(self, alias: str | None = None) -> list[ProviderConfig]:
        """Devuelve los proveedores del alias en orden, descartando los no disponibles."""
        alias = alias or self.agent.get("alias", "fast")
        names = self.aliases.get(alias)
        if not names:
            raise ValueError(f"Alias de modelo desconocido: {alias}")

        providers = self.providers
        result = [providers[n] for n in names if n in providers and providers[n].available]
        real = [p for p in result if not p.is_mock]
        # El mock solo se usa cuando no hay ningún proveedor real disponible.
        return real if real else [p for p in result if p.is_mock]

    @classmethod
    def load(cls, path: str | Path = DEFAULT_CONFIG) -> Settings:
        load_dotenv()
        config_path = Path(path).expanduser()
        if not config_path.is_absolute():
            config_path = (Path.cwd() / config_path).resolve()
        if not config_path.exists():
            raise FileNotFoundError(f"No encontré la configuración: {config_path}")
        load_dotenv(config_path.parent.parent / ".env")
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        return cls(
            root=config_path.parent.parent,
            raw=raw,
            persona_path=Path(raw.get("persona", "config/persona.md")),
        )
