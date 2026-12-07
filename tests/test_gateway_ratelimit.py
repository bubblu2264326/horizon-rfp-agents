"""Rate limits are back-pressure: waited out, never trip the breaker; daily caps skip the model so fallback runs."""

from __future__ import annotations

import pytest

from horizon_rfp_agents.gateway.resilience import (
    CircuitBreaker,
    ProviderError,
    QuotaExhausted,
    RetryPolicy,
    call_with_retry,
)


def _flaky(errors):
    seq = list(errors)

    def fn():
        if seq:
            raise seq.pop(0)
        return "ok"

    return fn


def test_rate_limits_are_waited_out_and_do_not_open_the_breaker():
    br = CircuitBreaker("gemini", failure_threshold=3)
    waits: list[float] = []
    errs = [ProviderError("gemini 429: RESOURCE_EXHAUSTED", status=429, retry_after=5.0) for _ in range(5)]
    out = call_with_retry(_flaky(errs), RetryPolicy(), br, sleep=waits.append)
    assert out == "ok"
    assert br.state == "closed"
    assert len(waits) == 5 and all(w >= 5.0 for w in waits)


def test_rate_limit_budget_is_separate_and_bounded():
    errs = [ProviderError("gemini 429", status=429) for _ in range(10)]
    with pytest.raises(ProviderError):
        call_with_retry(_flaky(errs), RetryPolicy(rate_limit_attempts=3), None, sleep=lambda _d: None)


def test_daily_quota_raises_at_once_without_waiting():
    waits: list[float] = []
    errs = [ProviderError("gemini 429: Quota exceeded for GenerateRequestsPerDay", status=429)]
    with pytest.raises(QuotaExhausted):
        call_with_retry(_flaky(errs), RetryPolicy(), CircuitBreaker("gemini"), sleep=waits.append)
    assert waits == []


def test_long_retry_after_counts_as_exhausted():
    errs = [ProviderError("gemini 429", status=429, retry_after=900.0)]
    with pytest.raises(QuotaExhausted):
        call_with_retry(_flaky(errs), RetryPolicy(rate_limit_cap_s=60), None, sleep=lambda _d: None)


def test_outages_still_open_the_breaker():
    br = CircuitBreaker("gemini", failure_threshold=3)
    errs = [ProviderError("gemini 503", status=503) for _ in range(3)]
    with pytest.raises(ProviderError):
        call_with_retry(_flaky(errs), RetryPolicy(max_attempts=3), br, sleep=lambda _d: None)
    assert br.state == "open"


def test_budget_judges_fall_back_across_providers():
    from horizon_rfp_agents.config import PROFILES

    p = PROFILES["budget"]
    assert p.judge_fallback is not None
    assert all(j.provider != p.judge_fallback.provider for j in p.panel)


def test_gemini_daily_quota_is_recognised_from_the_error_body():
    import json

    from horizon_rfp_agents.gateway.providers import _gemini_quota_info
    from horizon_rfp_agents.gateway.resilience import is_daily_quota

    body = json.dumps(
        {
            "error": {
                "code": 429,
                "message": "You exceeded your current quota, please check your plan and billing details.",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                        "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}],
                    },
                    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "41s"},
                ],
            }
        }
    )
    quota, delay = _gemini_quota_info(body)
    assert "PerDay" in quota and delay == 41.0
    err = ProviderError(f"gemini 429 [{quota}]: {body[:300]}", status=429, retry_after=delay)
    assert is_daily_quota(err, 60.0)


def test_gemini_per_minute_quota_is_waited_out():
    import json

    from horizon_rfp_agents.gateway.providers import _gemini_quota_info
    from horizon_rfp_agents.gateway.resilience import is_daily_quota

    body = json.dumps(
        {
            "error": {
                "code": 429,
                "details": [
                    {"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
                    {"retryDelay": "12s"},
                ],
            }
        }
    )
    quota, delay = _gemini_quota_info(body)
    err = ProviderError(f"gemini 429 [{quota}]", status=429, retry_after=delay)
    assert not is_daily_quota(err, 60.0) and delay == 12.0


def test_a_run_waits_out_a_brief_outage_of_every_provider(tmp_path, monkeypatch):
    """Both providers down at once (seen live: Gemini 503 + DeepSeek connection errors): wait a cooldown and
    try the chain again instead of failing a run that is minutes in."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from pydantic import BaseModel

    from gateway_fakes import FakeProvider, make_llm, transient
    from horizon_rfp_agents import llm as llm_mod
    from horizon_rfp_agents.config import DEEPSEEK_FLASH, GEMINI_FLASH_LITE

    class Answer(BaseModel):
        answer: str

    waits: list[float] = []
    monkeypatch.setattr(llm_mod.time, "sleep", waits.append)
    # first wave: primary and fallback fail 3x each (breaker opens); second wave: answers
    prov = FakeProvider(errors=[transient() for _ in range(6)])
    llm, _, _ = make_llm(tmp_path, prov)
    breakers = llm.router.breakers
    monkeypatch.setattr(breakers, "cooldown_s", 0.0)
    for b in list(breakers._b.values()):
        b.cooldown_s = 0.0
    out = llm.structured(
        agent="research",
        purpose="t",
        spec=DEEPSEEK_FLASH,
        system="s",
        user="u",
        schema=Answer,
        fallback=GEMINI_FLASH_LITE,
    )
    assert out.answer == "ok"
    assert len(waits) >= 1


def test_quota_exhaustion_does_not_trigger_waiting():
    from horizon_rfp_agents.gateway.resilience import QuotaExhausted
    from horizon_rfp_agents.llm import _all_down

    assert not _all_down(QuotaExhausted("gemini:x", 0.0))
    assert _all_down(ProviderError("deepseek connection error", transient=True))
    assert not _all_down(ProviderError("bad request", status=400))
