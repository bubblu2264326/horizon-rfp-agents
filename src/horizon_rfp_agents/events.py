"""Run events: one ordered, append-only stream per run.

Every node transition, gate result, slide and model call is published as a small JSON event. The same
stream feeds three consumers: the console (CLI), `events.jsonl` in the run folder (audit + replay of the
UI timeline), and any number of live subscribers (the web UI over Server-Sent Events).

Subscribers read by sequence number, so a browser that reconnects with `Last-Event-ID` resumes exactly
where it left off instead of missing or duplicating events.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any


class EventBus:
    def __init__(self, sink: Path | None = None, echo: bool = True):
        self._events: list[dict[str, Any]] = []
        self._cond = threading.Condition()
        self._closed = False
        self._sink = sink
        self._echo = echo
        if sink:
            sink.parent.mkdir(parents=True, exist_ok=True)
            sink.write_text("")

    # ------------------------------------------------------------------ publish
    def emit(self, type: str, node: str | None = None, msg: str | None = None, **data: Any) -> dict[str, Any]:
        with self._cond:
            ev = {
                "seq": len(self._events),
                "ts": round(time.time(), 3),
                "type": type,
                "node": node,
                "msg": msg,
                "data": data,
            }
            self._events.append(ev)
            if self._sink:
                with self._sink.open("a") as f:
                    f.write(json.dumps(ev, default=str) + "\n")
            self._cond.notify_all()
        if self._echo and msg:
            print(f"[{node or type}] {msg}", flush=True)
        return ev

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    # ------------------------------------------------------------------ consume
    @property
    def events(self) -> list[dict[str, Any]]:
        with self._cond:
            return list(self._events)

    @property
    def closed(self) -> bool:
        return self._closed

    def follow(self, after: int = -1, heartbeat_s: float = 15.0) -> Iterator[dict[str, Any] | None]:
        """Yield events with seq > `after` as they arrive; yields None as a keep-alive tick."""
        nxt = after + 1
        while True:
            with self._cond:
                if nxt >= len(self._events) and not self._closed:
                    self._cond.wait(timeout=heartbeat_s)
                batch = self._events[nxt:]
                done = self._closed and nxt + len(batch) >= len(self._events)
            if not batch:
                if done:
                    return
                yield None
                continue
            yield from batch
            nxt += len(batch)
            if done:
                return
