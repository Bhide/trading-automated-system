import pytest

from niftybot_stage4.collector_callbacks import CollectorFeedCallbacks
from niftybot_stage4.runtime_worker import FeedHealth


class FakeTicker:
    def __init__(self):
        self.MODE_QUOTE = "quote"
        self.MODE_FULL = "full"
        self.stop_calls = 0

    def stop(self):
        self.stop_calls += 1


class FakeWebSocket:
    MODE_QUOTE = "quote"
    MODE_FULL = "full"

    def __init__(self, fail_on=None):
        self.fail_on = fail_on
        self.calls = []

    def subscribe(self, tokens):
        self.calls.append(("subscribe", tokens))
        if self.fail_on == "subscribe":
            raise RuntimeError("subscribe failed")

    def set_mode(self, mode, tokens):
        self.calls.append(("set_mode", mode, tokens))
        if self.fail_on == mode:
            raise RuntimeError(f"{mode} failed")


def make_callbacks(*, fail_on=None, stop_reactor_on_close=False):
    ticker = FakeTicker()
    health = FeedHealth()
    events, failures, ready, ticks = [], [], [], []
    callbacks = CollectorFeedCallbacks(
        ticker,
        spot_token=1,
        future_token=2,
        option_tokens=lambda: [4, 3, 4],
        feed_health=health,
        on_subscription_ready=lambda: ready.append(True),
        on_subscription_failure=failures.append,
        log_event=lambda *event: events.append(event),
        stop_reactor_on_close=stop_reactor_on_close,
    )
    callbacks.install(lambda ws, batch: ticks.append(batch))
    return ticker, callbacks, health, events, failures, ready, ticks, FakeWebSocket(fail_on)


def test_connect_subscribes_and_sets_modes_before_marking_healthy():
    ticker, _, health, events, failures, ready, ticks, ws = make_callbacks()
    ticker.on_connect(ws, None)
    assert ws.calls == [
        ("subscribe", [1, 2, 3, 4]),
        ("set_mode", "quote", [1, 2]),
        ("set_mode", "full", [3, 4]),
    ]
    assert ready == [True] and failures == []
    assert health.snapshot().connected
    assert events == [("CONNECTED", "Subscribed to 4 instruments")]
    ticker.on_ticks(ws, [{"instrument_token": 1}])
    assert ticks == [[{"instrument_token": 1}]]


@pytest.mark.parametrize("fail_on", ["subscribe", "quote", "full"])
def test_subscription_or_mode_setup_failure_leaves_feed_unhealthy(fail_on):
    ticker, _, health, events, failures, ready, _, ws = make_callbacks(fail_on=fail_on)
    ticker.on_connect(ws, None)
    assert not health.snapshot().connected
    assert not health.snapshot().subscription_healthy
    assert ready == []
    assert len(failures) == 1 and "setup failed" in failures[0]
    assert events == []


def test_disconnect_reconnect_error_and_exhaustion_all_fail_closed():
    ticker, _, health, events, _, _, _, ws = make_callbacks()
    ticker.on_connect(ws, None)
    assert health.snapshot().connected
    ticker.on_reconnect(ws, 1)
    assert not health.snapshot().connected
    ticker.on_connect(ws, None)
    ticker.on_error(ws, 1006, "lost")
    assert not health.snapshot().connected
    ticker.on_connect(ws, None)
    ticker.on_close(ws, 1000, "closed")
    assert not health.snapshot().connected
    ticker.on_connect(ws, None)
    ticker.on_noreconnect(ws)
    assert not health.snapshot().connected
    assert [event[0] for event in events] == [
        "CONNECTED", "RECONNECT", "CONNECTED", "ERROR", "CONNECTED",
        "CLOSED", "CONNECTED", "NO_RECONNECT",
    ]


def test_bounded_smoke_stops_reactor_from_close_callback():
    ticker, _, health, _, _, _, _, ws = make_callbacks(stop_reactor_on_close=True)
    ticker.on_close(ws, 1000, "bounded smoke stopped")
    assert not health.snapshot().connected
    assert ticker.stop_calls == 1


def test_market_close_can_enable_reactor_stop_for_close_callback():
    ticker, callbacks, health, _, _, _, _, ws = make_callbacks()
    callbacks.stop_reactor_on_close = True
    ticker.on_close(ws, 1000, "market close")
    assert not health.snapshot().connected
    assert ticker.stop_calls == 1
