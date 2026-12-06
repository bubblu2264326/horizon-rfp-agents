"""API-key authentication and tenant resolution.

HORIZON_API_KEYS is a comma-separated list of `<tenant>:<sha256-hex-of-key>` entries (a bare hash means the
default tenant). Only hashes are configured, never keys; generate a key and its entry with
`horizon apikey --tenant acme`. When the variable is unset the API is open and every request belongs to the
default tenant (local dev, or behind the web console's basic-auth proxy on localhost).

Clients send the key in `X-API-Key`. Operational endpoints (/healthz, /readyz, /metrics) and the API root
stay open so probes and scrapers need no secret; restrict /metrics at the network layer.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Callable
from typing import Any

from .settings import DEFAULT_TENANT

OPEN_PATHS = {"/", "/healthz", "/readyz", "/metrics", "/api/health"}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def new_key(tenant: str = DEFAULT_TENANT) -> tuple[str, str]:
    """(plaintext key to hand to the client, HORIZON_API_KEYS entry to configure)."""
    key = "hzn_" + secrets.token_urlsafe(32)
    return key, f"{tenant}:{hash_key(key)}"


def parse_keys(spec: str | None) -> dict[str, str]:
    """HORIZON_API_KEYS -> {sha256: tenant}."""
    out: dict[str, str] = {}
    for raw in (spec or "").split(","):
        item = raw.strip()
        if not item:
            continue
        tenant, _, digest = item.rpartition(":")
        digest = digest.lower()
        if digest.startswith("sha256="):
            digest = digest[7:]
        if not _HEX64.match(digest):
            raise ValueError("HORIZON_API_KEYS entries must be <tenant>:<sha256 hex of the key>")
        out[digest] = tenant or DEFAULT_TENANT
    return out


def tenant_for(key: str | None, keys: dict[str, str]) -> str | None:
    if not key:
        return None
    digest = hash_key(key)
    found = None
    for h, tenant in keys.items():  # constant-time compare against every configured hash
        if hmac.compare_digest(h, digest):
            found = tenant
    return found


class ApiKeyMiddleware:
    """Pure ASGI middleware (does not buffer streaming responses such as SSE)."""

    def __init__(self, app: Any, keys: dict[str, str] | Callable[[], dict[str, str]]):
        self.app = app
        self._keys = keys if callable(keys) else (lambda: keys)

    @property
    def keys(self) -> dict[str, str]:
        return self._keys()

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        keys = self.keys
        if not keys:
            state["tenant_id"] = DEFAULT_TENANT
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path in OPEN_PATHS or scope.get("method") == "OPTIONS":
            state["tenant_id"] = DEFAULT_TENANT
            await self.app(scope, receive, send)
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        tenant = tenant_for(headers.get("x-api-key"), keys)
        if tenant is None:
            body = json.dumps({"detail": "missing or invalid API key (send X-API-Key)"}).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        state["tenant_id"] = tenant
        await self.app(scope, receive, send)
