"""Model providers behind one interface.

    Provider.complete(target, system, messages, temperature=..., timeout_s=..., meta=...) -> Completion

* `DeepSeekProvider` and `GeminiProvider` are the direct developer providers the system shipped with.
* `OpenAICompatProvider` speaks the OpenAI Chat Completions wire format, which covers:
  - an **LLM gateway**: a LiteLLM proxy (`model` = alias such as `horizon-research`) or Cloudflare AI
    Gateway's OpenAI-compatible endpoint (`.../compat`, `model` = `provider/model`);
  - **in-region endpoints** that serve open-weight models: Core42 Compass (UAE), HUMAIN/Groq (KSA),
    OCI Generative AI Abu Dhabi, or a self-hosted vLLM serving Falcon-H1 Arabic / Jais.

Providers do no retrying themselves (`max_retries=0`); retries, timeouts and circuit breaking live in
the router so every attempt is visible in the routing decision and the audit log.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

from .resilience import ProviderError


@dataclass(frozen=True)
class Target:
    """What to call: one endpoint + model, resolved by the router."""

    endpoint: str  # endpoint id in the policy file
    provider: str  # deepseek | gemini | openai_compat
    model: str
    effort: str | None = None
    base_url: str | None = None
    api_key_env: str | None = None
    json_mode: bool = True
    timeout_s: float = 120.0
    max_tokens: int = 16000
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def api_key(self) -> str | None:
        return os.getenv(self.api_key_env) if self.api_key_env else None


@dataclass
class Completion:
    text: str
    usage: dict[str, int]  # input, output, cached
    served_model: str | None = None


class Provider(Protocol):
    def complete(
        self,
        target: Target,
        system: str,
        messages: list[dict[str, str]],
        *,
        temperature: float,
        meta: dict[str, str] | None = None,
    ) -> Completion: ...


def _wrap_openai_error(e: Exception, who: str) -> ProviderError:
    if isinstance(e, APIStatusError):
        ra = None
        try:
            ra = float(e.response.headers.get("retry-after", "")) if e.response is not None else None
        except ValueError:
            ra = None
        return ProviderError(f"{who} {e.status_code}: {str(e)[:300]}", status=e.status_code, retry_after=ra)
    if isinstance(e, APITimeoutError):
        return ProviderError(f"{who} timeout: {e}", transient=True)
    if isinstance(e, APIConnectionError):
        return ProviderError(f"{who} connection error: {e}", transient=True)
    return ProviderError(f"{who}: {type(e).__name__}: {e}")


class _OpenAIWire:
    """Shared Chat Completions call for DeepSeek and any OpenAI-compatible endpoint."""

    name = "openai_compat"

    def __init__(self) -> None:
        self._clients: dict[tuple[str, str, float], OpenAI] = {}

    def _client(self, base_url: str, key: str, timeout_s: float) -> OpenAI:
        k = (base_url, key, timeout_s)
        if k not in self._clients:
            self._clients[k] = OpenAI(api_key=key, base_url=base_url, timeout=timeout_s, max_retries=0)
        return self._clients[k]

    def _create(
        self, target: Target, base_url: str, key: str, system: str, messages, temperature, extra_headers, extra_body
    ):
        kwargs: dict[str, Any] = {}
        if target.effort:
            kwargs["reasoning_effort"] = target.effort
        if target.json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        if extra_headers:
            kwargs["extra_headers"] = extra_headers
        if extra_body:
            kwargs["extra_body"] = extra_body
        try:
            r = self._client(base_url, key, target.timeout_s).chat.completions.create(
                model=target.model,
                messages=[{"role": "system", "content": system}, *messages],
                temperature=temperature,
                max_tokens=target.max_tokens,
                **kwargs,
            )
        except Exception as e:
            raise _wrap_openai_error(e, target.endpoint) from e
        u = r.usage
        cached = getattr(u, "prompt_cache_hit_tokens", None)
        if cached is None:
            details = getattr(u, "prompt_tokens_details", None)
            cached = getattr(details, "cached_tokens", 0) if details else 0
        return Completion(
            r.choices[0].message.content or "",
            {"input": u.prompt_tokens if u else 0, "output": u.completion_tokens if u else 0, "cached": cached or 0},
            getattr(r, "model", None),
        )


class DeepSeekProvider(_OpenAIWire):
    name = "deepseek"
    BASE_URL = "https://api.deepseek.com"

    def complete(self, target, system, messages, *, temperature, meta=None) -> Completion:
        key = target.api_key or os.getenv("DEEPSEEK_API_KEY")
        if not key:
            raise ProviderError("DEEPSEEK_API_KEY missing", transient=False)
        return self._create(target, target.base_url or self.BASE_URL, key, system, messages, temperature, None, None)


class OpenAICompatProvider(_OpenAIWire):
    """Gateway (LiteLLM / Cloudflare AI Gateway) or any in-region OpenAI-compatible endpoint."""

    name = "openai_compat"

    def complete(self, target, system, messages, *, temperature, meta=None) -> Completion:
        if not target.base_url:
            raise ProviderError(f"{target.endpoint}: base URL not configured", transient=False)
        key = target.api_key or "none"  # self-hosted vLLM endpoints often need no key
        headers = dict(target.headers)
        body = None
        if meta:
            # LiteLLM reads `metadata` (spend logs, tags) and `user`; the x-horizon-* headers are for
            # gateways that log headers (Cloudflare AI Gateway custom metadata, nginx).
            headers.update({f"x-horizon-{k.replace('_', '-')}": str(v) for k, v in meta.items()})
            body = {"metadata": {"tags": [f"{k}:{v}" for k, v in meta.items()]}, "user": meta.get("tenant", "")}
        return self._create(target, target.base_url, key, system, messages, temperature, headers, body)


class GeminiProvider:
    name = "gemini"
    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self) -> None:
        self._http: dict[float, httpx.Client] = {}

    def complete(self, target, system, messages, *, temperature, meta=None) -> Completion:
        key = target.api_key or os.getenv("GEMINI_API_KEY")
        if not key:
            raise ProviderError("GEMINI_API_KEY missing", transient=False)
        contents = [
            {"role": "user" if m["role"] == "user" else "model", "parts": [{"text": m["content"]}]} for m in messages
        ]
        gen: dict[str, Any] = {"temperature": temperature}
        if target.json_mode:
            gen["responseMimeType"] = "application/json"
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents, "generationConfig": gen}
        url = f"{target.base_url or self.BASE_URL}/models/{target.model}:generateContent"
        client = self._http.setdefault(target.timeout_s, httpx.Client(timeout=target.timeout_s))
        try:
            r = client.post(url, json=body, headers={"x-goog-api-key": key})
        except httpx.TimeoutException as e:
            raise ProviderError(f"gemini timeout: {e}", transient=True) from e
        except httpx.TransportError as e:
            raise ProviderError(f"gemini connection error: {e}", transient=True) from e
        if r.status_code != 200:
            ra = r.headers.get("retry-after")
            retry_after = float(ra) if ra and ra.replace(".", "", 1).isdigit() else None
            quota, delay = _gemini_quota_info(r.text)
            raise ProviderError(
                f"gemini {r.status_code}{f' [{quota}]' if quota else ''}: {r.text[:300]}",
                status=r.status_code,
                retry_after=retry_after if retry_after is not None else delay,
            )
        d = r.json()
        parts = d.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        um = d.get("usageMetadata", {})
        return Completion(
            text,
            {
                "input": um.get("promptTokenCount", 0),
                "output": um.get("candidatesTokenCount", 0) + um.get("thoughtsTokenCount", 0),
                "cached": um.get("cachedContentTokenCount", 0),
            },
            d.get("modelVersion"),
        )


def default_providers() -> dict[str, Provider]:
    compat = OpenAICompatProvider()
    return {"deepseek": DeepSeekProvider(), "gemini": GeminiProvider(), "openai_compat": compat, "gateway": compat}


def _gemini_quota_info(body: str) -> tuple[str, float | None]:
    """Pull the violated quota ids and the RetryInfo delay out of a Gemini error body.

    A 429 says "You exceeded your current quota" for both per-minute and per-day limits; only the details
    tell them apart (e.g. `GenerateRequestsPerDayPerProjectPerModel-FreeTier`, `retryDelay: "31s"`)."""
    try:
        details = json.loads(body).get("error", {}).get("details", []) or []
    except (ValueError, AttributeError):
        return "", None
    quotas: list[str] = []
    delay = None
    for d in details:
        for v in d.get("violations", []) or []:
            if v.get("quotaId"):
                quotas.append(str(v["quotaId"]))
        rd = d.get("retryDelay")
        if isinstance(rd, str) and rd.endswith("s"):
            delay = float(rd[:-1]) if rd[:-1].replace(".", "", 1).isdigit() else delay
    return ",".join(dict.fromkeys(quotas)), delay
