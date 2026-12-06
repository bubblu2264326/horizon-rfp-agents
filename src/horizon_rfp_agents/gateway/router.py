"""Rule-based, residency-aware model router.

    plan(role, spec, fallback, data_class, ctx)  -> Plan: ordered allowed candidates + every decision
    call(candidate, system, messages, ...)       -> Completion, with retries / timeout / circuit breaker

Routing is deterministic: role -> ordered route list from the policy's residency profile. `@spec` and
`@fallback` stand for the ModelSpecs the caller passed (the development profile in config.py), so the
default `global` residency without a gateway reproduces the original behaviour exactly, including the
record/replay cache keys. Each candidate is checked against the policy; refused and unavailable candidates
are recorded with their reasons and never called. If nothing is allowed the router raises
`PolicyViolation` before a single byte leaves the process.

This mirrors a LiteLLM proxy's model groups + ordered fallbacks + cooldowns, but keeps the *policy*
decision in our code: a gateway can only be trusted for residency if what its aliases resolve to is
declared (endpoint `gateway`, `LLM_GATEWAY_REGION`).
"""

from __future__ import annotations

import os
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..compliance.classification import DataClass
from ..config import ModelSpec
from .policy import Endpoint, Policy, PolicyViolation, RoutingContext
from .providers import Completion, Provider, Target, default_providers
from .resilience import BreakerRegistry, QuotaExhausted, RetryPolicy, call_with_retry

ROLES = ("research", "strategy", "judge", "verifier", "fallback", "arabic")


@dataclass(frozen=True)
class Candidate:
    endpoint: Endpoint
    spec: ModelSpec  # effective spec: drives the cache key and pricing
    target: Target
    is_fallback: bool
    route: str  # the route token that produced it ("@spec", "gateway", ...)


@dataclass
class Plan:
    role: str
    data_class: DataClass
    ctx: RoutingContext
    candidates: list[Candidate]
    decisions: list[dict[str, Any]] = field(default_factory=list)

    @property
    def primary(self) -> Candidate:
        return self.candidates[0]


_shared_breakers: BreakerRegistry | None = None
_quota_gates: dict[str, float] = {}  # "<endpoint>:<model>" -> monotonic time until which its quota is spent
_semaphores: dict[tuple[str, int], threading.BoundedSemaphore] = {}
_sem_lock = threading.Lock()


def provider_concurrency(policy: Policy) -> dict[str, threading.BoundedSemaphore]:
    """Process-wide caps on in-flight calls per provider: policy `defaults.concurrency` ({provider: n}),
    overridden by HORIZON_CONCURRENCY_<PROVIDER>. Shared across Router instances (and so across runs)."""
    caps = {str(k): int(v) for k, v in (policy.defaults.get("concurrency", {}) or {}).items()}
    for k, v in os.environ.items():
        if k.startswith("HORIZON_CONCURRENCY_") and v.strip().isdigit():
            caps[k.removeprefix("HORIZON_CONCURRENCY_").lower()] = int(v)
    out = {}
    with _sem_lock:
        for prov, n in caps.items():
            if n > 0:
                out[prov] = _semaphores.setdefault((prov, n), threading.BoundedSemaphore(n))
    return out


def shared_breakers(policy: Policy) -> BreakerRegistry:
    global _shared_breakers
    if _shared_breakers is None:
        b = policy.defaults.get("breaker", {}) or {}
        _shared_breakers = BreakerRegistry(int(b.get("failure_threshold", 3)), float(b.get("cooldown_s", 30)))
    return _shared_breakers


class Router:
    def __init__(
        self,
        policy: Policy,
        providers: dict[str, Provider] | None = None,
        breakers: BreakerRegistry | None = None,
        retry: RetryPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
        timeout_s: float | None = None,
    ):
        self.policy = policy
        self.providers = providers or default_providers()
        self.breakers = breakers or shared_breakers(policy)
        r = policy.defaults.get("retry", {}) or {}
        self.retry = retry or RetryPolicy(
            int(r.get("max_attempts", 3)),
            float(r.get("base_s", 1.0)),
            float(r.get("cap_s", 20.0)),
            int(r.get("rate_limit_attempts", 6)),
            float(r.get("rate_limit_cap_s", 60.0)),
        )
        self.sleep, self.rng, self.timeout_s = sleep, rng, timeout_s
        self._limits = provider_concurrency(policy)

    # ------------------------------------------------------------------ planning
    def _candidate(
        self, token: str, role: str, spec: ModelSpec | None, is_fallback: bool
    ) -> tuple[Candidate | None, Endpoint | None, str | None]:
        if token.startswith("@"):
            if spec is None:
                return None, None, "no model spec supplied for this route"
            ep = self.policy.endpoint_for_provider(spec.provider)
            eff = spec
            model, effort = spec.model, spec.effort
        else:
            ep = self.policy.endpoints[token]
            if not ep.configured:
                return None, ep, "not configured (no base URL in the environment)"
            model = (ep.model or "").replace("{role}", role)
            if not model:
                return None, ep, "no model declared"
            effort = ep.effort
            pr = ep.price
            eff = ModelSpec(ep.provider, model, effort, pr.get("in", 0.0), pr.get("cached", 0.0), pr.get("out", 0.0))
        target = Target(
            endpoint=ep.id,
            provider=ep.provider,
            model=model,
            effort=effort,
            base_url=ep.base_url,
            api_key_env=ep.api_key_env,
            json_mode=ep.json_mode,
            timeout_s=self.timeout_s or ep.timeout_s,
        )
        return Candidate(ep, eff, target, is_fallback, token), ep, None

    def plan(
        self,
        role: str,
        spec: ModelSpec,
        fallback: ModelSpec | None,
        data_class: DataClass,
        ctx: RoutingContext,
    ) -> Plan:
        res = self.policy.residency(ctx.residency)
        primary = res.routes.get(role) or res.routes.get("research") or ("@spec",)
        # fallbacks only when the caller asked for one (original semantics); the residency decides which
        fb_routes = res.routes.get("fallback", ("@fallback",)) if fallback is not None else ()
        plan = Plan(role, data_class, ctx, [])
        seen: set[tuple[str | None, ...]] = set()
        for routes, is_fb in ((primary, False), (fb_routes, True)):
            for token in routes:
                use_spec = fallback if token == "@fallback" else spec
                if token == "@fallback" and fallback is None:
                    continue
                cand, ep, why = self._candidate(token, role, use_spec, is_fb)
                decision: dict[str, Any] = {
                    "route": token,
                    "endpoint": ep.id if ep else None,
                    "model": cand.target.model if cand else None,
                    "region": ep.region if ep else None,
                    "fallback": is_fb,
                }
                key = (ep.id, cand.target.model, cand.target.effort) if cand else (token,)
                if key in seen:  # the same endpoint listed again (e.g. as primary and fallback)
                    continue
                seen.add(key)
                if cand is None:
                    plan.decisions.append({**decision, "decision": "unavailable", "reasons": [why]})
                    continue
                reasons = self.policy.check(ep, data_class, ctx)
                if reasons:
                    plan.decisions.append({**decision, "decision": "refused", "reasons": reasons})
                    continue
                plan.decisions.append({**decision, "decision": "allowed", "reasons": []})
                plan.candidates.append(cand)
        if not plan.candidates:
            detail = "; ".join(f"{d['endpoint'] or d['route']}: {', '.join(d['reasons'])}" for d in plan.decisions)
            raise PolicyViolation(
                f"no allowed, configured model endpoint for '{data_class.label}' data, role '{role}', residency "
                f"'{ctx.residency}' (tenant={ctx.tenant}, home={ctx.home_region}). {detail}",
                plan.decisions,
            )
        return plan

    # ------------------------------------------------------------------ execution
    def call(
        self,
        cand: Candidate,
        system: str,
        messages: list[dict[str, str]],
        *,
        temperature: float,
        meta: dict[str, str] | None = None,
        on_retry: Callable[[int, BaseException, float], None] | None = None,
    ) -> Completion:
        provider = self.providers.get(cand.endpoint.provider)
        if provider is None:
            raise PolicyViolation(f"no provider implementation for {cand.endpoint.provider}")
        breaker = self.breakers.get(cand.endpoint.id)
        qkey = f"{cand.endpoint.id}:{cand.target.model}"
        until = _quota_gates.get(qkey, 0.0)
        if until > time.monotonic():  # a daily cap was hit earlier: go straight to the next candidate
            raise QuotaExhausted(qkey, until)
        gate = self._limits.get(cand.endpoint.provider)

        def once() -> Completion:
            if gate is None:
                return provider.complete(cand.target, system, messages, temperature=temperature, meta=meta)
            with gate:  # client-side cap on in-flight calls per provider (free tiers throttle bursts)
                return provider.complete(cand.target, system, messages, temperature=temperature, meta=meta)

        try:
            return call_with_retry(once, self.retry, breaker, sleep=self.sleep, rng=self.rng, on_retry=on_retry)
        except QuotaExhausted as e:
            _quota_gates[qkey] = e.until
            raise
