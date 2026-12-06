"""Offline fakes for the gateway / compliance tests (no network, no API keys)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from horizon_rfp_agents.compliance.audit import MemoryAuditStore
from horizon_rfp_agents.compliance.session import ComplianceSession
from horizon_rfp_agents.gateway.policy import Policy
from horizon_rfp_agents.gateway.providers import Completion, Target
from horizon_rfp_agents.gateway.resilience import BreakerRegistry, ProviderError
from horizon_rfp_agents.gateway.router import Router
from horizon_rfp_agents.llm import LLM, Cache


def load_policy(env: dict[str, str] | None = None) -> Policy:
    import yaml

    from horizon_rfp_agents.gateway.policy import DEFAULT_POLICY_FILE

    raw = yaml.safe_load(DEFAULT_POLICY_FILE.read_text())
    return Policy.from_dict(raw, env or {}, source=str(DEFAULT_POLICY_FILE))


class FakeProvider:
    """Answers with `reply(target, system, messages)`; can raise scripted errors first."""

    def __init__(
        self, reply: Callable[[Target, str, list], str] | str = '{"answer": "ok"}', errors: list | None = None
    ):
        self.reply = reply
        self.errors = list(errors or [])
        self.calls: list[dict[str, Any]] = []

    def complete(self, target, system, messages, *, temperature, meta=None) -> Completion:
        self.calls.append(
            {"target": target, "system": system, "messages": json.loads(json.dumps(messages)), "meta": meta}
        )
        if self.errors:
            e = self.errors.pop(0)
            if e is not None:
                raise e
        text = self.reply(target, system, messages) if callable(self.reply) else self.reply
        return Completion(text, {"input": 100, "output": 20, "cached": 0}, target.model)


def transient(msg: str = "503 overloaded") -> ProviderError:
    return ProviderError(msg, status=503)


def make_llm(
    tmp_path,
    provider: FakeProvider | None = None,
    env: dict[str, str] | None = None,
    residency: str | None = None,
    tenant: str | None = None,
    mode: str = "live",
    providers: dict[str, Any] | None = None,
    redaction: bool = True,
) -> tuple[LLM, FakeProvider, ComplianceSession]:
    provider = provider or FakeProvider()
    policy = load_policy(env)
    provs = providers or {"deepseek": provider, "gemini": provider, "openai_compat": provider}
    router = Router(policy, providers=provs, breakers=BreakerRegistry(3, 30), sleep=lambda _d: None)
    sess = ComplianceSession.for_run("run-test", store=MemoryAuditStore(), tenant=tenant, residency=residency)
    sess.redactor.enabled = redaction
    tmp_path.mkdir(parents=True, exist_ok=True)
    llm = LLM(cache=Cache(tmp_path / "cache.sqlite"), mode=mode, compliance=sess, router=router)
    return llm, provider, sess
