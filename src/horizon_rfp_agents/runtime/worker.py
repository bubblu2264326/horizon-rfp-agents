"""`horizon worker`: consume the job queue with N concurrent runs per process.

Lifecycle per job: claim (lease) -> heartbeat thread renews the lease and polls for cancellation ->
execute (resumable) -> ack (succeeded / failed / cancelled), retry with backoff, or dead-letter.

SIGTERM/SIGINT: stop claiming and let in-flight runs finish for up to HORIZON_WORKER_DRAIN_S seconds
(set the orchestrator's grace period, e.g. Kubernetes terminationGracePeriodSeconds, a little higher).
Runs still going after that are handed back to the queue and resume elsewhere from their checkpoints.

Also serves GET /healthz and GET /metrics on HORIZON_WORKER_METRICS_PORT (default 9100).
"""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import socket
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from . import metrics
from .core import Runtime
from .logs import log_context
from .queue import Job, SqlQueue

log = logging.getLogger("horizon.worker")


class Worker:
    def __init__(self, rt: Runtime, concurrency: int | None = None, worker_id: str | None = None):
        if not isinstance(rt.queue, SqlQueue):
            raise RuntimeError("`horizon worker` needs a database queue: set DATABASE_URL (and run `horizon migrate`)")
        self.rt = rt
        self.queue: SqlQueue = rt.queue
        self.s = rt.settings
        self.concurrency = concurrency or self.s.worker_concurrency
        self.id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{os.urandom(3).hex()}"
        self._pool = ThreadPoolExecutor(max_workers=self.concurrency, thread_name_prefix="job")
        self._inflight: dict[str, tuple[Job, Future, threading.Event, threading.Event]] = {}
        self._lock = threading.Lock()
        self.stopping = threading.Event()
        self.last_tick = time.monotonic()
        self._http: ThreadingHTTPServer | None = None
        self.processed = 0

    # ------------------------------------------------------------------ loop
    def run(self, install_signals: bool = True, max_jobs: int | None = None) -> None:
        if install_signals:
            signal.signal(signal.SIGTERM, self._on_signal)
            signal.signal(signal.SIGINT, self._on_signal)
        log.info("worker %s started (concurrency %d, lease %.0fs)", self.id, self.concurrency, self.s.job_lease_s)
        try:
            while not self.stopping.is_set():
                self.last_tick = time.monotonic()
                if max_jobs is not None and self.processed >= max_jobs and not self._inflight:
                    break
                claimed = False
                if len(self._inflight) < self.concurrency and (max_jobs is None or self._started < max_jobs):
                    try:
                        job = self.queue.claim(self.id)
                    except Exception:
                        log.exception("claim failed; backing off")
                        job = None
                    if job is not None:
                        claimed = True
                        self._start(job)
                if not claimed:
                    self.stopping.wait(self.s.worker_poll_s)
        finally:
            self.drain()

    _started = 0

    def _on_signal(self, signum: int, _frame: Any) -> None:
        log.info("received %s: draining", signal.Signals(signum).name)
        self.stopping.set()

    def _start(self, job: Job) -> None:
        if job.exhausted:
            self.rt.fail_dead(job, f"worker lost the run {job.attempts} time(s) (lease expired); giving up")
            log.error("run %s dead-lettered after %d lost attempts", job.run_id, job.attempts)
            return
        self._started += 1
        cancel, lost = threading.Event(), threading.Event()
        fut = self._pool.submit(self._process, job, cancel, lost)
        with self._lock:
            self._inflight[job.run_id] = (job, fut, cancel, lost)

    def _process(self, job: Job, cancel: threading.Event, lost: threading.Event) -> None:
        stop_hb = threading.Event()
        hb = threading.Thread(target=self._heartbeat, args=(job, cancel, lost, stop_hb), daemon=True)
        hb.start()
        try:
            with log_context(run_id=job.run_id, tenant_id=job.tenant_id):
                if job.expired:
                    log.warning("reclaimed run %s after its lease expired (attempt %d)", job.run_id, job.attempts)
                try:
                    out = self.rt.execute(job, cancel, lost)
                except Exception as e:  # executor bugs: treat like a failed attempt
                    log.exception("executor crashed")
                    out = "retry" if job.attempts < job.max_attempts else "failed"
                    err = f"{type(e).__name__}: {e}"
                else:
                    err = None
                stop_hb.set()
                if out in ("succeeded", "skipped"):
                    self.queue.finish(job, "succeeded")
                elif out == "cancelled":
                    self.queue.finish(job, "cancelled")
                elif out == "failed":
                    self.queue.finish(job, "failed", err or (self.rt.store.get_run(job.run_id) or {}).get("error"))
                elif out == "retry":
                    delay = self.queue.retry(job, err or (self.rt.store.get_run(job.run_id) or {}).get("error") or "")
                    log.info("retrying run %s in %.1fs", job.run_id, delay)
                # "lost": another worker owns the job now; touch nothing
        finally:
            stop_hb.set()
            with self._lock:
                self._inflight.pop(job.run_id, None)
            self.processed += 1

    def _heartbeat(self, job: Job, cancel: threading.Event, lost: threading.Event, stop: threading.Event) -> None:
        while not stop.wait(self.s.heartbeat_s):
            try:
                owned, cancel_req = self.queue.heartbeat(job)
            except Exception:
                log.warning("heartbeat failed for %s", job.run_id, exc_info=True)
                continue
            if not owned:
                log.warning("lease on %s lost to another worker", job.run_id)
                lost.set()
                return
            if cancel_req and not cancel.is_set():
                log.info("cancellation requested for %s", job.run_id)
                cancel.set()

    # ------------------------------------------------------------------ shutdown
    def drain(self) -> None:
        deadline = time.monotonic() + self.s.worker_drain_s
        with self._lock:
            pending = list(self._inflight.values())
        if pending:
            log.info("draining %d in-flight run(s) for up to %.0fs", len(pending), self.s.worker_drain_s)
        for _job, fut, _cancel, _lost in pending:
            with contextlib.suppress(Exception):
                fut.result(timeout=max(0.0, deadline - time.monotonic()))
        with self._lock:
            left = list(self._inflight.values())
        for job, _fut, _cancel, lost in left:
            lost.set()  # stop at the next node boundary if the process lives that long
            self.queue.release(job)
            log.warning("released unfinished run %s back to the queue", job.run_id)
        self._pool.shutdown(wait=False, cancel_futures=True)
        self.stop_http()
        log.info("worker %s stopped", self.id)

    # ------------------------------------------------------------------ health / metrics
    def healthy(self) -> bool:
        return time.monotonic() - self.last_tick < max(30.0, self.s.worker_poll_s * 5) and not self.stopping.is_set()

    def serve_http(self, port: int | None = None, host: str = "0.0.0.0") -> int:
        worker = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path.startswith("/healthz"):
                    ok = worker.healthy()
                    body = (b'{"ok": true}' if ok else b'{"ok": false}') + b"\n"
                    self._send(200 if ok else 503, body, "application/json")
                elif self.path.startswith("/metrics"):
                    from prometheus_client import CONTENT_TYPE_LATEST

                    self._send(200, metrics.render(), CONTENT_TYPE_LATEST)
                else:
                    self._send(404, b"not found\n", "text/plain")

            def _send(self, code: int, body: bytes, ctype: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a: Any) -> None:
                return None

        self._http = ThreadingHTTPServer((host, self.s.worker_metrics_port if port is None else port), H)
        threading.Thread(target=self._http.serve_forever, daemon=True, name="worker-http").start()
        return self._http.server_address[1]

    def stop_http(self) -> None:
        if self._http is not None:
            self._http.shutdown()
            self._http.server_close()
            self._http = None
