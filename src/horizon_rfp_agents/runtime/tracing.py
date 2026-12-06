"""OpenTelemetry tracing: a span per run, per graph node and per model call.

Spans are derived from the run event stream (node_start/node_end/llm_call), so the pipeline code needs no
tracing calls of its own. Model-call spans follow the GenAI semantic conventions
(https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-spans/): span name "chat {model}",
gen_ai.operation.name, gen_ai.provider.name, gen_ai.request.model, gen_ai.usage.input_tokens /
output_tokens, gen_ai.agent.name. Those conventions are still "Development" status, so names may move.

The SDK exporter is installed only when OTEL_EXPORTER_OTLP_ENDPOINT is set (standard OTEL_* env vars
configure it); otherwise the API's no-op tracer makes all of this free.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode

log = logging.getLogger("horizon.tracing")
_configured = False
_lock = threading.Lock()

# OTel well-known gen_ai.provider.name values
PROVIDERS = {"deepseek": "deepseek", "gemini": "gcp.gemini", "openai": "openai", "anthropic": "anthropic"}


def setup_tracing(service_name: str, endpoint: str | None) -> bool:
    """Install the OTLP/HTTP exporter if an endpoint is configured. Idempotent."""
    global _configured
    if not endpoint:
        return False
    with _lock:
        if _configured:
            return True
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))  # reads OTEL_EXPORTER_OTLP_* env
        trace.set_tracer_provider(provider)
        _configured = True
        log.info("OpenTelemetry tracing enabled (OTLP endpoint configured)")
        return True


def _ns(t: float) -> int:
    return int(t * 1e9)


class RunTracer:
    """Bus listener that turns one run's events into a span tree."""

    def __init__(self, run_id: str, tenant_id: str, attempt: int = 1, tracer: trace.Tracer | None = None):
        self.tracer = tracer or trace.get_tracer("horizon_rfp_agents")
        self.run_id, self.tenant_id, self.attempt = run_id, tenant_id, attempt
        self.root: Span | None = None
        self.nodes: dict[str, Span] = {}
        self.current: str | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        self.root = self.tracer.start_span(
            "horizon.run",
            attributes={
                "horizon.run_id": self.run_id,
                "horizon.tenant_id": self.tenant_id,
                "horizon.attempt": self.attempt,
            },
        )

    def end(self, status: str, error: str | None = None) -> None:
        with self._lock:
            for span in self.nodes.values():
                span.set_status(Status(StatusCode.ERROR, "run ended while node was open"))
                span.end()
            self.nodes.clear()
            if self.root is not None:
                self.root.set_attribute("horizon.status", status)
                if status != "succeeded":
                    self.root.set_status(Status(StatusCode.ERROR, error or status))
                self.root.end()
                self.root = None

    def _ctx(self, parent: Span | None):
        return trace.set_span_in_context(parent) if parent is not None else None

    def __call__(self, ev: dict[str, Any]) -> None:
        t, node, d = ev.get("type"), ev.get("node"), ev.get("data") or {}
        with self._lock:
            if t == "node_start" and node:
                span = self.tracer.start_span(
                    f"graph.node {node}",
                    context=self._ctx(self.root),
                    start_time=_ns(ev.get("ts") or time.time()),
                    attributes={
                        "horizon.node": node,
                        "horizon.agent": str(d.get("agent")),
                        "horizon.round": int(d.get("round") or 0),
                        "horizon.run_id": self.run_id,
                    },
                )
                self.nodes[node] = span
                self.current = node
            elif t in ("node_end", "node_error") and node in self.nodes:
                span = self.nodes.pop(node)
                if t == "node_error":
                    span.set_status(Status(StatusCode.ERROR, ev.get("msg") or "node error"))
                span.end(end_time=_ns(ev.get("ts") or time.time()))
                if self.current == node:
                    self.current = None
            elif t == "llm_call":
                end = ev.get("ts") or time.time()
                start = end - float(d.get("latency_s") or 0.0)
                parent = self.nodes.get(self.current) if self.current else self.root
                model = str(d.get("model"))
                attrs = {
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": PROVIDERS.get(str(d.get("provider")), str(d.get("provider"))),
                    "gen_ai.request.model": model,
                    "gen_ai.response.model": model,
                    "gen_ai.agent.name": str(node),
                    "gen_ai.usage.input_tokens": int(d.get("input_tokens") or 0),
                    "gen_ai.usage.output_tokens": int(d.get("output_tokens") or 0),
                    "horizon.purpose": str(d.get("purpose")),
                    "horizon.cache_hit": bool(d.get("cache_hit")),
                    "horizon.cost_usd": float(d.get("usd") or 0.0),
                    "horizon.repairs": int(d.get("repairs") or 0),
                    "horizon.fallback": bool(d.get("fallback")),
                }
                span = self.tracer.start_span(
                    f"chat {model}", context=self._ctx(parent), start_time=_ns(start), attributes=attrs
                )
                if not d.get("ok", True):
                    span.set_attribute("error.type", "llm_call_failed")
                    span.set_status(Status(StatusCode.ERROR))
                span.end(end_time=_ns(end))
