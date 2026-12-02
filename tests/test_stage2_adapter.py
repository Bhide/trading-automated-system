import sys
import types
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from niftybot_stage3.engine import evaluate
from niftybot_stage3.models import RiskState
from niftybot_stage3.stage2_adapter import snapshot_from_stage2

IST = ZoneInfo("Asia/Kolkata")
SESSION = date(2026, 11, 26)


def test_stage2_adapter_maps_fresh_quotes_indicators_and_dynamic_lot_size(monkeypatch):
    fake_mod = types.ModuleType("niftybot_stage2.scanner")
    fake_mod.IST = IST
    fake_mod.now_ist = lambda: datetime(2026, 11, 26, 10, 15, tzinfo=IST)
    fake_mod.ema = lambda values, period: 25310.0 if period == 9 else 25295.0
    fake_mod.rsi = lambda values, period: 58.0
    fake_mod.atr = lambda highs, lows, closes, period: 38.0
    fake_mod.vwap = lambda bars: 25330.0
    fake_mod.opening_range = lambda bars, session: (25305.0, 25260.0)
    fake_mod.implied_vol = lambda *args: 0.20
    package = types.ModuleType("niftybot_stage2")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "niftybot_stage2", package)
    monkeypatch.setitem(sys.modules, "niftybot_stage2.scanner", fake_mod)

    spot = {"instrument_token": 1, "tradingsymbol": "NIFTY 50"}
    future = {"instrument_token": 2, "tradingsymbol": "NIFTY27DECFUT"}
    option = {
        "instrument_token": 3, "tradingsymbol": "NIFTY27DECC25300",
        "strike": 25300.0, "instrument_type": "CE", "expiry": SESSION + timedelta(days=7),
        "lot_size": 65, "tick_size": 0.05,
    }

    class FakeStore:
        def baseline(self, session_date, token, oi):
            return 45000

    class FakeScanner:
        universe = (spot, future, SESSION + timedelta(days=7), 25300, [option], [], [spot, future, option])
        cfg = types.SimpleNamespace(rate=0.065)
        store = FakeStore()
        bars = {1: [], 2: []}

        def _state(self, row):
            token = row["instrument_token"]
            if token == 1:
                return {"last_price": 25320}
            if token == 2:
                return {"last_price": 25345}
            return {"last_price": 9.95, "volume": 6500, "oi": 52000,
                    "bid": 9.95, "ask": 10.00}

        def _age(self, row):
            return 1.0

    stamp = datetime(2026, 11, 26, 10, 15, tzinfo=IST)
    snapshot = snapshot_from_stage2(FakeScanner(), as_of=stamp)
    assert snapshot.spot_price == 25320
    assert snapshot.future_price == 25345
    assert snapshot.local_pcr == 0.0  # no PE strikes in this small fake universe
    assert snapshot.option_quotes[0].lot_size == 65
    assert snapshot.option_quotes[0].oi_change == 7000
    decision = evaluate(snapshot, RiskState(session_date=SESSION, available_capital=10000))
    assert decision.status == "PAPER_READY_NOT_EXECUTED"
