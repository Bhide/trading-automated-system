from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from niftybot_stage4.collector_adapter import build_market_snapshot
from niftybot_stage4.runtime_worker import FeedHealth, PaperRuntimeWorker


IST = ZoneInfo("Asia/Kolkata")


def test_adapter_builds_only_active_depth_valid_quotes():
    now = datetime(2026, 12, 2, 10, 0, tzinfo=IST)
    receipt = (now.astimezone(timezone.utc) - timedelta(seconds=1)).isoformat()
    token = 777
    ticks = {
        1: {"last_price": 26000, "received_at": receipt},
        2: {"last_price": 26002, "average_traded_price": 26001,
            "received_at": receipt},
        token: {"instrument_token": token, "received_at": receipt,
                "tradingsymbol": "NIFTYCE", "exchange": "NFO",
                "last_price": 100, "volume_traded": 5000,
                "open_interest": 20000,
                "depth_json": '{"buy":[{"price":99.5,"quantity":10}],'
                              '"sell":[{"price":100,"quantity":10}]}'},
        778: {"instrument_token": 778, "received_at": receipt,
              "depth_json": None},
    }
    metadata = {
        token: {"tradingsymbol": "NIFTYCE", "exchange": "NFO",
                "expiry": date(2026, 12, 10),
                "strike": 26000, "instrument_type": "CE", "lot_size": 50,
                "tick_size": .05},
        778: {"tradingsymbol": "BAD", "expiry": date(2026, 12, 10),
              "strike": 26000, "instrument_type": "CE", "lot_size": 50,
              "tick_size": .05},
    }
    snapshot = build_market_snapshot(
        market_ticks=ticks, token_map=metadata,
        active_option_tokens={token}, candles=[], spot_token=1,
        future_token=2, now=now,
    )
    assert snapshot.spot_price == 26000
    assert snapshot.future_vwap == 26001  # average traded price proxy
    assert len(snapshot.option_quotes) == 1
    assert snapshot.option_quotes[0].bid == 99.5
    assert snapshot.option_quotes[0].oi_change is None
    assert snapshot.news_risk == "unknown"
    assert snapshot.ema9 is None and snapshot.opening_range_high is None


def test_adapter_rejects_stale_future_and_malformed_depth():
    now = datetime(2026, 12, 2, 10, 0, tzinfo=IST)
    stale = (now.astimezone(timezone.utc) - timedelta(seconds=20)).isoformat()
    future = (now.astimezone(timezone.utc) + timedelta(seconds=30)).isoformat()
    token = 7
    snapshot = build_market_snapshot(
        market_ticks={1: {"last_price": 26000, "received_at": stale},
                      2: {"last_price": 26000, "received_at": future},
                      token: {"instrument_token": token, "received_at": stale,
                              "depth_json": '{"buy":[],"sell":[]}'}},
        token_map={token: {"tradingsymbol": "X", "expiry": date(2026, 12, 10),
                           "strike": 26000, "instrument_type": "PE",
                           "lot_size": 50, "tick_size": .05}},
        active_option_tokens={token}, candles=[], spot_token=1,
        future_token=2, now=now,
    )
    assert snapshot.spot_age_seconds == 20
    assert snapshot.future_age_seconds is None
    assert snapshot.option_quotes == ()


def test_feed_health_fails_closed_until_connected_and_recent_tick():
    health = FeedHealth()
    health.tick(100)
    assert not health.is_healthy(now=101)
    health.connected()
    assert health.is_healthy(now=101)
    health.set_subscription_health(False, "subscription failed")
    assert not health.is_healthy(now=101)
    health.set_subscription_health(True)
    health.disconnected("reconnect")
    assert not health.is_healthy(now=101)


def test_worker_shutdown_and_exception_limit():
    class BrokenRuntime:
        def process_snapshot(self, snapshot, *, feed_connected):
            raise RuntimeError("test failure")

    health = FeedHealth()
    worker = PaperRuntimeWorker(
        BrokenRuntime(), lambda: object(), health, poll_interval=.005,
        max_consecutive_errors=1,
    )
    worker.start()
    worker.thread.join(timeout=1)
    assert not worker.thread.is_alive()
    assert "error limit" in health.snapshot().reason
    assert worker.stop(timeout=1)
