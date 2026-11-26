from pathlib import Path

import pytest

from murph.config import Settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def settings() -> Settings:
    raw = {
        "persona": "config/persona.md",
        "agent": {"alias": "fast", "max_iterations": 5},
        "models": {
            "aliases": {"fast": ["mock"]},
            "providers": {"mock": {"model": "mock/echo"}},
        },
        "tools": {
            "workspace": ".",
            "native": {"read_file": "auto", "write_file": "ask", "run_command": "ask"},
            "command_denylist": ["rm -rf"],
            "mcp_servers": [],
        },
    }
    return Settings(root=ROOT, raw=raw, persona_path=Path("config/persona.md"))
