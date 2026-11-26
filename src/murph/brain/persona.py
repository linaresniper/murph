"""System prompt: personalidad + descripción de herramientas."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from murph.agent.tools import ToolRegistry


def build_system_prompt(persona: str, tools: ToolRegistry) -> str:
    tool_lines = []
    for tool in tools.all():
        tool_lines.append(f"- `{tool.name}`: {tool.description}")
    tools_block = "\n".join(tool_lines) if tool_lines else "(sin herramientas disponibles)"

    return (
        f"{persona.strip()}\n\n"
        "## Formato de herramientas\n"
        "Cuando necesites usar una herramienta, llámala con el mecanismo de tool calling "
        "del modelo. No escribas código ficticio simulando una herramienta. "
        "Si una herramienta devuelve un error, léelo y reacciona en consecuencia.\n\n"
        "## Herramientas disponibles\n"
        f"{tools_block}\n\n"
        "## Contexto\n"
        "Trabajas en el directorio indicado por las herramientas de archivos. "
        "Tu interlocutor es Rodri. Responde en español."
    )
