"""Registro de herramientas nativas y conexión a servidores MCP."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from murph.agent.permissions import ApprovalRequest, Approver, Policy, Risk

if TYPE_CHECKING:
    from murph.config import Settings

Handler = Callable[[dict[str, Any]], Awaitable[str]]
MAX_OUTPUT = 12000


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Handler

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_schema,
            },
        }


class ToolRegistry:
    def __init__(self, settings: Settings, policy: Policy) -> None:
        self.settings = settings
        self.workspace = settings.workspace
        self.policy = policy
        self._tools: dict[str, Tool] = {}
        self._stack: AsyncExitStack | None = None
        self.warnings: list[str] = []
        self._register_native()

    # ---- registro -------------------------------------------------------
    def _register_native(self) -> None:
        self._tools["list_directory"] = Tool(
            name="list_directory",
            description="Lista archivos y carpetas de un directorio del workspace.",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Ruta relativa"}},
                "required": [],
            },
            handler=self._list_directory,
        )
        self._tools["read_file"] = Tool(
            name="read_file",
            description="Lee un archivo de texto del workspace.",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
            handler=self._read_file,
        )
        self._tools["write_file"] = Tool(
            name="write_file",
            description="Escribe o sobrescribe un archivo de texto en el workspace.",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
            handler=self._write_file,
        )
        self._tools["run_command"] = Tool(
            name="run_command",
            description="Ejecuta un comando de shell en el workspace y devuelve su salida.",
            input_schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "timeout": {"type": "integer", "description": "Segundos (máx 120)"},
                },
                "required": ["command"],
            },
            handler=self._run_command,
        )

    async def setup(self) -> None:
        """Conecta los servidores MCP configurados. Un fallo no impide arrancar."""
        servers = [s for s in self.settings.tools.get("mcp_servers", []) if s.get("enabled")]
        if not servers:
            return
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError:
            self.warnings.append("Falta el paquete mcp; se omiten servidores MCP.")
            return

        self._stack = AsyncExitStack()
        await self._stack.__aenter__()
        for server in servers:
            name = server.get("name", "mcp")
            try:
                params = StdioServerParameters(
                    command=server["command"],
                    args=server.get("args", []),
                    env=dict(os.environ),
                    cwd=str(self.workspace),
                )
                read, write = await self._stack.enter_async_context(stdio_client(params))
                session = await self._stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                result = await session.list_tools()
                for tool in result.tools:
                    tool_name = f"{name}__{tool.name}"
                    schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None)
                    self._tools[tool_name] = Tool(
                        name=tool_name,
                        description=f"[{name}] {tool.description or tool.name}",
                        input_schema=schema or {"type": "object", "properties": {}},
                        handler=self._make_mcp_handler(session, tool.name),
                    )
            except Exception as exc:
                self.warnings.append(f"MCP '{name}' no disponible: {type(exc).__name__}: {exc}")

    @staticmethod
    def _make_mcp_handler(session: Any, original_name: str) -> Handler:
        async def handler(arguments: dict[str, Any]) -> str:
            result = await session.call_tool(original_name, arguments)
            parts = []
            for content in result.content or []:
                text = getattr(content, "text", None)
                if text is None and isinstance(content, dict):
                    text = content.get("text")
                if text:
                    parts.append(str(text))
            output = "\n".join(parts) or "(sin salida)"
            if getattr(result, "isError", False):
                return f"ERROR: {output}"
            return output[:MAX_OUTPUT]

        return handler

    async def close(self) -> None:
        if self._stack is not None:
            await self._stack.__aexit__(None, None, None)
            self._stack = None

    # ---- consulta -------------------------------------------------------
    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def names(self) -> list[str]:
        return sorted(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self._tools.values()]

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        approver: Approver | None = None,
    ) -> str:
        tool = self._tools.get(name)
        if tool is None:
            return f"ERROR: herramienta desconocida '{name}'. Disponibles: {', '.join(self.names())}"

        risk = self.policy.validate(name, arguments)
        if risk is Risk.ASK:
            request = ApprovalRequest(
                tool=name,
                arguments=arguments,
                risk=risk,
                reason=self._reason(name, arguments),
            )
            if approver is None:
                return "ERROR: esta herramienta requiere aprobación y no hay interfaz de aprobación."
            if not await approver(request):
                return "El usuario rechazó la acción."

        try:
            return (await tool.handler(arguments))[:MAX_OUTPUT]
        except Exception as exc:
            return f"ERROR al ejecutar {name}: {type(exc).__name__}: {exc}"

    @staticmethod
    def _reason(name: str, arguments: dict[str, Any]) -> str:
        if name == "run_command":
            return f"Ejecutar en la terminal: {arguments.get('command', '')}"
        if name == "write_file":
            return f"Escribir archivo: {arguments.get('path', '')}"
        return f"Usar {name}"

    # ---- herramientas nativas -------------------------------------------
    def _safe_path(self, value: str) -> Path:
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = self.workspace / path
        path = path.resolve()
        if not path.is_relative_to(self.workspace):
            raise PermissionError(f"Fuera del workspace: {value}")
        return path

    async def _list_directory(self, args: dict[str, Any]) -> str:
        path = self._safe_path(str(args.get("path", ".")))
        if not path.exists():
            return f"No existe: {path}"
        if not path.is_dir():
            return f"No es directorio: {path}"
        lines = []
        for entry in sorted(path.iterdir(), key=lambda p: p.name):
            prefix = "/" if entry.is_dir() else " "
            lines.append(f"{prefix} {entry.name}")
        return f"{path}\n" + "\n".join(lines[:500])

    async def _read_file(self, args: dict[str, Any]) -> str:
        path = self._safe_path(str(args.get("path", "")))
        if not path.is_file():
            return f"No existe el archivo: {path}"
        return path.read_text(encoding="utf-8", errors="replace")

    async def _write_file(self, args: dict[str, Any]) -> str:
        path = self._safe_path(str(args.get("path", "")))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(args.get("content", "")), encoding="utf-8")
        return f"Escrito: {path}"

    async def _run_command(self, args: dict[str, Any]) -> str:
        command = str(args.get("command", ""))
        if not command:
            return "ERROR: comando vacío"
        timeout = min(int(args.get("timeout", 60)), 120)
        process = await asyncio.create_subprocess_shell(
            command,
            cwd=str(self.workspace),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
        except TimeoutError:
            process.kill()
            await process.wait()
            return f"ERROR: comando excedió {timeout}s y fue terminado"
        output = stdout.decode("utf-8", "replace")
        if stderr:
            output += "\n[stderr]\n" + stderr.decode("utf-8", "replace")
        return output + f"\n[exit {process.returncode}]"
