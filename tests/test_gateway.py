"""Gateway: residency policy enforcement, routing, retries, circuit breaker, LLM integration (offline)."""

import hashlib
import json
import random
from pathlib import Path

import pytest
import yaml
from pydantic import BaseModel

from gateway_fakes import FakeProvider, load_policy, make_llm, transient
from horizon_rfp_agents.compliance.classification import DataClass
from horizon_rfp_agents.config import DEEPSEEK_FLASH, GEMINI_FLASH_LITE, SETTINGS
from horizon_rfp_agents.gateway.policy import (
    PolicyError,
    PolicyViolation,
    RoutingContext,
    resolve_context,
    set_tenant_resolver,
)
from horizon_rfp_agents.gateway.resilience import (
    CircuitBreaker,
    CircuitOpen,
    ProviderError,
    RetryPolicy,
    call_with_retry,
    is_transient,
)
from horizon_rfp_agents.llm import LLMError, _strip_to_json, schema_prompt

ROOT = Path(__file__).resolve().parents[1]
IN_REGION = {"HUMAIN_BASE_URL": "https://humain.example/v1", "CORE42_BASE_URL": "https://core42.example/v1"}


class Answer(BaseModel):
    answer: str


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ("HORIZON_RESIDENCY", "HORIZON_TENANT", "HORIZON_HOME_REGION", "LLM_GATEWAY_URL", "HORIZON_AUDIT_KEY"):
        monkeypatch.delenv(k, raising=False)
    set_tenant_resolver(None)
    yield
    set_tenant_resolver(None)


def ask(llm, user="Summarise the RFP.", **kw):
    return llm.structured(
        agent=kw.pop("agent", "research"),
        purpose=kw.pop("purpose", "test"),
        spec=kw.pop("spec", DEEPSEEK_FLASH),
        system="You are a consultant.",
        user=user,
        schema=Answer,
        **kw,
    )


# ------------------------------------------------------------------ policy file


def test_shipped_policy_is_valid_and_routes_every_role():
    p = load_policy()
    for name, res in p.residencies.items():
        for role in ("research", "strategy", "judge", "verifier", "fallback"):
            assert res.routes.get(role), (name, role)
    # no in-region endpoint may train on data; every GCC endpoint is in the GCC
    for eid in ("humain-gpt-oss", "core42-gpt-oss", "oci-abudhabi-gpt-oss", "falcon-arabic", "jais-arabic"):
        ep = p.endpoints[eid]
        assert ep.training_on_data == "false" and ep.region in ("SA", "AE")
    assert p.endpoints["falcon-arabic"].arabic


def test_policy_rejects_unknown_endpoint_in_routes():
    raw = yaml.safe_load((ROOT / "src/horizon_rfp_agents/gateway/policy.yaml").read_text())
    raw["residency"]["gcc"]["routes"]["research"].append("nope")
    from horizon_rfp_agents.gateway.policy import Policy

    with pytest.raises(PolicyError):
        Policy.from_dict(raw, {})


def test_litellm_example_config_defines_every_gateway_alias():
    cfg = yaml.safe_load((ROOT / "deploy/litellm/config.gcc.yaml").read_text())
    names = {m["model_name"] for m in cfg["model_list"]}
    for role in ("research", "strategy", "judge", "verifier", "fallback", "arabic"):
        assert f"horizon-{role}" in names


# ------------------------------------------------------------------ the rule (policy.check)


@pytest.mark.parametrize(
    "endpoint,cls,residency,home,allowed",
    [
        ("deepseek", DataClass.CONFIDENTIAL, "global", None, True),
        ("deepseek", DataClass.PERSONAL, "global", None, False),  # above clearance
        ("deepseek", DataClass.PUBLIC, "gcc", "SA", False),  # CN outside GCC, may train
        ("gemini", DataClass.INTERNAL, "gcc", "SA", False),
        ("humain-gpt-oss", DataClass.PERSONAL, "gcc", "SA", True),
        ("humain-gpt-oss", DataClass.PERSONAL, "gcc", "AE", False),  # Emirati personal data stays in AE
        ("core42-gpt-oss", DataClass.PERSONAL, "gcc", "AE", True),
        ("core42-gpt-oss", DataClass.CONFIDENTIAL, "gcc", "SA", True),  # non-personal may cross within GCC
        ("core42-gpt-oss", DataClass.CONFIDENTIAL, "gcc-sa", "SA", False),  # strict in-Kingdom profile
        ("humain-gpt-oss", DataClass.PERSONAL, "gcc", None, False),  # unknown home: fail closed
    ],
)
def test_policy_check_matrix(endpoint, cls, residency, home, allowed):
    p = load_policy(IN_REGION)
    reasons = p.check(p.endpoints[endpoint], cls, RoutingContext(residency, "t", home))
    assert (reasons == []) is allowed, reasons


def test_unknown_training_flag_is_enforced_as_may_train():
    p = load_policy({"LLM_GATEWAY_URL": "https://gw.example", "LLM_GATEWAY_REGION": "SA"})
    gw = p.endpoints["gateway"]
    assert gw.training_on_data == "unknown"
    assert any("training" in r for r in p.check(gw, DataClass.CONFIDENTIAL, RoutingContext("gcc", None, "SA")))


# ------------------------------------------------------------------ residency context


def test_tenant_resolution_precedence(monkeypatch):
    p = load_policy()
    monkeypatch.setenv("HORIZON_RESIDENCY", "global")
    assert resolve_context(p, "demo-ksa-grocer") == RoutingContext("gcc", "demo-ksa-grocer", "SA")
    set_tenant_resolver(lambda t: {"residency": "gcc-sa", "home_region": "sa"} if t == "acme" else None)
    assert resolve_context(p, "acme") == RoutingContext("gcc-sa", "acme", "SA")
    assert resolve_context(p, "acme", residency="global").residency == "global"  # explicit wins
    assert resolve_context(p, None).residency == "global"
    with pytest.raises(PolicyError):
        resolve_context(p, None, residency="mars")


# ------------------------------------------------------------------ LLM + router


def test_default_routing_keeps_cache_key_and_provider(tmp_path):
    llm, prov, sess = make_llm(tmp_path)
    assert ask(llm).answer == "ok"
    # the cache key is exactly the original derivation: hash(model, effort, system, messages, temperature)
    sys_full = "You are a consultant.\n\n" + schema_prompt(Answer)
    key_src = json.dumps(
        {
            "m": "deepseek-flash",
            "e": "high",
            "s": sys_full,
            "u": [{"role": "user", "content": "Summarise the RFP."}],
            "t": SETTINGS.temperature,
        },
        sort_keys=True,
    )
    key = hashlib.sha256(key_src.encode()).hexdigest()
    assert llm.cache.get(key) is not None
    assert prov.calls[0]["target"].endpoint == "deepseek" and prov.calls[0]["system"] == sys_full
    rec = llm.ledger.calls[0]
    assert (rec.provider, rec.region, rec.data_class, rec.role) == ("deepseek", "CN", "confidential", "research")
    # second call: cache hit, no provider call, audited as not sent
    ask(llm)
    assert len(prov.calls) == 1 and llm.ledger.calls[-1].cache_hit
    assert [c["decision"] for c in sess.calls] == ["sent", "cache_hit"]


def test_pii_is_redacted_before_sending_and_restored_after(tmp_path):
    def echo(target, system, messages):
        user = messages[0]["content"]
        assert "fatima@horizon.sa" not in user and "+966" not in user
        token = next(w for w in user.split() if w.startswith("[[EMAIL"))
        return json.dumps({"answer": f"reply to {token}"})

    llm, _prov, sess = make_llm(tmp_path, FakeProvider(echo))
    out = ask(llm, user="Draft a note to fatima@horizon.sa (+966 50 123 4567).")
    assert out.answer == "reply to fatima@horizon.sa"
    assert sess.calls[0]["redactions"] == {"EMAIL": 1, "PHONE": 1}
    assert sess.calls[0]["data_class"] == "confidential"  # pseudonymised payload, no residual PII
    # the cache never stores PII: it holds the redacted payload
    raw = llm.cache._conn().execute("SELECT response FROM calls").fetchone()[0]
    assert "fatima" not in raw and "[[EMAIL_1]]" in raw
    # and a replay of the same prompt restores it again
    llm2, prov2, _ = make_llm(tmp_path, mode="replay")
    assert (
        ask(llm2, user="Draft a note to fatima@horizon.sa (+966 50 123 4567).").answer == "reply to fatima@horizon.sa"
    )
    assert prov2.calls == []


def test_personal_data_without_redaction_is_refused_for_deepseek(tmp_path):
    llm, prov, sess = make_llm(tmp_path, redaction=False)
    with pytest.raises(PolicyViolation) as ei:
        ask(llm, user="Customer 1087654321 complained.")
    assert "personal" in str(ei.value) and prov.calls == []
    assert sess.calls[0]["decision"] == "refused"
    assert llm.ledger.calls[0].error == "policy_violation" and not llm.ledger.calls[0].ok


def test_explicit_personal_class_is_refused_globally(tmp_path):
    llm, prov, _ = make_llm(tmp_path)
    with pytest.raises(PolicyViolation):
        ask(llm, data_class="personal")
    assert prov.calls == []


def test_gcc_without_in_region_endpoints_refuses_everything(tmp_path):
    llm, prov, _sess = make_llm(tmp_path, residency="gcc")
    with pytest.raises(PolicyViolation) as ei:
        ask(llm, fallback=GEMINI_FLASH_LITE)
    assert "not configured" in str(ei.value) and prov.calls == []
    assert {d["decision"] for d in ei.value.decisions} == {"unavailable"}


def test_gcc_routes_to_in_region_gpt_oss_and_never_to_deepseek(tmp_path):
    llm, prov, _sess = make_llm(tmp_path, env=IN_REGION, residency="gcc", tenant="demo-ksa-grocer")
    assert llm.ctx == RoutingContext("gcc", "demo-ksa-grocer", "SA")
    ask(llm, fallback=GEMINI_FLASH_LITE)
    t = prov.calls[0]["target"]
    assert (t.endpoint, t.model, t.base_url) == ("humain-gpt-oss", "openai/gpt-oss-120b", "https://humain.example/v1")
    assert prov.calls[0]["meta"]["tenant"] == "demo-ksa-grocer"
    rec = llm.ledger.calls[0]
    assert rec.region == "SA" and rec.provider == "humain-gpt-oss"
    assert all(d["endpoint"] not in ("deepseek", "gemini") for d in rec.route_decisions)


def test_gcc_personal_data_follows_home_region(tmp_path):
    llm, prov, _ = make_llm(tmp_path, env=IN_REGION, residency="gcc", tenant="demo-uae-grocer")
    ask(llm, data_class="personal")
    assert prov.calls[0]["target"].endpoint == "core42-gpt-oss"  # HUMAIN (SA) refused for AE personal data
    refused = [d for d in llm.ledger.calls[0].route_decisions if d["decision"] == "refused"]
    assert refused[0]["endpoint"] == "humain-gpt-oss" and "personal data" in refused[0]["reasons"][0]


def test_gateway_alias_routing_and_undeclared_region_refusal(tmp_path):
    env = {**IN_REGION, "LLM_GATEWAY_URL": "https://gw.example/v1", "LLM_GATEWAY_TRAINING": "false"}
    # gateway region not declared -> GLOBAL -> refused under gcc, in-region endpoint used instead
    llm, prov, _ = make_llm(tmp_path, env=env, residency="gcc", tenant="demo-ksa-grocer")
    ask(llm)
    assert prov.calls[0]["target"].endpoint == "humain-gpt-oss"
    gw = llm.ledger.calls[0].route_decisions[0]
    assert gw["endpoint"] == "gateway" and gw["decision"] == "refused"
    # declared in-Kingdom gateway -> alias per role
    llm, prov, _ = make_llm(
        tmp_path / "b", env={**env, "LLM_GATEWAY_REGION": "SA"}, residency="gcc", tenant="demo-ksa-grocer"
    )
    ask(llm, agent="qa", spec=SETTINGS.profile.judge)
    t = prov.calls[0]["target"]
    assert (t.endpoint, t.model) == ("gateway", "horizon-judge") and t.base_url == "https://gw.example/v1"


def test_transient_failures_retry_then_fall_back(tmp_path):
    primary = FakeProvider(errors=[transient(), transient(), transient()])
    backup = FakeProvider('{"answer": "from fallback"}')
    llm, _, sess = make_llm(tmp_path, providers={"deepseek": primary, "gemini": backup, "openai_compat": backup})
    out = ask(llm, fallback=GEMINI_FLASH_LITE)
    assert out.answer == "from fallback"
    assert len(primary.calls) == 3 and len(backup.calls) == 1
    assert [c["decision"] for c in sess.calls] == ["failed", "sent"]
    assert len(sess.calls[0]["retries"]) == 2 and sess.calls[1]["fallback"] is True
    assert llm.ledger.calls[-1].fallback_used


def test_non_transient_error_is_not_retried(tmp_path):
    bad = FakeProvider(errors=[ProviderError("401 invalid key", status=401)])
    llm, _, _ = make_llm(tmp_path, providers={"deepseek": bad, "gemini": bad, "openai_compat": bad})
    with pytest.raises(LLMError):
        ask(llm)
    assert len(bad.calls) == 1


def test_repair_loop_still_works(tmp_path):
    replies = iter(["not json", '{"answer": "fixed"}'])
    llm, prov, _sess = make_llm(tmp_path, FakeProvider(lambda *_: next(replies)))
    assert ask(llm).answer == "fixed"
    assert llm.ledger.calls[0].repairs == 1 and len(prov.calls) == 2


def test_open_circuit_skips_endpoint_without_calling_it(tmp_path):
    primary = FakeProvider(errors=[transient()] * 3)
    backup = FakeProvider()
    llm, _, _ = make_llm(tmp_path, providers={"deepseek": primary, "gemini": backup, "openai_compat": backup})
    ask(llm, user="one", fallback=GEMINI_FLASH_LITE)  # 3 transient failures -> breaker opens
    assert llm.router.breakers.get("deepseek").state == "open"
    ask(llm, user="two", fallback=GEMINI_FLASH_LITE)
    assert len(primary.calls) == 3  # second call never reached the open endpoint
    assert len(backup.calls) == 2


# ------------------------------------------------------------------ resilience primitives


def test_full_jitter_backoff_bounds():
    p = RetryPolicy(max_attempts=5, base_s=1.0, cap_s=8.0)
    rng = random.Random(7)
    for attempt in range(6):
        for _ in range(50):
            assert 0 <= p.delay(attempt, rng) <= min(8.0, 2**attempt)
    assert p.delay(0, rng, retry_after=5) >= 5  # provider's Retry-After is honoured (capped)


def test_breaker_state_machine():
    now = [0.0]
    b = CircuitBreaker("x", failure_threshold=2, cooldown_s=10, clock=lambda: now[0])
    b.record_failure()
    assert b.allow()
    b.record_failure()
    assert b.state == "open" and not b.allow()
    now[0] = 10.5
    assert b.allow() and b.state == "half_open"
    assert not b.allow()  # one trial at a time
    b.record_failure()
    assert b.state == "open"
    now[0] = 21
    assert b.allow()
    b.record_success()
    assert b.state == "closed" and b.allow()


def test_call_with_retry_raises_circuit_open_and_classifies_errors():
    b = CircuitBreaker("y", failure_threshold=1, cooldown_s=60)
    with pytest.raises(ProviderError):
        call_with_retry(lambda: (_ for _ in ()).throw(transient()), RetryPolicy(1), b, sleep=lambda _d: None)
    with pytest.raises(CircuitOpen):
        call_with_retry(lambda: "never", RetryPolicy(1), b, sleep=lambda _d: None)
    assert is_transient(TimeoutError("timed out")) and not is_transient(ValueError("bad schema"))
    assert is_transient(ProviderError("x", status=429)) and not is_transient(ProviderError("x", status=400))


def test_strip_to_json_unchanged():
    assert _strip_to_json('```json\n{"a": 1}\n```') == '{"a": 1}'
