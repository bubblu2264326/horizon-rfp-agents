"""Retries with jittered exponential backoff, per-endpoint circuit breakers, error classification.

* Backoff uses "full jitter" (sleep = uniform(0, min(cap, base * 2**attempt))), which AWS showed spreads
  retry storms best (Brooker, "Exponential Backoff and Jitter", AWS Architecture Blog). A `Retry-After`
  hint from the provider overrides the computed delay when it is longer.
* The circuit breaker is the classic closed -> open -> half-open machine (Nygard, *Release It!*;
  Fowler, "CircuitBreaker"). It mirrors LiteLLM's deployment cooldown (`allowed_fails`,
  `cooldown_time`): after `failure_threshold` consecutive transient failures an endpoint is skipped for
  `cooldown_s`, then one trial call is let through.
* Only transient failures (timeouts, connection errors, 408/409/425/429/5xx) are retried or count
  against the breaker; a 400/401/403 is a configuration error and fails fast.
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

TRANSIENT_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524, 529})
_TRANSIENT_WORDS = (
    "timeout",
    "timed out",
    "connection",
    "overloaded",
    "high server load",
    "temporarily unavailable",
    "rate limit",
)


class ProviderError(RuntimeError):
    """A provider call failed. `transient` decides whether it is retried / counted by the breaker."""

    def __init__(
        self, msg: str, *, status: int | None = None, transient: bool | None = None, retry_after: float | None = None
    ):
        super().__init__(msg)
        self.status = status
        self.retry_after = retry_after
        self.transient = is_transient_status(status, msg) if transient is None else transient


class CircuitOpen(ProviderError):
    def __init__(self, endpoint: str, until: float):
        super().__init__(
            f"circuit open for {endpoint} for another {max(until - time.monotonic(), 0):.0f}s", transient=True
        )
        self.endpoint = endpoint


def is_transient_status(status: int | None, msg: str = "") -> bool:
    if status is not None:
        return status in TRANSIENT_STATUS
    low = msg.lower()
    return any(w in low for w in _TRANSIENT_WORDS) or any(
        f" {c}" in f" {low}" for c in ("429", "500", "502", "503", "504")
    )


def is_transient(exc: BaseException) -> bool:
    if isinstance(exc, ProviderError):
        return exc.transient
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status in TRANSIENT_STATUS
    name = type(exc).__name__.lower()
    if "timeout" in name or "connect" in name:
        return True
    return is_transient_status(None, str(exc))


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_s: float = 1.0
    cap_s: float = 20.0

    def delay(self, attempt: int, rng: random.Random | None = None, retry_after: float | None = None) -> float:
        """Full-jitter delay before retry number `attempt` (0-based)."""
        r = rng or random
        d = r.uniform(0, min(self.cap_s, self.base_s * (2**attempt)))
        if retry_after:
            d = max(d, min(retry_after, self.cap_s))
        return d


State = Literal["closed", "open", "half_open"]


@dataclass
class CircuitBreaker:
    name: str
    failure_threshold: int = 3
    cooldown_s: float = 30.0
    clock: Callable[[], float] = time.monotonic
    state: State = "closed"
    failures: int = 0
    opened_at: float = 0.0
    _trial_in_flight: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def allow(self) -> bool:
        with self._lock:
            if self.state == "closed":
                return True
            if self.state == "open" and self.clock() - self.opened_at >= self.cooldown_s:
                self.state = "half_open"
                self._trial_in_flight = False
            if self.state == "half_open" and not self._trial_in_flight:
                self._trial_in_flight = True
                return True
            return False

    def record_success(self) -> None:
        with self._lock:
            self.state, self.failures, self._trial_in_flight = "closed", 0, False

    def record_failure(self) -> None:
        with self._lock:
            self.failures += 1
            if self.state == "half_open" or self.failures >= self.failure_threshold:
                self.state, self.opened_at, self._trial_in_flight = "open", self.clock(), False

    @property
    def open_until(self) -> float:
        return self.opened_at + self.cooldown_s


class BreakerRegistry:
    """Process-wide breakers, keyed by endpoint id, so concurrent runs share provider health."""

    def __init__(
        self, failure_threshold: int = 3, cooldown_s: float = 30.0, clock: Callable[[], float] = time.monotonic
    ):
        self.failure_threshold, self.cooldown_s, self.clock = failure_threshold, cooldown_s, clock
        self._b: dict[str, CircuitBreaker] = {}
        self._lock = threading.Lock()

    def get(self, name: str) -> CircuitBreaker:
        with self._lock:
            if name not in self._b:
                self._b[name] = CircuitBreaker(name, self.failure_threshold, self.cooldown_s, self.clock)
            return self._b[name]

    def snapshot(self) -> dict[str, dict[str, object]]:
        with self._lock:
            return {k: {"state": b.state, "failures": b.failures} for k, b in self._b.items()}


def call_with_retry[T](
    fn: Callable[[], T],
    policy: RetryPolicy,
    breaker: CircuitBreaker | None = None,
    sleep: Callable[[float], None] = time.sleep,
    rng: random.Random | None = None,
    on_retry: Callable[[int, BaseException, float], None] | None = None,
) -> T:
    """Run `fn` with retries on transient errors, gated by `breaker`. Raises the last error."""
    last: BaseException | None = None
    for attempt in range(policy.max_attempts):
        if breaker is not None and not breaker.allow():
            raise CircuitOpen(breaker.name, breaker.open_until)
        try:
            out = fn()
        except Exception as e:
            last = e
            transient = is_transient(e)
            if breaker is not None:
                if transient:
                    breaker.record_failure()
                else:
                    breaker.record_success()  # the endpoint answered; the request was bad
            if not transient or attempt == policy.max_attempts - 1:
                raise
            d = policy.delay(attempt, rng, getattr(e, "retry_after", None))
            if on_retry:
                on_retry(attempt, e, d)
            sleep(d)
            continue
        if breaker is not None:
            breaker.record_success()
        return out
    raise last or RuntimeError("unreachable")  # pragma: no cover
