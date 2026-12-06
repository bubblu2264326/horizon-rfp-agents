"""Job queue: the API enqueues a run, a worker leases it, executes it and acknowledges it.

`SqlQueue` is a transactional queue in the same Postgres database as the runs (the pattern used by
Oban, good_job, River, procrastinate and pgqueuer):

* claim      `SELECT ... FOR UPDATE SKIP LOCKED` picks one ready job without blocking on rows other workers
             hold, then a guarded `UPDATE` takes a lease (`lease_until`). On SQLite (dev) the write lock
             taken at BEGIN gives the same exclusivity.
* lease      the worker heartbeats every lease/3 seconds. A crashed worker stops heartbeating; once
             `lease_until` passes, the job is claimable again (visibility timeout) and the run resumes from
             its last checkpoint. Heartbeats are fenced on (worker_id, attempts), so a worker whose lease was
             taken over learns it has lost the job and stops.
* retries    failures retry with exponential backoff and jitter up to `max_attempts`, then dead-letter.
* cancel     queued jobs are cancelled at once; running ones get `cancel_requested`, which the worker sees on
             its next heartbeat and honours at the next graph node boundary.
* delivery   at-least-once. Idempotency lives in the executor: a run that already finished is acked
             without running again, and a re-delivered run resumes instead of restarting.

`InlineQueue` runs jobs on a thread pool inside the API process (dev / `horizon serve`), with the same
executor, retries and cancellation, but no durability beyond the run checkpoints.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import Engine, and_, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from . import db
from .settings import RuntimeSettings

log = logging.getLogger("horizon.queue")


@dataclass
class Job:
    id: int
    run_id: str
    tenant_id: str
    attempts: int  # including the current one
    max_attempts: int
    worker_id: str | None = None
    expired: bool = False  # claimed because a previous worker's lease ran out
    exhausted: bool = False  # lease ran out on the last allowed attempt: dead-letter, don't run


def backoff(attempt: int, base_s: float, max_s: float, rng: random.Random | None = None) -> float:
    """Exponential backoff with "equal jitter" (AWS Architecture Blog, Exponential Backoff and Jitter)."""
    d = min(max_s, base_s * (2 ** max(attempt - 1, 0)))
    return d / 2 + (rng or random).uniform(0, d / 2)


class SqlQueue:
    kind = "db"

    def __init__(self, engine: Engine, settings: RuntimeSettings):
        self.engine = engine
        self.s = settings

    def new_job(self, delay_s: float = 0.0) -> dict:
        """Column values for a fresh job (run_id/tenant_id added by the caller), so the run store can
        insert it in the same transaction as the run."""
        now = time.time()
        return {
            "status": "queued",
            "attempts": 0,
            "max_attempts": self.s.job_max_attempts,
            "run_after": now + delay_s,
            "cancel_requested": False,
            "created": now,
            "updated": now,
        }

    def enqueue(self, run_id: str, tenant_id: str, delay_s: float = 0.0) -> None:
        try:
            with self.engine.begin() as c:
                c.execute(insert(db.jobs).values(**self.new_job(delay_s), run_id=run_id, tenant_id=tenant_id))
        except IntegrityError:
            log.info("job for run %s already enqueued", run_id)  # idempotent enqueue

    def claim(self, worker_id: str) -> Job | None:
        j = db.jobs.c
        now = time.time()
        with self.engine.begin() as c:
            row = c.execute(
                select(j.id, j.run_id, j.tenant_id, j.status, j.attempts, j.max_attempts)
                .where(
                    or_(
                        and_(j.status == "queued", j.run_after <= now),
                        and_(j.status == "running", j.lease_until < now),
                    )
                )
                .order_by(j.run_after, j.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if row is None:
                return None
            expired = row.status == "running"
            if expired and row.attempts >= row.max_attempts:
                c.execute(
                    update(db.jobs)
                    .where(j.id == row.id, j.attempts == row.attempts, j.status == "running")
                    .values(status="dead", lease_until=None, last_error="lease expired on final attempt", updated=now)
                )
                return Job(row.id, row.run_id, row.tenant_id, row.attempts, row.max_attempts, None, True, True)
            res = c.execute(
                update(db.jobs)
                .where(j.id == row.id, j.status == row.status, j.attempts == row.attempts)
                .values(
                    status="running",
                    attempts=row.attempts + 1,
                    lease_until=now + self.s.job_lease_s,
                    worker_id=worker_id,
                    updated=now,
                )
            )
            if res.rowcount != 1:
                return None  # another worker won the race (SQLite path)
        return Job(row.id, row.run_id, row.tenant_id, row.attempts + 1, row.max_attempts, worker_id, expired)

    def _owned(self, job: Job):
        j = db.jobs.c
        return and_(j.id == job.id, j.worker_id == job.worker_id, j.attempts == job.attempts, j.status == "running")

    def heartbeat(self, job: Job) -> tuple[bool, bool]:
        """Extend the lease. Returns (still_owned, cancel_requested)."""
        now = time.time()
        with self.engine.begin() as c:
            res = c.execute(
                update(db.jobs).where(self._owned(job)).values(lease_until=now + self.s.job_lease_s, updated=now)
            )
            cancel = c.execute(select(db.jobs.c.cancel_requested).where(db.jobs.c.id == job.id)).scalar()
        return res.rowcount == 1, bool(cancel)

    def finish(self, job: Job, status: Literal["succeeded", "failed", "cancelled", "dead"], error: str | None = None):
        with self.engine.begin() as c:
            res = c.execute(
                update(db.jobs)
                .where(self._owned(job))
                .values(status=status, lease_until=None, last_error=error, updated=time.time())
            )
        return res.rowcount == 1

    def retry(self, job: Job, error: str) -> float:
        delay = backoff(job.attempts, self.s.job_backoff_s, self.s.job_backoff_max_s)
        with self.engine.begin() as c:
            c.execute(
                update(db.jobs)
                .where(self._owned(job))
                .values(
                    status="queued",
                    run_after=time.time() + delay,
                    lease_until=None,
                    worker_id=None,
                    last_error=error,
                    updated=time.time(),
                )
            )
        return delay

    def release(self, job: Job) -> None:
        """Hand an unfinished job back immediately (graceful shutdown ran out of drain time). The attempt
        is not counted against the job, because the run was interrupted, not failing."""
        with self.engine.begin() as c:
            c.execute(
                update(db.jobs)
                .where(self._owned(job))
                .values(
                    status="queued",
                    attempts=job.attempts - 1,
                    run_after=time.time(),
                    lease_until=None,
                    worker_id=None,
                    updated=time.time(),
                )
            )

    def request_cancel(self, run_id: str) -> Literal["cancelled", "requested", "missing", "finished"]:
        j = db.jobs.c
        now = time.time()
        with self.engine.begin() as c:
            row = c.execute(select(j.status).where(j.run_id == run_id).with_for_update()).first()
            if row is None:
                return "missing"
            if row.status == "queued":
                c.execute(
                    update(db.jobs)
                    .where(j.run_id == run_id)
                    .values(status="cancelled", cancel_requested=True, updated=now)
                )
                return "cancelled"
            if row.status == "running":
                c.execute(update(db.jobs).where(j.run_id == run_id).values(cancel_requested=True, updated=now))
                return "requested"
            return "finished"

    def depth(self) -> dict[str, int]:
        j = db.jobs.c
        with self.engine.connect() as c:
            rows = c.execute(
                select(j.status, func.count()).where(j.status.in_(("queued", "running"))).group_by(j.status)
            ).all()
        out = {"queued": 0, "running": 0}
        out.update({s: n for s, n in rows})
        return out

    def ping(self) -> None:
        with self.engine.connect() as c:
            c.execute(select(func.count()).select_from(db.jobs).where(db.jobs.c.id == -1))


class InlineQueue:
    """Thread pool in the API process. `handler(run_id, attempt, cancel_check)` runs the job."""

    kind = "inline"

    def __init__(self, settings: RuntimeSettings, handler: Callable[[Job, threading.Event], str]):
        self.s = settings
        self._handler = handler
        self._pool = ThreadPoolExecutor(max_workers=settings.worker_concurrency, thread_name_prefix="run")
        self._lock = threading.Lock()
        self._queued: set[str] = set()
        self._running: dict[str, threading.Event] = {}
        self._cancelled: set[str] = set()
        self._ids = 0

    def enqueue(self, run_id: str, tenant_id: str, delay_s: float = 0.0) -> None:
        with self._lock:
            if run_id in self._queued or run_id in self._running:
                return
            self._queued.add(run_id)
            self._ids += 1
            job = Job(self._ids, run_id, tenant_id, 0, self.s.job_max_attempts, "inline")
        self._pool.submit(self._run, job, delay_s)

    def _run(self, job: Job, delay_s: float) -> None:
        if delay_s:
            time.sleep(delay_s)
        while True:
            with self._lock:
                self._queued.discard(job.run_id)
                if job.run_id in self._cancelled:
                    return
                cancel = self._running.setdefault(job.run_id, threading.Event())
            job.attempts += 1
            try:
                outcome = self._handler(job, cancel)
            except Exception:
                log.exception("inline job %s crashed", job.run_id)
                outcome = "retry"
            if outcome != "retry" or job.attempts >= job.max_attempts:
                break
            time.sleep(backoff(job.attempts, self.s.job_backoff_s, self.s.job_backoff_max_s))
        with self._lock:
            self._running.pop(job.run_id, None)

    def request_cancel(self, run_id: str) -> Literal["cancelled", "requested", "missing", "finished"]:
        with self._lock:
            if run_id in self._running:
                self._running[run_id].set()
                return "requested"
            if run_id in self._queued:
                self._cancelled.add(run_id)
                return "cancelled"
        return "missing"

    def depth(self) -> dict[str, int]:
        with self._lock:
            return {"queued": len(self._queued), "running": len(self._running)}

    def ping(self) -> None:
        return None

    def shutdown(self, wait: bool = True) -> None:
        self._pool.shutdown(wait=wait, cancel_futures=not wait)
