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
