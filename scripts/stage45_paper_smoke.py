"""Synthetic Stage 4.5 smoke run using a temporary paper database only.

This script imports no collector/Kite code, reads no credentials, and makes no
network calls. It exercises collector data conversion through the worker and
the existing paper runtime/engine using deterministic in-memory market data.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import queue
import sys
import tempfile
import threading
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from niftybot_stage4.candles import Candle
from niftybot_stage4.collector_adapter import build_market_snapshot
from niftybot_stage4.database import PaperDatabase
from niftybot_stage4.paper_engine import PaperConfig, PaperEngine
from niftybot_stage4.paper_runtime import PaperRuntime
from niftybot_stage4.runtime_worker import FeedHealth, PaperRuntimeWorker


IST = ZoneInfo("Asia/Kolkata")
SPOT_TOKEN = 256265
FUTURE_TOKEN = 900001
OPTION_TOKEN = 900002


def synthetic_snapshot():
    """Create valid, synthetic current-session data with a directional setup."""
    now = datetime.now(IST).replace(hour=10, minute=15, second=0, microsecond=0)
    session = now.date()
    receipt = now.astimezone(timezone.utc).isoformat()

    candles: list[Candle] = []
    prior = 25240.0
    for minute in range(15):
        close = 25240.0 + minute * 0.2
        candles.append(Candle(
            datetime.combine(session, time(9, 15), tzinfo=IST) + timedelta(minutes=minute),
            prior, max(prior, close) + 1.0, min(prior, close) - 1.0, close,
        ))
        prior = close

    increments = (5, -2, 5, -3, 4, -1, 5, -2, 4, -3)
    for offset in range(20):
        close = prior + increments[offset % len(increments)]
        stamp = datetime.combine(session, time(9, 30), tzinfo=IST) + timedelta(minutes=offset)
        candles.append(Candle(stamp, prior, max(prior, close) + 1.0,
                              min(prior, close) - 1.0, close))
        prior = close

    market_ticks = {
        SPOT_TOKEN: {
            "instrument_token": SPOT_TOKEN, "last_price": 25320.0,
            "received_at": receipt, "tradingsymbol": "NIFTY 50", "exchange": "NSE",
        },
        FUTURE_TOKEN: {
            "instrument_token": FUTURE_TOKEN, "last_price": 25340.0,
            "average_traded_price": 25330.0, "received_at": receipt,
            "tradingsymbol": "NIFTY-FUT", "exchange": "NFO",
        },
        OPTION_TOKEN: {
            "instrument_token": OPTION_TOKEN, "last_price": 10.0,
            "volume_traded": 6500, "open_interest": 52000,
            "received_at": receipt, "tradingsymbol": "NIFTY-SYNTH-CE",
            "exchange": "NFO",
            "depth_json": '{"buy":[{"price":9.95,"quantity":100}],'
                          '"sell":[{"price":10.0,"quantity":100}]}',
        },
    }
    token_map = {
        OPTION_TOKEN: {
            "tradingsymbol": "NIFTY-SYNTH-CE", "exchange": "NFO",
            "expiry": session + timedelta(days=7), "strike": 25300.0,
            "instrument_type": "CE", "lot_size": 65, "tick_size": 0.05,
        },
    }
    return build_market_snapshot(
        market_ticks=market_ticks,
        token_map=token_map,
        active_option_tokens={OPTION_TOKEN},
        candles=candles,
        spot_token=SPOT_TOKEN,
        future_token=FUTURE_TOKEN,
        now=now,
    )


def main() -> int:
    snapshot = synthetic_snapshot()
    feed = FeedHealth()
    feed.connected()
    feed.tick()
    results: queue.Queue = queue.Queue()
    opened = threading.Event()

    with tempfile.TemporaryDirectory(prefix="niftybot-stage45-smoke-") as temp_dir:
        database = PaperDatabase(Path(temp_dir) / "paper-smoke.sqlite3")
        engine = PaperEngine(database, PaperConfig())
        runtime = PaperRuntime(database, engine)

        def on_result(result):
            results.put(result)
            if result.status == "PAPER_ENTRY_OPENED":
                opened.set()

        worker = PaperRuntimeWorker(
            runtime,
            lambda: snapshot,
            feed,
            poll_interval=0.05,
            on_result=on_result,
        )
        worker.start()
        try:
            if not opened.wait(timeout=5):
                last = None
                while not results.empty():
                    last = results.get_nowait()
                raise RuntimeError(
                    f"Synthetic paper entry was not confirmed; last result: {last}"
                )
        finally:
            if not worker.stop(timeout=5):
                raise RuntimeError("Paper runtime worker did not stop cleanly")

        position = database.get_open_position()
        daily = database.get_daily_stats(snapshot.session_date)
        if position is None or daily["entries"] != 1:
            raise RuntimeError("Temporary database does not show exactly one paper entry")
        print(f"PASS: {snapshot.option_quotes[0].symbol} paper position recorded once")
        print(f"PASS: worker stopped; temporary database used under {temp_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
