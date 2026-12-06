"""Residency policy: load the YAML, resolve the residency context, and decide whether a route is allowed.

`check()` is the single enforcement point. It returns the list of reasons a payload of a given data class
may NOT go to an endpoint under a residency profile; an empty list means allowed. The router refuses to
call any endpoint with a non-empty list and raises `PolicyViolation` when nothing is left.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..compliance.classification import DataClass

DEFAULT_POLICY_FILE = Path(__file__).with_name("policy.yaml")
GCC_REGIONS = ("SA", "AE", "QA", "BH", "OM", "KW")


class PolicyViolation(RuntimeError):
    """Raised when no model endpoint is allowed to receive this payload. Never retried, never swallowed."""

    def __init__(self, msg: str, decisions: list[dict[str, Any]] | None = None):
        super().__init__(msg)
        self.decisions = decisions or []


class PolicyError(ValueError):
    """The policy file itself is invalid."""


_ENV = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


def _interp(value: Any, env: dict[str, str]) -> Any:
    if isinstance(value, str):
        whole = _ENV.fullmatch(value)
        if whole:  # a value that is only ${VAR}: unset -> None (not configured)
            got = env.get(whole.group(1)) or whole.group(2)
            return got if got not in ("", None) else None
        return _ENV.sub(lambda m: env.get(m.group(1)) or (m.group(2) or ""), value)
    if isinstance(value, list):
        return [_interp(v, env) for v in value]
    if isinstance(value, dict):
        return {k: _interp(v, env) for k, v in value.items()}
    return value


def _training(v: Any) -> str:
    s = str(v).strip().lower() if v is not None else "unknown"
    if s in ("true", "yes", "1"):
        return "true"
    if s in ("false", "no", "0"):
        return "false"
    return "unknown"


@dataclass(frozen=True)
class Endpoint:
    id: str
    provider: str
    region: str
    max_data_class: DataClass
    training_on_data: str  # "true" | "false" | "unknown"
    operator: str = ""
    base_url: str | None = None
    api_key_env: str | None = None
    model: str | None = None
    effort: str | None = None
    family: str | None = None
    timeout_s: float = 120.0
    json_mode: bool = True
    arabic: bool = False
    price: dict[str, float] = field(default_factory=dict)
    notes: str = ""

    @property
    def may_train(self) -> bool:
        return self.training_on_data != "false"  # unknown is enforced as "may train"

    @property
    def configured(self) -> bool:
        """Direct providers are always configured (missing keys fail at call time, as before)."""
        return self.provider in ("deepseek", "gemini") or bool(self.base_url)

    def facts(self) -> dict[str, Any]:
        return {
            "endpoint": self.id,
            "provider": self.provider,
            "operator": self.operator,
            "region": self.region,
            "training_on_data": self.training_on_data,
            "max_data_class": self.max_data_class.label,
            "family": self.family,
        }


@dataclass(frozen=True)
class Residency:
    name: str
    allowed_regions: tuple[str, ...]
    personal_regions: tuple[str, ...]
    allow_training_up_to: DataClass | None
    routes: dict[str, tuple[str, ...]]
    description: str = ""


@dataclass(frozen=True)
class RoutingContext:
    """Who the call is for and which residency rules apply."""

    residency: str = "global"
    tenant: str | None = None
    home_region: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {"residency": self.residency, "tenant": self.tenant, "home_region": self.home_region}


@dataclass
class Policy:
    endpoints: dict[str, Endpoint]
    residencies: dict[str, Residency]
    tenants: dict[str, dict[str, str]]
    defaults: dict[str, Any]
    source: str = ""

    # ------------------------------------------------------------------ load
    @classmethod
    def load(cls, path: Path | str | None = None, env: dict[str, str] | None = None) -> Policy:
        p = Path(path or os.getenv("HORIZON_POLICY_FILE") or DEFAULT_POLICY_FILE)
        raw = yaml.safe_load(p.read_text())
        return cls.from_dict(raw, env, source=str(p))

    @classmethod
    def from_dict(cls, raw: dict[str, Any], env: dict[str, str] | None = None, source: str = "") -> Policy:
        env = dict(os.environ) if env is None else env
        raw = _interp(raw, env)
        defaults = raw.get("defaults", {}) or {}
        endpoints: dict[str, Endpoint] = {}
        for eid, e in (raw.get("endpoints") or {}).items():
            try:
                endpoints[eid] = Endpoint(
                    id=eid,
                    provider=e["provider"],
                    region=str(e.get("region") or "GLOBAL").upper(),
                    max_data_class=DataClass.parse(e.get("max_data_class"), DataClass.PUBLIC),
                    training_on_data=_training(e.get("training_on_data")),
                    operator=e.get("operator") or "",
                    base_url=e.get("base_url"),
                    api_key_env=e.get("api_key_env"),
                    model=e.get("model"),
                    effort=e.get("effort"),
                    family=e.get("family"),
                    timeout_s=float(e.get("timeout_s") or defaults.get("timeout_s", 120)),
                    json_mode=bool(e.get("json_mode", True)),
                    arabic=bool(e.get("arabic", False)),
                    price={k: float(v) for k, v in (e.get("price") or {}).items()},
                    notes=(e.get("notes") or "").strip(),
                )
            except (KeyError, ValueError) as err:
                raise PolicyError(f"endpoint {eid}: {err}") from err
        residencies: dict[str, Residency] = {}
        for name, r in (raw.get("residency") or {}).items():
            atu = r.get("allow_training_up_to")
            routes = {role: tuple(v or []) for role, v in (r.get("routes") or {}).items()}
            for role, ids in routes.items():
                for i in ids:
                    if not i.startswith("@") and i not in endpoints:
                        raise PolicyError(f"residency {name}: route {role} names unknown endpoint {i}")
            residencies[name] = Residency(
                name=name,
                allowed_regions=tuple(str(x).upper() for x in r.get("allowed_regions") or []),
                personal_regions=tuple(str(x) for x in r.get("personal_regions") or []),
                allow_training_up_to=None if atu in (None, "none", "None", False) else DataClass.parse(atu),
                routes=routes,
                description=(r.get("description") or "").strip(),
            )
        if not residencies:
            raise PolicyError("policy declares no residency profiles")
        return cls(endpoints, residencies, raw.get("tenants") or {}, defaults, source)

    # ------------------------------------------------------------------ context
    def residency(self, name: str) -> Residency:
        if name not in self.residencies:
            raise PolicyError(f"unknown residency {name!r}; policy defines {sorted(self.residencies)}")
        return self.residencies[name]

    def endpoint_for_provider(self, provider: str) -> Endpoint:
        """Facts for a caller-supplied ModelSpec ("@spec"): the endpoint whose id is the provider name."""
        if provider in self.endpoints:
            return self.endpoints[provider]
        raise PolicyError(f"no endpoint facts declared for provider {provider!r}; add it to the policy file")

    # ------------------------------------------------------------------ the rule
    def check(self, ep: Endpoint, data_class: DataClass, ctx: RoutingContext) -> list[str]:
        r = self.residency(ctx.residency)
        reasons: list[str] = []
        if data_class > ep.max_data_class:
            reasons.append(
                f"data class '{data_class.label}' is above what {ep.id} is cleared for ('{ep.max_data_class.label}')"
            )
        if "*" not in r.allowed_regions and ep.region not in r.allowed_regions:
            reasons.append(
                f"{ep.id} processes in {ep.region}, outside residency '{r.name}' regions {list(r.allowed_regions)}"
            )
        if data_class >= DataClass.PERSONAL and "*" not in r.personal_regions:
            allowed = {ctx.home_region if x == "home" else x for x in r.personal_regions} - {None}
            if ep.region not in allowed:
                where = sorted(allowed) if allowed else "nowhere (tenant home region unknown)"
                reasons.append(f"personal data may only be processed in {where}; {ep.id} is in {ep.region}")
        if ep.may_train and (r.allow_training_up_to is None or data_class > r.allow_training_up_to):
            limit = r.allow_training_up_to.label if r.allow_training_up_to is not None else "no data"
            reasons.append(
                f"{ep.id} may use prompts for training (training_on_data={ep.training_on_data}); "
                f"residency '{r.name}' tolerates that for {limit} only"
            )
        return reasons


# ---------------------------------------------------------------------- residency context resolution

TenantResolver = Callable[[str], dict[str, str] | None]
_tenant_resolver: TenantResolver | None = None


def set_tenant_resolver(fn: TenantResolver | None) -> None:
    """Per-tenant override hook (e.g. look the tenant up in the runtime's Postgres). Returns
    {"residency": ..., "home_region": ...} or None to fall back to the policy file / environment."""
    global _tenant_resolver
    _tenant_resolver = fn


def resolve_context(policy: Policy, tenant: str | None = None, residency: str | None = None) -> RoutingContext:
    """Precedence: explicit argument > tenant resolver hook > policy `tenants:` > environment > global."""
    tenant = tenant or os.getenv("HORIZON_TENANT") or None
    over: dict[str, str] = {}
    if tenant:
        if _tenant_resolver is not None:
            over = _tenant_resolver(tenant) or {}
        if not over:
            over = dict(policy.tenants.get(tenant, {}) or {})
    res = residency or over.get("residency") or os.getenv("HORIZON_RESIDENCY") or "global"
    home = over.get("home_region") or os.getenv("HORIZON_HOME_REGION") or None
    policy.residency(res)  # validate
    return RoutingContext(res, tenant, home.upper() if home else None)
