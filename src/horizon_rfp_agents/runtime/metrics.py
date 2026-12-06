"""Prometheus metrics.

Counters/histograms are updated from the run event stream in whichever process executes runs (worker, or
the API in inline mode). Gauges that describe shared state (runs by status, queue depth) are computed at
scrape time from the store/queue, so every API replica reports the same numbers.

Gate pass rate = sum(rate(horizon_gate_results_total{result="passed"})) / sum(rate(horizon_gate_results_total)).
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from prometheus_client import REGISTRY, CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily

log = logging.getLogger("horizon.metrics")

RUN_DURATION = Histogram(
    "horizon_run_duration_seconds",
    "Wall-clock time from first start to a terminal state, per run",
    ["status"],
    buckets=(5, 15, 30, 60, 120, 300, 600, 900, 1800, 3600),
)
RUNS_FINISHED = Counter("horizon_runs_finished_total", "Runs that reached a terminal state", ["status"])
RUN_RETRIES = Counter("horizon_run_retries_total", "Run attempts that failed and were re-queued")
LLM_CALLS = Counter("horizon_llm_calls_total", "Model calls", ["provider", "model", "agent", "cache_hit", "ok"])
LLM_TOKENS = Counter(
    "horizon_llm_tokens_total", "Model tokens on live (non-cached) calls", ["provider", "model", "direction"]
)
LLM_COST = Counter("horizon_llm_cost_usd_total", "Model spend in USD actually paid", ["provider", "model", "agent"])
LLM_LIST_COST = Counter(
    "horizon_llm_list_cost_usd_total", "Model spend at list price (free tiers included)", ["provider", "model"]
)
GATE_RESULTS = Counter("horizon_gate_results_total", "Quality gate evaluations", ["gate", "result"])
NODE_DURATION = Histogram(
    "horizon_graph_node_duration_seconds",
    "Graph node execution time",
    ["node"],
    buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300),
)


def observe_event(ev: dict[str, Any]) -> None:
    """Bus listener: turn pipeline events into metrics."""
    t, d = ev.get("type"), ev.get("data") or {}
    if t == "llm_call":
        prov, model = str(d.get("provider")), str(d.get("model"))
        hit = bool(d.get("cache_hit"))
        LLM_CALLS.labels(prov, model, str(ev.get("node")), str(hit).lower(), str(bool(d.get("ok", True))).lower()).inc()
        if not hit:
            LLM_TOKENS.labels(prov, model, "input").inc(float(d.get("input_tokens") or 0))
            LLM_TOKENS.labels(prov, model, "output").inc(float(d.get("output_tokens") or 0))
            LLM_COST.labels(prov, model, str(ev.get("node"))).inc(float(d.get("usd") or 0))
            LLM_LIST_COST.labels(prov, model).inc(float(d.get("list_usd") or 0))
    elif t == "node_end" and d.get("duration_s") is not None:
        NODE_DURATION.labels(str(ev.get("node"))).observe(float(d["duration_s"]))
    elif t == "log" and ev.get("node") == "qa" and isinstance(d.get("gates"), list):
        for g in d["gates"]:
            GATE_RESULTS.labels(str(g.get("gate")), "passed" if g.get("passed") else "failed").inc()
    elif t == "run_retry":
        RUN_RETRIES.inc()


def observe_run_end(status: str, duration_s: float | None) -> None:
    RUNS_FINISHED.labels(status).inc()
    if duration_s is not None and duration_s >= 0:
        RUN_DURATION.labels(status).observe(duration_s)


class StateCollector:
    """Scrape-time gauges from the bound runtime (store + queue)."""

    def __init__(self) -> None:
        self.runtime: Any = None

    def collect(self):
        rt = self.runtime
        if rt is None:
            return
        runs = GaugeMetricFamily("horizon_runs", "Runs by status (all tenants)", labels=["status"])
        try:
            counts = rt.store.counts_by_status()
            for s in ("queued", "running", "succeeded", "failed", "cancelled"):
                runs.add_metric([s], counts.get(s, 0))
            yield runs
        except Exception as e:
            log.warning("metrics: store unavailable: %s", e)
        depth = GaugeMetricFamily("horizon_queue_depth", "Jobs waiting or leased", labels=["state"])
        try:
            for s, n in rt.queue.depth().items():
                depth.add_metric([s], n)
            yield depth
        except Exception as e:
            log.warning("metrics: queue unavailable: %s", e)


_collector = StateCollector()
_registered = False
_lock = threading.Lock()


def bind_runtime(rt: Any, registry: CollectorRegistry = REGISTRY) -> None:
    global _registered
    with _lock:
        _collector.runtime = rt
        if not _registered:
            registry.register(_collector)
            _registered = True


def render(registry: CollectorRegistry = REGISTRY) -> bytes:
    return generate_latest(registry)
