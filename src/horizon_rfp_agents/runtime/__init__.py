"""Production runtime: durable run storage, job queue + workers, resumable runs, cross-replica event
streaming, multi-tenancy groundwork and observability. See docs/runtime.md."""

from __future__ import annotations

import threading

from . import db, metrics
from .core import Runtime, build_runtime
from .settings import DEFAULT_TENANT, RuntimeSettings

__all__ = [
    "DEFAULT_TENANT",
    "Runtime",
    "RuntimeSettings",
    "build_runtime",
    "db",
    "get_runtime",
    "metrics",
    "set_runtime",
]

_rt: Runtime | None = None
_lock = threading.Lock()


def get_runtime() -> Runtime:
    """The process-wide runtime, built from the environment on first use."""
    global _rt
    with _lock:
        if _rt is None:
            from . import metrics

            _rt = build_runtime()
            metrics.bind_runtime(_rt)
        return _rt


def set_runtime(rt: Runtime | None) -> Runtime | None:
    """Swap the process-wide runtime (tests, embedding). Returns the previous one."""
    global _rt
    with _lock:
        prev, _rt = _rt, rt
        if rt is not None:
            from . import metrics

            metrics.bind_runtime(rt)
        return prev
