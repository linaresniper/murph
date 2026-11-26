"""Router multi-proveedor y degradación elegante a un modelo mock local."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from murph.config import Settings


class RouterError(RuntimeError):
    pass


# Proveedores OpenAI-compatible: streaming nativo, sin el overhead de LiteLLM.
DIRECT_ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1",
    "groq_fast": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}


def _calls_from_slots(slots: dict[int, dict[str, str]]) -> list[dict[str, Any]]:
    """Convierte los fragmentos acumulados de tool_calls en llamadas normalizadas."""
    result: list[dict[str, Any]] = []
    for index in sorted(slots):
        slot = slots[index]
        if not slot["name"]:
            continue
        result.append(
            {
                "id": slot["id"] or f"call_{index}",
                "type": "function",
                "function": {"name": slot["name"], "arguments": slot["arguments"] or "{}"},
            }
        )
    return result


@dataclass
class LLMResponse:
    content: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    model: str = "unknown"


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump()
    result: dict[str, Any] = {}
    for key in ("id", "name", "arguments", "function", "type"):
        if hasattr(value, key):
            result[key] = getattr(value, key)
    return result


def normalize_tool_calls(raw: Any) -> list[dict[str, Any]]:
    """Convierte tool_calls de LiteLLM/OpenAI al diccionario que reenviamos al modelo."""
    if not raw:
        return []
    normalized: list[dict[str, Any]] = []
    for item in raw:
        call = _as_dict(item)
        function = _as_dict(call.get("function") or {})
        name = function.get("name") or call.get("name")
        if not name:
            continue
        arguments = function.get("arguments", call.get("arguments", {}))
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments) if arguments.strip() else {}
            except json.JSONDecodeError:
                arguments = {}
        if not isinstance(arguments, dict):
            arguments = {}
        normalized.append(
            {
                "id": call.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(arguments, ensure_ascii=False),
                },
            }
        )
    return normalized


class MockProvider:
    """Proveedor de desarrollo: responde sin red ni credenciales."""

    def __init__(self, responses: list[LLMResponse] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: list[dict[str, Any]] = []

    def complete(self, messages: list[dict[str, Any]]) -> LLMResponse:
        self.calls.append({"messages": list(messages)})
        if self.responses:
            return self.responses.pop(0)
        last = next(
            (m["content"] for m in reversed(messages) if m.get("role") == "user"),
            "",
        )
        return LLMResponse(
            content=f"[mock] Te escuché: {last[:300]}\n\n"
            "Estoy en modo demo: agrega una API key gratis a .env o instala Ollama "
            "para que responda un modelo de verdad.",
            model="mock/echo",
        )


class ModelRouter:
    """Selecciona proveedores por alias y prueba fallbacks en orden."""

    def __init__(self, settings: Settings, mock: MockProvider | None = None) -> None:
        self.settings = settings
        self.mock = mock or MockProvider()
        self._litellm_router: Any | None = None
        self.last_model = "mock/echo"
        self._using_mock = False

    def _build_router(self) -> Any:
        try:
            from litellm import Router
        except ImportError as exc:  # pragma: no cover - dependencia obligatoria
            raise RouterError("Falta litellm. Ejecuta: uv sync") from exc

        model_list = []
        for provider in self.settings.providers.values():
            if provider.is_mock or not provider.available:
                continue
            model_list.append(
                {"model_name": provider.name, "litellm_params": provider.litellm_params()}
            )
        if not model_list:
            raise RouterError("No hay proveedores disponibles. Revisa .env u Ollama.")
        return Router(model_list=model_list)

    @property
    def using_mock(self) -> bool:
        return self._using_mock

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        alias: str | None = None,
    ) -> LLMResponse:
        providers = self.settings.resolve_alias(alias)
        errors: list[str] = []

        for provider in providers:
            try:
                if provider.is_mock:
                    self._using_mock = True
                    self.last_model = provider.model
                    return self.mock.complete(messages)

                if self._litellm_router is None:
                    self._litellm_router = self._build_router()

                self._using_mock = False
                response = await self._litellm_router.acompletion(
                    model=provider.name,
                    messages=messages,
                    tools=tools or None,
                    timeout=self.settings.agent.get("timeout_seconds", 120),
                )
                choice = response.choices[0]
                message = choice.message
                self.last_model = provider.name
                return LLMResponse(
                    content=getattr(message, "content", None) or "",
                    tool_calls=normalize_tool_calls(getattr(message, "tool_calls", None)),
                    model=provider.name,
                )
            except Exception as exc:  # un proveedor caído no debe matar el turno
                errors.append(f"{provider.name}: {type(exc).__name__}: {exc}")

        raise RouterError(
            "Ningún proveedor respondió.\n  - " + "\n  - ".join(errors or ["sin proveedores"])
        )

    async def astream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        alias: str | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> LLMResponse:
        """Igual que complete(), pero emite el texto a medida que llega.

        Los tool_calls.fragmentados se acumulan por índice antes de normalizarlos.
        """
        providers = self.settings.resolve_alias(alias)
        errors: list[str] = []

        for provider in providers:
            try:
                if provider.is_mock:
                    self._using_mock = True
                    self.last_model = provider.model
                    response = self.mock.complete(messages)
                    if on_delta and response.content:
                        on_delta(response.content)
                    return response

                timeout = self.settings.agent.get("timeout_seconds", 120)
                endpoint = DIRECT_ENDPOINTS.get(provider.name)
                if provider.name == "ollama" and provider.base_url:
                    endpoint = provider.base_url.rstrip("/") + "/v1"
                parts: list[str] = []

                if endpoint:
                    from openai import AsyncOpenAI

                    client = AsyncOpenAI(api_key=provider.api_key or "local", base_url=endpoint)
                    model = provider.model.split("/", 1)[-1]
                    stream = await client.chat.completions.create(
                        model=model,
                        messages=messages,
                        tools=tools or None,
                        stream=True,
                        timeout=timeout,
                    )
                    calls: dict[int, dict[str, str]] = {}
                    async for chunk in stream:
                        if not chunk.choices:
                            continue
                        delta = chunk.choices[0].delta
                        text = getattr(delta, "content", None) or ""
                        if text:
                            parts.append(text)
                            if on_delta:
                                on_delta(text)
                        for call in getattr(delta, "tool_calls", None) or []:
                            index = int(getattr(call, "index", 0) or 0)
                            slot = calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                            slot["id"] = getattr(call, "id", None) or slot["id"]
                            function = getattr(call, "function", None)
                            if function is not None:
                                slot["name"] += getattr(function, "name", None) or ""
                                slot["arguments"] += getattr(function, "arguments", None) or ""
                    tool_calls = _calls_from_slots(calls)
                else:
                    # Gemini y otros: sin streaming real, se imprime por palabras.
                    import litellm

                    response = await litellm.acompletion(
                        model=provider.model,
                        api_key=provider.api_key,
                        messages=messages,
                        tools=tools or None,
                        timeout=timeout,
                    )
                    message = response.choices[0].message
                    content = getattr(message, "content", None) or ""
                    parts.append(content)
                    if on_delta and content:
                        for word in content.split(" "):
                            on_delta(word + " ")
                    tool_calls = normalize_tool_calls(getattr(message, "tool_calls", None))

                self._using_mock = False
                self.last_model = provider.name
                return LLMResponse(
                    content="".join(parts),
                    tool_calls=tool_calls,
                    model=provider.name,
                )
            except Exception as exc:  # un proveedor caído no debe matar el turno
                errors.append(f"{provider.name}: {type(exc).__name__}: {exc}")

        raise RouterError(
            "Ningún proveedor respondió.\n  - " + "\n  - ".join(errors or ["sin proveedores"])
        )
