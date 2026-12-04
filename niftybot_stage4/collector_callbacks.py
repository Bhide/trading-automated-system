"""Small, testable websocket callback wiring for the read-only collector."""
from __future__ import annotations

import logging
from typing import Callable, Iterable

from .runtime_worker import FeedHealth


class CollectorFeedCallbacks:
    """Install connection callbacks without importing the collector script.

    Subscription setup is considered healthy only after subscribe and both
    mode calls return successfully. Tick processing remains caller supplied.
    """

    def __init__(self, ticker, *, spot_token: int, future_token: int,
                 option_tokens: Callable[[], Iterable[int]],
                 feed_health: FeedHealth,
                 on_subscription_ready: Callable[[], None],
                 on_subscription_failure: Callable[[str], None],
                 log_event: Callable[[str, object], None],
                 stop_reactor_on_close: bool = False,
                 logger: logging.Logger | None = None) -> None:
        self.ticker = ticker
        self.spot_token = spot_token
        self.future_token = future_token
        self.option_tokens = option_tokens
        self.feed_health = feed_health
        self.on_subscription_ready = on_subscription_ready
        self.on_subscription_failure = on_subscription_failure
        self.log_event = log_event
        self.stop_reactor_on_close = stop_reactor_on_close
        self.log = logger or logging.getLogger("niftybot.stage4.collector_callbacks")

    def install(self, on_ticks: Callable) -> None:
        self.ticker.on_connect = self.on_connect
        self.ticker.on_ticks = on_ticks
        self.ticker.on_error = self.on_error
        self.ticker.on_close = self.on_close
        self.ticker.on_reconnect = self.on_reconnect
        self.ticker.on_noreconnect = self.on_noreconnect

    def on_connect(self, ws, response) -> None:
        self.feed_health.disconnected("subscription setup in progress")
        try:
            options = sorted(set(self.option_tokens()))
            ws.subscribe([self.spot_token, self.future_token] + options)
            ws.set_mode(ws.MODE_QUOTE, [self.spot_token, self.future_token])
            ws.set_mode(ws.MODE_FULL, options)
        except Exception as exc:
            reason = f"initial subscription/mode setup failed: {exc}"
            self.on_subscription_failure(reason)
            self.log.exception("Initial websocket subscription setup failed")
            return
        self.on_subscription_ready()
        self.feed_health.set_subscription_health(True)
        self.feed_health.connected(True)
        # Start the worker only after the websocket has subscribed and set
        # modes successfully; its pre-cycle hook may refresh subscriptions.
        worker = getattr(self, "runtime_worker", None)
        if worker is not None:
            worker.start()
        self.log.info("WebSocket connected and subscriptions configured")
        self.log_event("CONNECTED", f"Subscribed to {2 + len(options)} instruments")

    def on_error(self, ws, code, reason) -> None:
        self.log.error("WebSocket error %s: %s", code, reason)
        self.feed_health.disconnected(f"websocket error {code}: {reason}")
        self.log_event("ERROR", f"{code}: {reason}")

    def on_close(self, ws, code, reason) -> None:
        self.log.warning("WebSocket closed: %s %s", code, reason)
        self.feed_health.disconnected(f"websocket closed {code}: {reason}")
        self.log_event("CLOSED", f"{code}: {reason}")
        if self.stop_reactor_on_close:
            # KiteTicker documents stop() from on_close as the way to prevent
            # another reconnect and terminate its Twisted reactor.
            self.ticker.stop()

    def on_reconnect(self, ws, attempts) -> None:
        self.log.warning("Reconnect attempt: %s", attempts)
        self.feed_health.disconnected(f"reconnect attempt {attempts}")
        self.log_event("RECONNECT", attempts)

    def on_noreconnect(self, ws) -> None:
        self.log.error("Maximum reconnect attempts exhausted")
        self.feed_health.disconnected("maximum reconnect attempts exhausted")
        self.log_event("NO_RECONNECT", "Maximum retries exhausted")
