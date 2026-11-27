from app.config import get_settings


def test_default_models_match_claude_md(monkeypatch):
    for var in ("AGENT_MODEL", "EXTRACTION_MODEL", "SIM_MODEL", "JUDGE_MODEL"):
        monkeypatch.delenv(var, raising=False)
    s = get_settings()
    assert s.agent_model == "claude-sonnet-5-5"
    assert s.extraction_model == "claude-opus-5-5"
    assert s.sim_model == "claude-haiku-5-5"
    assert s.judge_model == "claude-haiku-5-5"


def test_models_are_env_overridable(monkeypatch):
    monkeypatch.setenv("AGENT_MODEL", "claude-haiku-5-5")
    assert get_settings().agent_model == "claude-haiku-5-5"
