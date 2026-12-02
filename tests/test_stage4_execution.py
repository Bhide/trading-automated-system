from dataclasses import replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from niftybot_stage3.models import Decision, OptionQuote
from niftybot_stage4.database import PaperDatabase
from niftybot_stage4.paper_engine import (
    PaperConfig,
    PaperEngine,
    PaperExecutionError,
)


IST = ZoneInfo("Asia/Kolkata")
TODAY = date(2026, 11, 27)


def make_decision():
    return Decision(
        status="PAPER_READY_NOT_EXECUTED",
        direction="CALL",
        score=4,
        score_max=4,
        contract_symbol="NIFTY26NOV25000CE",
        instrument_token=12345,
        strike=25000,
        option_type="CE",
        expiry="2026-11-27",
        lot_size=65,
        quantity=65,
        reference_entry_price=10.0,
        indicative_stop_price=7.5,
        estimated_debit=650.0,
        estimated_max_loss=169.0,
        reasons=("Test setup",),
        warnings=(),
    )


def make_quote(bid=9.90, ask=10.00, age=1.0):
    return OptionQuote(
        instrument_token=12345,
        symbol="NIFTY26NOV25000CE",
        strike=25000,
        option_type="CE",
        expiry=TODAY,
        last_price=9.95,
        bid=bid,
        ask=ask,
        volume=10000,
        oi=50000,
        oi_change=1000,
        estimated_iv=0.15,
        lot_size=65,
        tick_size=0.05,
        age_seconds=age,
    )


def make_engine(tmp_path):
    db = PaperDatabase(tmp_path / "paper.db")
    return PaperEngine(db, PaperConfig()), db


def test_valid_entry_and_exit_are_persisted(tmp_path):
    engine, db = make_engine(tmp_path)
    now = datetime(2026, 11, 27, 10, 0, tzinfo=IST)

    position_id = engine.open_position(
        make_decision(), make_quote(), TODAY, now, "signal-001"
    )

    position = db.get_open_position()
    assert position["id"] == position_id
    assert position["status"] == "OPEN"
    assert position["entry_price"] == pytest.approx(10.05)

    net_pnl = engine.close_position(
        make_quote(bid=9.90, ask=10.00),
        datetime(2026, 11, 27, 10, 5, tzinfo=IST),
        "TEST_EXIT",
    )

    assert net_pnl == pytest.approx(-61.76)
    assert db.get_open_position() is None

    trades = db.list_trades(TODAY)
    assert len(trades) == 1
    assert trades[0]["net_pnl"] == pytest.approx(-61.76)
    assert trades[0]["brokerage"] == pytest.approx(40.0)

    # Verify complete statutory charge breakdown.
    assert trades[0]["stt"] == pytest.approx(1.00)
    assert trades[0]["exchange_charges"] == pytest.approx(0.46)
    assert trades[0]["gst"] == pytest.approx(7.28)
    assert trades[0]["stamp_duty"] == pytest.approx(0.02)
    assert trades[0]["total_costs"] == pytest.approx(48.76)

    # Verify paper account cash reconciliation.
    account = db.get_account()
    assert account["initial_capital"] == pytest.approx(10_000.00)
    assert account["cash_balance"] == pytest.approx(9_938.24)
    assert account["realised_pnl"] == pytest.approx(-61.76)

    # Verify daily statistics.
    daily = db.get_daily_stats(TODAY)
    assert daily["entries"] == 1
    assert daily["realised_pnl"] == pytest.approx(-61.76)


def test_stale_quote_is_rejected(tmp_path):
    engine, db = make_engine(tmp_path)

    with pytest.raises(PaperExecutionError, match="stale"):
        engine.open_position(
            make_decision(),
            make_quote(age=30),
            TODAY,
            datetime(2026, 11, 27, 10, 0, tzinfo=IST),
            "signal-stale",
        )

    assert db.get_open_position() is None


def test_duplicate_signal_is_rejected(tmp_path):
    engine, db = make_engine(tmp_path)
    now = datetime(2026, 11, 27, 10, 0, tzinfo=IST)

    engine.open_position(
        make_decision(), make_quote(), TODAY, now, "signal-duplicate"
    )

    with pytest.raises(PaperExecutionError, match="Duplicate"):
        engine.open_position(
            make_decision(), make_quote(), TODAY, now, "signal-duplicate"
        )


def test_second_open_position_is_rejected(tmp_path):
    engine, db = make_engine(tmp_path)
    now = datetime(2026, 11, 27, 10, 0, tzinfo=IST)

    engine.open_position(
        make_decision(), make_quote(), TODAY, now, "signal-first"
    )

    with pytest.raises(PaperExecutionError, match="Maximum open"):
        engine.open_position(
            make_decision(), make_quote(), TODAY, now, "signal-second"
        )


def test_risk_limit_rejects_trade(tmp_path):
    db = PaperDatabase(tmp_path / "paper.db")
    engine = PaperEngine(
        db,
        PaperConfig(max_risk_per_trade=100),
    )

    with pytest.raises(PaperExecutionError, match="risk"):
        engine.open_position(
            make_decision(),
            make_quote(),
            TODAY,
            datetime(2026, 11, 27, 10, 0, tzinfo=IST),
            "signal-risk",
        )

    assert db.get_open_position() is None


def test_exit_cannot_use_another_contract(tmp_path):
    engine, db = make_engine(tmp_path)
    now = datetime(2026, 11, 27, 10, 0, tzinfo=IST)

    engine.open_position(
        make_decision(), make_quote(), TODAY, now, "signal-exit"
    )

    wrong_quote = replace(make_quote(), symbol="OTHER")

    with pytest.raises(PaperExecutionError, match="symbol"):
        engine.close_position(
            wrong_quote,
            datetime(2026, 11, 27, 10, 5, tzinfo=IST),
        )

    assert db.get_open_position() is not None


def test_invalid_decision_is_rejected(tmp_path):
    engine, db = make_engine(tmp_path)
    decision = replace(make_decision(), status="BLOCKED")

    with pytest.raises(PaperExecutionError, match="not approved"):
        engine.open_position(
            decision,
            make_quote(),
            TODAY,
            datetime(2026, 11, 27, 10, 0, tzinfo=IST),
            "signal-blocked",
        )

    assert db.get_open_position() is None

def test_stop_loss_not_triggered_above_stop(tmp_path):
    engine, db = make_engine(tmp_path)
    decision = make_decision()

    engine.open_position(
        decision,
        make_quote(),
        TODAY,
        datetime(2026, 11, 27, 10, 0, tzinfo=IST),
        "stop-test-1",
    )

    result = engine.check_stop_loss(
        make_quote(bid=8.00, ask=8.05),
        datetime(2026, 11, 27, 10, 1, tzinfo=IST),
    )

    assert result is None
    assert db.get_open_position() is not None


def test_stop_loss_triggers_exit_at_stop(tmp_path):
    engine, db = make_engine(tmp_path)

    engine.open_position(
        make_decision(),
        make_quote(),
        TODAY,
        datetime(2026, 11, 27, 10, 0, tzinfo=IST),
        "stop-test-2",
    )

    result = engine.check_stop_loss(
        make_quote(bid=7.50, ask=7.55),
        datetime(2026, 11, 27, 10, 1, tzinfo=IST),
    )

    assert result is not None
    assert db.get_open_position() is None

    trades = db.list_trades()
    assert len(trades) == 1
    assert trades[0]["exit_reason"] == "STOP_LOSS"


def test_stop_loss_rejects_wrong_contract(tmp_path):
    engine, db = make_engine(tmp_path)

    engine.open_position(
        make_decision(),
        make_quote(),
        TODAY,
        datetime(2026, 11, 27, 10, 0, tzinfo=IST),
        "stop-test-3",
    )

    wrong_quote = OptionQuote(
        instrument_token=99999,
        symbol="NIFTY26NOV25100CE",
        strike=25100,
        option_type="CE",
        expiry=TODAY,
        last_price=7.45,
        bid=7.40,
        ask=7.45,
        volume=10000,
        oi=50000,
        oi_change=1000,
        estimated_iv=0.15,
        lot_size=65,
        tick_size=0.05,
        age_seconds=1.0,
    )

    with pytest.raises(PaperExecutionError):
        engine.check_stop_loss(
            wrong_quote,
            datetime(2026, 11, 27, 10, 1, tzinfo=IST),
        )

    assert db.get_open_position() is not None


def test_stop_loss_does_nothing_without_open_position(tmp_path):
    engine, db = make_engine(tmp_path)

    result = engine.check_stop_loss(
        make_quote(),
        datetime(2026, 11, 27, 10, 0, tzinfo=IST),
    )

    assert result is None
    assert db.get_open_position() is None
