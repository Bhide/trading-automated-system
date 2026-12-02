from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from niftybot_stage3.engine import evaluate
from niftybot_stage3.models import EngineConfig, MarketSnapshot, OptionQuote, RiskState
from niftybot_stage4.paper_runtime import PaperRuntime, PaperRuntimeConfig
from niftybot_stage4.database import PaperDatabase
from niftybot_stage4.paper_engine import PaperConfig, PaperEngine

IST = ZoneInfo("Asia/Kolkata")
SESSION = date(2026, 11, 30)


class FakeDatabase:
    def __init__(self):
        self.account = {"cash_balance": 10_000.0}
        self.daily = {"entries": 0, "realised_pnl": 0.0}
        self.open_position = None
        self.events = []

    def get_account(self):
        return dict(self.account)

    def get_daily_stats(self, session_date):
        return dict(self.daily)

    def get_open_position(self):
        return dict(self.open_position) if self.open_position else None

    def record_event(self, event_type, message, details=None):
        self.events.append((event_type, message, details))


class FakePaperEngine:
    def __init__(self, db):
        self.db = db
        self.open_calls = []
        self.close_calls = []

    def open_position(self, decision, quote, session_date, as_of, signal_id):
        self.open_calls.append((decision, quote, session_date, as_of, signal_id))
        self.db.daily["entries"] += 1
        self.db.open_position = {
            "id": 41,
            "symbol": quote.symbol,
            "instrument_token": quote.instrument_token,
            "direction": quote.option_type,
            "quantity": decision.quantity,
            "lot_size": decision.lot_size,
            "entry_price": 10.05,
            "stop_price": decision.indicative_stop_price,
            "status": "OPEN",
            "session_date": session_date.isoformat(),
        }
        return 41

    def close_position(self, quote, as_of, reason):
        self.close_calls.append((quote, as_of, reason))
        self.db.open_position = None
        return -37.25


def make_quote(*, bid=9.95, ask=10.00, age=1.0, token=123, symbol="NIFTY26DEC25300CE"):
    return OptionQuote(
        instrument_token=token,
        symbol=symbol,
        strike=25300.0,
        option_type="CE",
        expiry=SESSION + timedelta(days=7),
        last_price=(bid + ask) / 2,
        bid=bid,
        ask=ask,
        volume=6500,
        oi=52000,
        oi_change=1000,
        estimated_iv=0.20,
        lot_size=65,
        tick_size=0.05,
        age_seconds=age,
    )


def make_snapshot(*, stamp=None, quote=None, spot_age=1.0, future_age=1.0):
    stamp = stamp or datetime(2026, 11, 30, 10, 15, tzinfo=IST)
    quote = quote or make_quote()
    return MarketSnapshot(
        as_of=stamp,
        session_date=stamp.astimezone(IST).date(),
        spot_price=25320.0,
        spot_age_seconds=spot_age,
        future_price=25345.0,
        future_age_seconds=future_age,
        future_vwap=25330.0,
        ema9=25310.0,
        ema21=25295.0,
        rsi14=58.0,
        atr14=38.0,
        opening_range_high=25305.0,
        opening_range_low=25260.0,
        local_pcr=1.1,
        option_quotes=(quote,),
        news_risk="normal",
    )


def make_runtime(*, cfg=None):
    db = FakeDatabase()
    engine = FakePaperEngine(db)
    runtime = PaperRuntime(db, engine, cfg or PaperRuntimeConfig())
    return runtime, db, engine


def test_valid_snapshot_opens_one_paper_position():
    runtime, db, engine = make_runtime()
    result = runtime.process_snapshot(make_snapshot(), feed_connected=True)
    assert result.status == "PAPER_ENTRY_OPENED"
    assert result.position_id == 41
    assert len(engine.open_calls) == 1
    assert db.open_position["status"] == "OPEN"
    assert db.events[-1][0] == "PAPER_ENTRY_OPENED"


def test_runtime_and_real_paper_engine_use_only_temporary_database(tmp_path):
    db = PaperDatabase(tmp_path / "paper-runtime-integration.sqlite3")
    engine = PaperEngine(db, PaperConfig())
    runtime = PaperRuntime(db, engine)

    opened = runtime.process_snapshot(make_snapshot(), feed_connected=True)
    repeated = runtime.process_snapshot(make_snapshot(), feed_connected=True)

    assert opened.status == "PAPER_ENTRY_OPENED"
    assert repeated.status == "POSITION_MONITORED"
    assert db.get_open_position()["status"] == "OPEN"
    assert db.get_daily_stats(SESSION)["entries"] == 1


def test_repeated_snapshots_do_not_open_a_second_position():
    runtime, db, engine = make_runtime()
    snap = make_snapshot()
    assert runtime.process_snapshot(snap, feed_connected=True).status == "PAPER_ENTRY_OPENED"
    result = runtime.process_snapshot(snap, feed_connected=True)
    assert result.status == "POSITION_MONITORED"
    assert len(engine.open_calls) == 1


def test_stop_loss_uses_current_bid_and_closes_same_contract():
    runtime, db, engine = make_runtime()
    runtime.process_snapshot(make_snapshot(), feed_connected=True)
    stop_quote = make_quote(bid=7.45, ask=7.50)
    result = runtime.process_snapshot(
        make_snapshot(quote=stop_quote), feed_connected=True
    )
    assert result.status == "POSITION_CLOSED_STOP"
    assert result.net_pnl == pytest.approx(-37.25)
    assert engine.close_calls[0][0] == stop_quote
    assert engine.close_calls[0][2] == "STOP_LOSS"
    assert db.open_position is None


def test_stale_open_position_quote_never_creates_exit_fill():
    runtime, db, engine = make_runtime()
    runtime.process_snapshot(make_snapshot(), feed_connected=True)
    stale_quote = make_quote(bid=7.00, ask=7.05, age=10.1)
    result = runtime.process_snapshot(
        make_snapshot(quote=stale_quote), feed_connected=True
    )
    assert result.status == "POSITION_EXIT_PENDING_BAD_QUOTE"
    assert engine.close_calls == []
    assert db.open_position is not None


def test_missing_exact_symbol_and_token_blocks_exit():
    runtime, db, engine = make_runtime()
    runtime.process_snapshot(make_snapshot(), feed_connected=True)
    wrong_token_quote = make_quote(bid=7.0, ask=7.05, token=999)
    result = runtime.process_snapshot(
        make_snapshot(quote=wrong_token_quote), feed_connected=True
    )
    assert result.status == "POSITION_QUOTE_MISSING"
    assert engine.close_calls == []


def test_feed_disconnect_blocks_new_entry():
    runtime, db, engine = make_runtime()
    result = runtime.process_snapshot(make_snapshot(), feed_connected=False)
    assert result.status == "BLOCKED_FEED_DISCONNECTED"
    assert engine.open_calls == []


def test_feed_disconnect_with_open_position_does_not_fabricate_exit():
    runtime, db, engine = make_runtime()
    runtime.process_snapshot(make_snapshot(), feed_connected=True)
    result = runtime.process_snapshot(make_snapshot(), feed_connected=False)
    assert result.status == "POSITION_UNMONITORED_FEED_DISCONNECTED"
    assert engine.close_calls == []
    assert db.open_position is not None


def test_fresh_eod_quote_closes_position_at_squareoff():
    runtime, db, engine = make_runtime()
    runtime.process_snapshot(make_snapshot(), feed_connected=True)
    late = datetime(2026, 11, 30, 15, 20, tzinfo=IST)
    result = runtime.process_snapshot(make_snapshot(stamp=late), feed_connected=True)
    assert result.status == "POSITION_CLOSED_EOD"
    assert engine.close_calls[0][2] == "EOD_SQUARE_OFF"


def test_stale_eod_quote_leaves_position_unresolved():
    runtime, db, engine = make_runtime()
    runtime.process_snapshot(make_snapshot(), feed_connected=True)
    late = datetime(2026, 11, 30, 15, 20, tzinfo=IST)
    stale = make_quote(bid=9.0, ask=9.05, age=15)
    result = runtime.process_snapshot(
        make_snapshot(stamp=late, quote=stale), feed_connected=True
    )
    assert result.status == "POSITION_EXIT_PENDING_BAD_QUOTE"
    assert engine.close_calls == []
    assert db.open_position is not None


def test_open_position_from_prior_session_is_not_auto_closed_next_day():
    runtime, db, engine = make_runtime()
    runtime.process_snapshot(make_snapshot(), feed_connected=True)
    next_day = datetime(2026, 12, 1, 9, 30, tzinfo=IST)
    result = runtime.process_snapshot(make_snapshot(stamp=next_day), feed_connected=True)
    assert result.status == "OVERNIGHT_POSITION_UNRESOLVED"
    assert engine.close_calls == []


def test_stale_spot_is_blocked_by_stage3_before_entry():
    runtime, db, engine = make_runtime()
    result = runtime.process_snapshot(
        make_snapshot(spot_age=11.0), feed_connected=True
    )
    assert result.status == "BLOCKED"
    assert "stale" in result.message.lower()
    assert engine.open_calls == []


def test_daily_trade_count_limit_is_read_from_sqlite_state():
    runtime, db, engine = make_runtime()
    db.daily["entries"] = 2
    result = runtime.process_snapshot(make_snapshot(), feed_connected=True)
    assert result.status == "BLOCKED"
    assert "trades per day" in result.message.lower()
    assert engine.open_calls == []


def test_bad_timestamp_fails_closed():
    runtime, db, engine = make_runtime()
    naive = datetime(2026, 11, 30, 10, 15)
    snap = make_snapshot(stamp=naive)
    result = runtime.process_snapshot(snap, feed_connected=True)
    assert result.status == "BLOCKED_BAD_TIMESTAMP"
    assert engine.open_calls == []


def test_runtime_cutoff_blocks_entries_after_1520():
    runtime, db, engine = make_runtime()
    late = datetime(2026, 11, 30, 15, 20, tzinfo=IST)
    result = runtime.process_snapshot(make_snapshot(stamp=late), feed_connected=True)
    assert result.status == "ENTRY_WINDOW_CLOSED"
    assert engine.open_calls == []


def test_signal_id_is_stable_within_same_minute():
    runtime, db, engine = make_runtime()
    first = make_snapshot(stamp=datetime(2026, 11, 30, 10, 15, 1, tzinfo=IST))
    second = make_snapshot(stamp=datetime(2026, 11, 30, 10, 15, 59, tzinfo=IST))
    risk = RiskState(session_date=SESSION, available_capital=10_000.0)
    first_decision = evaluate(first, risk, EngineConfig())
    second_decision = evaluate(second, risk, EngineConfig())
    assert first_decision.status == "PAPER_READY_NOT_EXECUTED"
    assert second_decision.status == "PAPER_READY_NOT_EXECUTED"
    assert runtime._signal_id(first, first_decision) == runtime._signal_id(second, second_decision)


def test_missing_daily_risk_fields_block_entry_fail_closed():
    runtime, db, engine = make_runtime()
    db.daily = {"entries": 0}  # Missing realised P&L must not default to zero.
    result = runtime.process_snapshot(make_snapshot(), feed_connected=True)
    assert result.status == "BLOCKED_RISK_STATE_UNAVAILABLE"
    assert engine.open_calls == []


def test_malformed_open_position_token_blocks_without_exception():
    runtime, db, engine = make_runtime()
    runtime.process_snapshot(make_snapshot(), feed_connected=True)
    db.open_position["instrument_token"] = "not-a-token"
    result = runtime.process_snapshot(make_snapshot(), feed_connected=True)
    assert result.status == "POSITION_RECORD_INVALID"
    assert engine.close_calls == []
    assert db.open_position is not None


def test_utc_timestamp_is_rejected_even_when_equivalent_instant():
    runtime, db, engine = make_runtime()
    utc_stamp = datetime(2026, 11, 30, 4, 45, tzinfo=ZoneInfo("UTC"))
    result = runtime.process_snapshot(make_snapshot(stamp=utc_stamp), feed_connected=True)
    assert result.status == "BLOCKED_BAD_TIMESTAMP"
    assert engine.open_calls == []
