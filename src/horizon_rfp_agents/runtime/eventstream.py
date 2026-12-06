"""Durable run events and cross-replica fan-out.

Write path (worker): `PersistentEventBus.emit` assigns the next sequence number, stores the event (the store
is the source of truth and rejects a duplicate (run_id, seq), which fences off a zombie worker), then
publishes a wake-up through the fan-out.

Read path (any API replica): `follow()` reads the store from the client's `Last-Event-ID`, then blocks on
the fan-out until something new arrives, re-reading the store each time. Because the store is
authoritative, a lost or trimmed fan-out message only delays delivery; it never drops or reorders events.

Fan-outs:
* `LocalFanout`   - condition variable; API and runs share one process (inline queue, dev).
* `RedisFanout`   - Redis Streams. One stream per run, entry id `0-<seq+1>`, so `XREAD` from the client's
                    position returns exactly the newer events. Works across any number of API replicas.
* `PollingFanout` - no Redis: re-check the database every `HORIZON_EVENT_POLL_S` seconds.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any, Protocol

from ..events import EventBus
from .store import TERMINAL, RunStore

log = logging.getLogger("horizon.events")

Listener = Callable[[dict[str, Any]], None]


class Fanout(Protocol):
    kind: str

    def publish(self, run_id: str, ev: dict[str, Any]) -> None: ...
    def wait(self, run_id: str, after: int, timeout: float) -> bool: ...
    def ping(self) -> None: ...


class LocalFanout:
    kind = "local"

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._last: dict[str, int] = {}

    def publish(self, run_id: str, ev: dict[str, Any]) -> None:
        with self._cond:
            self._last[run_id] = max(self._last.get(run_id, -1), ev["seq"])
            self._cond.notify_all()

    def wait(self, run_id: str, after: int, timeout: float) -> bool:
        with self._cond:
            return self._cond.wait_for(lambda: self._last.get(run_id, -1) > after, timeout=timeout)

    def ping(self) -> None:
        return None


class PollingFanout:
    kind = "poll"

    def __init__(self, interval_s: float = 0.5):
        self.interval_s = interval_s

    def publish(self, run_id: str, ev: dict[str, Any]) -> None:
        return None

    def wait(self, run_id: str, after: int, timeout: float) -> bool:
        time.sleep(min(self.interval_s, timeout))
        return True  # "maybe": the follower re-reads the store

    def ping(self) -> None:
        return None


class RedisFanout:
    kind = "redis"

    def __init__(self, url: str | None = None, client: Any = None, ttl_s: int = 24 * 3600, maxlen: int = 20_000):
        if client is None:
            import redis

            client = redis.Redis.from_url(url, socket_timeout=30, health_check_interval=30)
        self.r = client
        self.ttl_s = ttl_s
        self.maxlen = maxlen

    @staticmethod
    def key(run_id: str) -> str:
        return f"horizon:run:{run_id}:events"

    def publish(self, run_id: str, ev: dict[str, Any]) -> None:
        k = self.key(run_id)
        try:
            pipe = self.r.pipeline()
            pipe.xadd(k, {"ev": json.dumps(ev, default=str)}, id=f"0-{ev['seq'] + 1}", maxlen=self.maxlen)
            pipe.expire(k, self.ttl_s)
            pipe.execute()
        except Exception as e:  # the store already has the event; readers fall back to it
            log.warning("redis publish failed for %s seq %s: %s", run_id, ev.get("seq"), e)

    def wait(self, run_id: str, after: int, timeout: float) -> bool:
        try:
            got = self.r.xread({self.key(run_id): f"0-{after + 1}"}, count=1, block=max(1, int(timeout * 1000)))
            return bool(got)
        except Exception as e:
            log.warning("redis xread failed for %s: %s", run_id, e)
            time.sleep(min(1.0, timeout))
            return True

    def ping(self) -> None:
        self.r.ping()


class PersistentEventBus(EventBus):
    """An `EventBus` whose stream lives in the run store, continues across worker restarts and fans out.

    It is a drop-in for the in-memory bus the pipeline already uses (same `emit` / `events` / `close`).
    `before_emit` hooks run first and may raise (cancellation is checked there at node boundaries).
    """

    def __init__(
        self,
        run_id: str,
        store: RunStore,
        fanout: Fanout,
        listeners: list[Listener] | None = None,
        before_emit: list[Callable[[str, str | None], None]] | None = None,
        echo: bool = False,
    ):
        super().__init__(sink=None, echo=echo)
        self.run_id = run_id
        self.store = store
        self.fanout = fanout
        self.listeners = list(listeners or [])
        self.before_emit = list(before_emit or [])
        self._events = store.events(run_id)  # resume: keep numbering after the last stored event
        self.resumed_from = len(self._events)

    def emit(self, type: str, node: str | None = None, msg: str | None = None, **data: Any) -> dict[str, Any]:
        for hook in self.before_emit:
            hook(type, node)
        with self._cond:
            ev = {
                "seq": self._events[-1]["seq"] + 1 if self._events else 0,
                "ts": round(time.time(), 3),
                "type": type,
                "node": node,
                "msg": msg,
                "data": json.loads(json.dumps(data, default=str)),
            }
            self.store.append_event(self.run_id, ev)  # raises EventConflict if another worker owns the run
            self._events.append(ev)
            self._cond.notify_all()
        self.fanout.publish(self.run_id, ev)
        for fn in self.listeners:
            try:
                fn(ev)
            except Exception:  # observability must never break a run
                log.exception("event listener failed")
        if self._echo and msg:
            print(f"[{node or type}] {msg}", flush=True)
        return ev


def append_event(
    store: RunStore, fanout: Fanout, run_id: str, type: str, msg: str | None = None, **data: Any
) -> dict[str, Any]:
    """Emit one event for a run nobody is executing (cancelled while queued, dead-lettered...)."""
    evs = store.events(run_id)
    ev = {
        "seq": evs[-1]["seq"] + 1 if evs else 0,
        "ts": round(time.time(), 3),
        "type": type,
        "node": None,
        "msg": msg,
        "data": json.loads(json.dumps(data, default=str)),
    }
    store.append_event(run_id, ev)
    fanout.publish(run_id, ev)
    return ev


def follow(
    store: RunStore,
    fanout: Fanout,
    run_id: str,
    after: int = -1,
    heartbeat_s: float = 10.0,
    stop: threading.Event | None = None,
) -> Iterator[dict[str, Any] | None]:
    """Yield events with seq > `after` until the run ends; yields None as a keep-alive tick."""
    nxt = after + 1
    last_out = time.monotonic()
    while not (stop and stop.is_set()):
        for ev in store.events(run_id, nxt - 1):
            yield ev
            last_out = time.monotonic()
            nxt = ev["seq"] + 1
            if ev["type"] == "run_end":
                return
        rec = store.get_run(run_id)
        if rec is None or rec.get("status") in TERMINAL:
            for ev in store.events(run_id, nxt - 1):  # anything written between the two reads
                yield ev
            return
        remaining = heartbeat_s - (time.monotonic() - last_out)
        if remaining <= 0:
            yield None
            last_out = time.monotonic()
            continue
        fanout.wait(run_id, nxt - 1, remaining)
