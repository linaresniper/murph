"""Integración real: LiteLLM Router -> endpoint OpenAI-compatible -> herramienta."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from murph.agent.loop import Agent
from murph.agent.permissions import Policy
from murph.agent.tools import ToolRegistry
from murph.brain.router import ModelRouter
from murph.config import Settings

ROOT = Path(__file__).resolve().parents[1]


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        self.server.calls.append(body)

        if len(self.server.calls) == 1:
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_local",
                        "type": "function",
                        "function": {
                            "name": "read_file",
                            "arguments": json.dumps({"path": "config/persona.md"}),
                        },
                    }
                ],
            }
        else:
            message = {"role": "assistant", "content": "Listo, leí la personalidad."}

        payload = {
            "id": "chat_local",
            "object": "chat.completion",
            "created": 0,
            "model": "murph-test",
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        }
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args: object) -> None:
        pass


@pytest.fixture
def fake_llm():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.calls = []
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


async def test_litellm_router_con_herramienta(fake_llm, monkeypatch):
    port = fake_llm.server_address[1]
    monkeypatch.setenv("MURPH_TEST_KEY", "dummy")
    raw = {
        "persona": "config/persona.md",
        "agent": {"alias": "fast", "max_iterations": 5, "timeout_seconds": 10},
        "models": {
            "aliases": {"fast": ["localtest"]},
            "providers": {
                "localtest": {
                    "model": "openai/murph-test",
                    "api_key_env": "MURPH_TEST_KEY",
                    "base_url_default": f"http://127.0.0.1:{port}",
                }
            },
        },
        "tools": {
            "workspace": ".",
            "native": {"read_file": "auto"},
            "mcp_servers": [],
        },
    }
    settings = Settings(root=ROOT, raw=raw, persona_path=Path("config/persona.md"))
    tools = ToolRegistry(settings, Policy(settings))
    agent = Agent(settings, ModelRouter(settings), tools)

    result = await agent.chat("lee algo")

    assert result == "Listo, leí la personalidad."
    assert len(fake_llm.calls) == 2
    assert fake_llm.calls[0]["tools"], "el modelo debe recibir los schemas de herramientas"
    assert fake_llm.calls[1]["messages"][-1]["role"] == "tool"
    assert "Murph" in fake_llm.calls[1]["messages"][-1]["content"]
