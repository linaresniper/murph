from murph.agent.loop import Agent
from murph.agent.permissions import ApprovalRequest, Policy
from murph.agent.tools import ToolRegistry
from murph.brain.router import LLMResponse, MockProvider, ModelRouter


def build_agent(settings, responses):
    mock = MockProvider(responses)
    router = ModelRouter(settings, mock=mock)
    tools = ToolRegistry(settings, Policy(settings))
    return Agent(settings, router, tools), mock


async def test_bucle_usa_herramienta_y_devuelve_respuesta(settings):
    responses = [
        LLMResponse(
            content="",
            tool_calls=[
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "read_file",
                        "arguments": '{"path": "config/persona.md"}',
                    },
                }
            ],
        ),
        LLMResponse(content="Ya leí la personalidad.", model="mock/echo"),
    ]
    agent, _mock = build_agent(settings, responses)
    events = []
    approvals = []

    async def approver(request: ApprovalRequest) -> bool:
        approvals.append(request)
        return True

    result = await agent.chat("lee la personalidad", approver=approver, on_event=lambda e: events.append(e))

    assert result == "Ya leí la personalidad."
    assert [e.kind for e in events].count("tool_start") == 1
    assert [e.kind for e in events].count("tool_result") == 1
    assert approvals == []
    assert "Murph" in agent.messages[3]["content"]


async def test_streaming_entrega_deltas(settings):
    agent, _ = build_agent(settings, [])
    deltas: list[str] = []

    result = await agent.chat("hola", on_delta=deltas.append)

    assert "[mock] Te escuché: hola" in result
    assert "".join(deltas) == result


async def test_escritura_requiere_aprobacion_y_puede_rechazarse(settings):
    responses = [
        LLMResponse(
            content="",
            tool_calls=[
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "write_file",
                        "arguments": '{"path": "prueba.txt", "content": "hola"}',
                    },
                }
            ],
        ),
        LLMResponse(content="No escribí nada.", model="mock/echo"),
    ]
    agent, _ = build_agent(settings, responses)
    approvals = []

    async def approver(request: ApprovalRequest) -> bool:
        approvals.append(request)
        return False

    await agent.chat("escribe algo", approver=approver)

    assert len(approvals) == 1
    assert approvals[0].tool == "write_file"
    assert "rechazó" in agent.messages[-2]["content"]
