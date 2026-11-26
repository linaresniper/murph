from murph.agent.permissions import Policy, Risk


def test_riesgos_nativos(settings):
    policy = Policy(settings)
    assert policy.risk_for("read_file", {"path": "a"}) is Risk.AUTO
    assert policy.risk_for("write_file", {"path": "a"}) is Risk.ASK
    assert policy.risk_for("run_command", {"command": "ls"}) is Risk.ASK


def test_comando_denegado(settings):
    policy = Policy(settings)
    assert policy.risk_for("run_command", {"command": "rm -rf /"}) is Risk.DENY


def test_permiso_de_servidor_mcp(settings):
    settings.raw["tools"]["mcp_servers"] = [{"name": "git", "permission": "auto"}]
    policy = Policy(settings)
    assert policy.risk_for("git__status", {}) is Risk.AUTO
    assert policy.risk_for("otro__tool", {}) is Risk.ASK
