"""Bucle agente: razonar -> usar herramientas -> responder."""

from __future__ import annotations

import inspect
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from murph.agent.permissions import Approver
from murph.agent.tools import ToolRegistry
from murph.brain.persona import build_system_prompt
from murph.brain.router import ModelRouter

if TYPE_CHECKING:
    from murph.config import Settings

EventHandler = Callable[["Event"], Awaitable[None]] | None
DeltaHandler = Callable[[str], None] | None


@dataclass
class Event:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)


class Agent:
    def __init__(self, settings: Settings, router: ModelRouter, tools: ToolRegistry) -> None:
        self.settings = settings
        self.router = router
        self.tools = tools
        self.max_iterations = int(settings.agent.get("max_iterations", 12))
        self.messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": build_system_prompt(settings.persona(), tools),
            }
        ]

    def clear(self) -> None:
        self.messages = [self.messages[0]]

    def replace_history(self, messages: list[dict[str, Any]]) -> None:
        """Restaura una charla guardada, conservando el system prompt actual."""
        self.messages = [self.messages[0]] + [
            dict(message) for message in messages if message.get("role") != "system"
        ]

    async def _emit(self, handler: EventHandler, kind: str, **data: Any) -> None:
        if handler is None:
            return
        result = handler(Event(kind=kind, data=data))
        if inspect.isawaitable(result):
            await result

    def _trim(self) -> None:
        """Evita que el historial crezca sin límite en sesiones largas."""
        if len(self.messages) <= 60:
            return
        system, *rest = self.messages
        self.messages = [system, *rest[-40:]]

    async def chat(
        self,
        user_text: str,
        approver: Approver | None = None,
        on_event: EventHandler = None,
        alias: str | None = None,
        on_delta: DeltaHandler = None,
    ) -> str:
        self.messages.append({"role": "user", "content": user_text})

        try:
            expected = self.settings.resolve_alias(alias)[0].model
        except (IndexError, ValueError):
            expected = self.router.last_model

        for step in range(1, self.max_iterations + 1):
            await self._emit(on_event, "thinking", step=step, model=expected)
            common = {
                "messages": self.messages,
                "tools": self.tools.schemas(),
                "alias": alias,
            }
            if on_delta is not None:
                response = await self.router.astream(**common, on_delta=on_delta)
            else:
                response = await self.router.complete(**common)

            if not response.tool_calls:
                self.messages.append({"role": "assistant", "content": response.content})
                await self._emit(on_event, "final", text=response.content, model=response.model)
                self._trim()
                return response.content

            self.messages.append(
                {
                    "role": "assistant",
                    "content": response.content or None,
                    "tool_calls": response.tool_calls,
                }
            )

            for call in response.tool_calls:
                name = call["function"]["name"]
                try:
                    arguments = json.loads(call["function"]["arguments"] or "{}")
                except json.JSONDecodeError:
                    arguments = {}
                if not isinstance(arguments, dict):
                    arguments = {}

                await self._emit(on_event, "tool_start", name=name, arguments=arguments)
                result = await self.tools.execute(name, arguments, approver)
                await self._emit(on_event, "tool_result", name=name, result=result)
                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": result,
                    }
                )

        message = f"Alcancé el límite de {self.max_iterations} pasos sin una respuesta final."
        self.messages.append({"role": "assistant", "content": message})
        await self._emit(on_event, "error", text=message)
        self._trim()
        return message
