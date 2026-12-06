"""Shared helpers for the runtime tests (plain functions, so no conftest is needed)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from horizon_rfp_agents.runtime import RuntimeSettings, build_runtime
from horizon_rfp_agents.runtime.core import Runtime
from horizon_rfp_agents.runtime.worker import Worker

# The test machine can be slow and shared; full pipeline replays get generous time.
RUN_TIMEOUT_S = 240.0


def settings(tmp: Path, db: str | None = "sqlite", **kw: Any) -> RuntimeSettings:
    base: dict[str, Any] = {
        "runs_dir": tmp / "runs",
        "job_lease_s": 2.0,
        "worker_poll_s": 0.05,
        "job_backoff_s": 0.05,
        "job_backoff_max_s": 0.2,
        "event_poll_s": 0.05,
        "worker_drain_s": 5.0,
        "tenant_max_concurrent": 50,
        "tenant_daily_budget_usd": 1000.0,
    }
    if db == "sqlite":
        base.update(database_url=f"sqlite:///{tmp}/horizon.db", queue="db", auto_migrate=True)
    elif db:
        base.update(database_url=db, queue="db", auto_migrate=True)
    base.update(kw)
    return RuntimeSettings(**base)


def runtime(
    tmp: Path, db: str | None = "sqlite", redis_client: Any = None, s3_client: Any = None, **kw: Any
) -> Runtime:
    return build_runtime(settings(tmp, db, **kw), redis_client=redis_client, s3_client=s3_client)


def wait_for(pred: Callable[[], Any], timeout: float = RUN_TIMEOUT_S, interval: float = 0.05) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        v = pred()
        if v:
            return v
        time.sleep(interval)
    raise AssertionError(f"condition not met within {timeout}s")


class WorkerThread:
    """A real Worker loop on a background thread (signals are only for the main thread)."""

    def __init__(self, rt: Runtime, concurrency: int = 1, worker_id: str | None = None):
        self.worker = Worker(rt, concurrency, worker_id)
        self.thread = threading.Thread(target=self.worker.run, kwargs={"install_signals": False}, daemon=True)

    def __enter__(self) -> Worker:
        self.thread.start()
        return self.worker

    def __exit__(self, *exc: Any) -> None:
        self.worker.stopping.set()
        self.thread.join(timeout=RUN_TIMEOUT_S)


def terminal(rt: Runtime, run_id: str) -> dict[str, Any] | None:
    r = rt.get(run_id)
    return r if r and r["status"] in ("succeeded", "failed", "cancelled") else None


def node_starts(rt: Runtime, run_id: str) -> list[str]:
    return [e["node"] for e in rt.store.events(run_id) if e["type"] == "node_start"]
