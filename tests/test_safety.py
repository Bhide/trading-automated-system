from datetime import datetime, timedelta, timezone
from decimal import Decimal
from niftybot.safety import check_data_freshness, check_long_option_entry


def test_freshness_accepts_recent_aware_timestamp():
    now = datetime.now(timezone.utc)
    ok, reason = check_data_freshness(now - timedelta(seconds=2), now, 10)
    assert ok and reason == "fresh"


def test_freshness_rejects_stale_timestamp():
    now = datetime.now(timezone.utc)
    ok, reason = check_data_freshness(now - timedelta(seconds=20), now, 10)
    assert not ok and "stale tick" in reason


def test_freshness_rejects_naive_timestamp():
    ok, reason = check_data_freshness(datetime.now(), datetime.now(timezone.utc), 10)
    assert not ok and "no timezone" in reason


def test_one_lot_passes_when_risk_and_capital_are_affordable():
    result = check_long_option_entry(entry_premium="20", stop_premium="16", lot_size=50,
        available_capital="10000", max_risk_per_trade="250")
    assert result.allowed and result.quantity == 50
    assert result.planned_stop_risk == Decimal("200")
    assert result.premium_debit == Decimal("1000")
    assert result.full_premium_at_risk == Decimal("1000")


def test_entry_rejected_when_stop_risk_exceeds_limit():
    result = check_long_option_entry(entry_premium=30, stop_premium=24, lot_size=50,
        available_capital=10000, max_risk_per_trade=250)
    assert not result.allowed and "exceeds" in result.reason


def test_entry_rejected_when_one_lot_premium_exceeds_capital():
    result = check_long_option_entry(entry_premium=250, stop_premium=245, lot_size=50,
        available_capital=10000, max_risk_per_trade=250)
    assert not result.allowed and "exceeds available capital" in result.reason


def test_expiry_day_rejected_by_default():
    result = check_long_option_entry(entry_premium=20, stop_premium=16, lot_size=50,
        available_capital=10000, max_risk_per_trade=250, is_expiry_day=True)
    assert not result.allowed and "expiry-day" in result.reason


def test_entry_rejected_when_position_slot_is_occupied():
    result = check_long_option_entry(entry_premium=20, stop_premium=16, lot_size=50,
        available_capital=10000, max_risk_per_trade=250, open_positions=1)
    assert not result.allowed and "position limit" in result.reason


def test_entry_rejected_when_daily_trade_limit_is_reached():
    result = check_long_option_entry(entry_premium=20, stop_premium=16, lot_size=50,
        available_capital=10000, max_risk_per_trade=250, trades_taken_today=2,
        max_trades_per_day=2)
    assert not result.allowed and "daily trade limit" in result.reason
