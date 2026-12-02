"""Controlled paper-runtime worker and explicit market-feed health state."""
from __future__ import annotations

from dataclasses import dataclass
import logging
import threading
import time
from typing import Callable

from niftybot_stage3.models import MarketSnapshot
from .paper_runtime import PaperRuntime, RuntimeCycleResult


@dataclass(frozen=True)
class FeedHealthSnapshot:
    connected: bool
    subscription_healthy: bool
    last_tick_monotonic: float | None
    reason: str | None


class FeedHealth:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._connected = False
        self._subscription_healthy = False
        self._last_tick: float | None = None
        self._reason: str | None = "not connected"

    def connected(self, subscription_healthy: bool = True) -> None:
        with self._lock:
            self._connected = bool(subscription_healthy)
            self._subscription_healthy = bool(subscription_healthy)
            self._reason = None if subscription_healthy else "subscription setup unhealthy"

    def disconnected(self, reason: str) -> None:
        with self._lock:
            self._connected = False
            self._reason = str(reason)

    def set_subscription_health(self, healthy: bool, reason: str | None = None) -> None:
        with self._lock:
            self._subscription_healthy = bool(healthy)
            if not healthy:
                self._reason = str(reason or "subscription state unhealthy")

    def tick(self, monotonic_time: float | None = None) -> None:
        with self._lock:
            self._last_tick = time.monotonic() if monotonic_time is None else monotonic_time

    def snapshot(self) -> FeedHealthSnapshot:
        with self._lock:
            return FeedHealthSnapshot(self._connected, self._subscription_healthy, self._last_tick, self._reason)

    def is_healthy(self, *, now: float | None = None, max_tick_age: float = 10.0) -> bool:
        state = self.snapshot()
        current = time.monotonic() if now is None else now
        return (state.connected and state.subscription_healthy and state.last_tick_monotonic is not None
                and 0 <= current - state.last_tick_monotonic <= max_tick_age)


class PaperRuntimeWorker:
    """One worker instance processes snapshots outside websocket callbacks."""
    def __init__(self, runtime: PaperRuntime, snapshot_factory: Callable[[], MarketSnapshot],
                 feed_health: FeedHealth, *, poll_interval: float = 1.0,
                 max_tick_age: float = 10.0, logger: logging.Logger | None = None,
                 on_result: Callable[[RuntimeCycleResult], None] | None = None,
                 max_consecutive_errors: int = 3,
                 before_cycle: Callable[[], None] | None = None,
                 on_snapshot: Callable[[MarketSnapshot, bool], None] | None = None) -> None:
        if poll_interval <= 0 or max_tick_age <= 0 or max_consecutive_errors <= 0:
            raise ValueError("worker intervals and error limit must be positive")
        self.runtime, self.snapshot_factory, self.feed_health = runtime, snapshot_factory, feed_health
        self.poll_interval, self.max_tick_age = poll_interval, max_tick_age
        self.log = logger or logging.getLogger("niftybot.stage4.runtime_worker")
        self.on_result = on_result
        self.before_cycle = before_cycle
        self.on_snapshot = on_snapshot
        self.max_consecutive_errors = max_consecutive_errors
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._errors = 0

    def start(self) -> None:
        with self._lock:
            if self.thread is not None and self.thread.is_alive():
                return
            self.stop_event.clear()
            self.thread = threading.Thread(target=self._run, name="paper-runtime-worker", daemon=False)
            self.thread.start()

    def stop(self, timeout: float = 10.0) -> bool:
        self.stop_event.set()
        thread = self.thread
        if thread is None:
            return True
        thread.join(timeout=max(0.0, timeout))
        return not thread.is_alive()

    def _run(self) -> None:
        while not self.stop_event.is_set():
            try:
                if self.before_cycle:
                    self.before_cycle()
                snapshot = self.snapshot_factory()
                healthy = self.feed_health.is_healthy(max_tick_age=self.max_tick_age)
                result = self.runtime.process_snapshot(snapshot, feed_connected=healthy)
                if self.on_snapshot:
                    self.on_snapshot(snapshot, healthy)
                self._errors = 0
                if self.on_result:
                    self.on_result(result)
            except Exception:
                self._errors += 1
                self.log.exception("Paper runtime worker cycle failed (%s/%s)", self._errors, self.max_consecutive_errors)
                if self._errors >= self.max_consecutive_errors:
                    self.feed_health.disconnected("runtime worker exceeded consecutive error limit")
                    self.stop_event.set()
            self.stop_event.wait(self.poll_interval)
