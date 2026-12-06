"""Runtime settings, read from the environment once per process.

Everything defaults to a zero-dependency dev mode: filesystem run store, local object store, runs executed
in the API process, in-process event fan-out. Each production service is switched on by its env var.
See docs/runtime.md for the full contract.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

DEFAULT_TENANT = "default"


def _float(env: Mapping[str, str], key: str, default: float) -> float:
    v = env.get(key)
    return float(v) if v not in (None, "") else default


def _int(env: Mapping[str, str], key: str, default: int) -> int:
    v = env.get(key)
    return int(v) if v not in (None, "") else default


def _bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    v = env.get(key)
    if v in (None, ""):
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class RuntimeSettings:
    database_url: str | None = None  # unset -> filesystem run store
    redis_url: str | None = None  # unset -> in-process (inline) or DB-polling (worker) event fan-out
    object_store: Literal["local", "s3"] = "local"
    s3_endpoint_url: str | None = None
    s3_bucket: str | None = None
    s3_prefix: str = "runs/"
    s3_region: str | None = None
    runs_dir: Path | None = None  # local runs/artefact root; None -> the package's runs/ folder
    queue: Literal["inline", "db"] = "inline"
    worker_concurrency: int = 2
    worker_metrics_port: int = 9100
    worker_poll_s: float = 1.0
    worker_drain_s: float = 120.0
    job_lease_s: float = 60.0
    job_max_attempts: int = 3
    job_backoff_s: float = 5.0
    job_backoff_max_s: float = 300.0
    checkpoints: bool = True
    auto_migrate: bool = False
    api_keys: str | None = None
    tenant_max_concurrent: int = 4
    tenant_daily_budget_usd: float = 25.0
    log_format: Literal["json", "text"] = "text"
    log_level: str = "INFO"
    otel_endpoint: str | None = None
    event_poll_s: float = 0.5

    @property
    def heartbeat_s(self) -> float:
        return max(self.job_lease_s / 3.0, 0.2)

    @property
    def is_sqlite(self) -> bool:
        return bool(self.database_url and self.database_url.startswith("sqlite"))

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> RuntimeSettings:
        e = os.environ if env is None else env
        db = e.get("DATABASE_URL") or None
        queue = (e.get("HORIZON_QUEUE") or ("db" if db else "inline")).lower()
        if queue not in ("inline", "db"):
            raise ValueError(f"HORIZON_QUEUE must be inline|db, got {queue!r}")
        if queue == "db" and not db:
            raise ValueError("HORIZON_QUEUE=db needs DATABASE_URL (postgresql://... or sqlite:///...)")
        store = (e.get("OBJECT_STORE") or "local").lower()
        if store not in ("local", "s3"):
            raise ValueError(f"OBJECT_STORE must be local|s3, got {store!r}")
        log_format = (e.get("LOG_FORMAT") or "text").lower()
        runs_dir = e.get("HORIZON_RUNS_DIR")
        return cls(
            database_url=db,
            redis_url=e.get("REDIS_URL") or None,
            object_store=store,  # type: ignore[arg-type]
            s3_endpoint_url=e.get("S3_ENDPOINT_URL") or None,
            s3_bucket=e.get("S3_BUCKET") or None,
            s3_prefix=e.get("S3_PREFIX", "runs/"),
            s3_region=e.get("AWS_REGION") or e.get("AWS_DEFAULT_REGION") or None,
            runs_dir=Path(runs_dir) if runs_dir else None,
            queue=queue,  # type: ignore[arg-type]
            worker_concurrency=max(1, _int(e, "HORIZON_WORKER_CONCURRENCY", 2)),
            worker_metrics_port=_int(e, "HORIZON_WORKER_METRICS_PORT", 9100),
            worker_poll_s=_float(e, "HORIZON_WORKER_POLL_S", 1.0),
            worker_drain_s=_float(e, "HORIZON_WORKER_DRAIN_S", 120.0),
            job_lease_s=_float(e, "HORIZON_JOB_LEASE_S", 60.0),
            job_max_attempts=max(1, _int(e, "HORIZON_JOB_MAX_ATTEMPTS", 3)),
            job_backoff_s=_float(e, "HORIZON_JOB_BACKOFF_S", 5.0),
            job_backoff_max_s=_float(e, "HORIZON_JOB_BACKOFF_MAX_S", 300.0),
            checkpoints=_bool(e, "HORIZON_CHECKPOINTS", True),
            auto_migrate=_bool(e, "HORIZON_AUTO_MIGRATE", bool(db and db.startswith("sqlite"))),
            api_keys=e.get("HORIZON_API_KEYS") or None,
            tenant_max_concurrent=_int(e, "HORIZON_TENANT_MAX_CONCURRENT_RUNS", 4),
            tenant_daily_budget_usd=_float(e, "HORIZON_TENANT_DAILY_BUDGET_USD", 25.0),
            log_format="json" if log_format == "json" else "text",
            log_level=(e.get("LOG_LEVEL") or "INFO").upper(),
            otel_endpoint=e.get("OTEL_EXPORTER_OTLP_ENDPOINT") or None,
            event_poll_s=_float(e, "HORIZON_EVENT_POLL_S", 0.5),
        )
