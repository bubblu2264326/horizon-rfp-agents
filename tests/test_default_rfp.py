"""The default brief is the GCC one (the assessor targets the GCC); HORIZON_RFP selects another."""

from horizon_rfp_agents.rfp import load_rfp


def test_default_brief_is_gcc(monkeypatch):
    monkeypatch.delenv("HORIZON_RFP", raising=False)
    assert load_rfp().region == "GCC"


def test_env_selects_the_original_brief(monkeypatch):
    monkeypatch.setenv("HORIZON_RFP", "horizon")
    assert load_rfp().region != "GCC"


def test_env_accepts_a_path(monkeypatch, tmp_path):
    from horizon_rfp_agents.config import DATA

    monkeypatch.setenv("HORIZON_RFP", str(DATA / "rfp" / "horizon_gcc.yaml"))
    assert load_rfp().region == "GCC"
