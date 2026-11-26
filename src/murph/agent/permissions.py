"""Niveles de riesgo y política de aprobación para herramientas."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from murph.config import Settings


class Risk(str, Enum):
    AUTO = "auto"
    ASK = "ask"
    DENY = "deny"


@dataclass
class ApprovalRequest:
    tool: str
    arguments: dict[str, Any]
    risk: Risk
    reason: str


Approver = Callable[[ApprovalRequest], Awaitable[bool]]


class Policy:
    def __init__(self, settings: Settings) -> None:
        self.native: dict[str, str] = settings.tools.get("native", {})
        self.denylist: list[str] = settings.tools.get("command_denylist", [])
        self.mcp: dict[str, str] = {
            server["name"]: server.get("permission", "ask")
            for server in settings.tools.get("mcp_servers", [])
        }
        self.mcp_auto: dict[str, set[str]] = {
            server["name"]: set(server.get("auto_tools", []))
            for server in settings.tools.get("mcp_servers", [])
        }

    def risk_for(self, tool_name: str, arguments: dict[str, Any]) -> Risk:
        if tool_name == "run_command":
            command = str(arguments.get("command", ""))
            if any(fragment in command for fragment in self.denylist):
                return Risk.DENY

        if "__" in tool_name:
            server, original = tool_name.split("__", 1)
            if original in self.mcp_auto.get(server, set()):
                return Risk.AUTO
            return Risk(self.mcp.get(server, "ask"))

        return Risk(self.native.get(tool_name, "ask"))

    def validate(self, tool_name: str, arguments: dict[str, Any]) -> Risk:
        risk = self.risk_for(tool_name, arguments)
        if risk is Risk.DENY:
            raise PermissionError(f"Herramienta prohibida por la política: {tool_name}")
        return risk
