from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from niftybot_stage3.engine import evaluate
from niftybot_stage3.models import EngineConfig, MarketSnapshot, OptionQuote, RiskState

IST = ZoneInfo("Asia/Kolkata")
SESSION = date(2026, 11, 26)


def fixture():
    quote = OptionQuote(
        instrument_token=123, symbol="NIFTY-DEMO-25300-CE", strike=25300,
        option_type="CE", expiry=SESSION + timedelta(days=7),
        last_price=9.95, bid=9.95, ask=10.00, volume=6500, oi=52000,
        oi_change=1000, estimated_iv=0.2, lot_size=65, tick_size=0.05,
        age_seconds=1.0,
    )
    snapshot = MarketSnapshot(
        as_of=datetime(2026, 11, 26, 10, 15, tzinfo=IST), session_date=SESSION,
        spot_price=25320, spot_age_seconds=1, future_price=25345,
        future_age_seconds=1, future_vwap=25330, ema9=25310, ema21=25295,
        rsi14=58, atr14=38, opening_range_high=25305,
        opening_range_low=25260, local_pcr=1.1,
        option_quotes=(quote,), news_risk="unknown",
    )
    state = RiskState(session_date=SESSION, available_capital=10000)
    return snapshot, state


def test_technical_setup_can_be_prepared_but_not_executed():
    snap, state = fixture()
    decision = evaluate(snap, state)
    assert decision.status == "PAPER_READY_NOT_EXECUTED"
    assert decision.direction == "CALL"
    assert decision.quantity == 65
    assert decision.reference_entry_price == 10.0
    assert decision.indicative_stop_price == 7.5
    assert decision.estimated_max_loss == 169.0


def test_stale_spot_feed_blocks():
    snap, state = fixture()
    decision = evaluate(replace(snap, spot_age_seconds=11), state)
    assert decision.status == "BLOCKED"
    assert "stale" in decision.reasons[0]


def test_expiry_day_contract_is_not_selected():
    snap, state = fixture()
    expiring = replace(snap.option_quotes[0], expiry=SESSION)
    decision = evaluate(replace(snap, option_quotes=(expiring,)), state)
    assert decision.status == "BLOCKED"
    assert "expiry" in " ".join(decision.warnings).lower()


def test_per_trade_risk_limit_blocks_one_full_lot():
    snap, state = fixture()
    expensive = replace(snap.option_quotes[0], ask=20.0, bid=19.95, last_price=20.0)
    decision = evaluate(replace(snap, option_quotes=(expensive,)), state)
    assert decision.status == "BLOCKED"
    assert "per-trade cap" in decision.reasons[0]


def test_daily_loss_budget_prevents_worst_case_breach():
    snap, state = fixture()
    state = replace(state, realized_daily_pnl=-350.0)
    decision = evaluate(snap, state)
    assert decision.status == "BLOCKED"
    assert "daily-loss cap" in decision.reasons[0]


def test_severe_news_risk_blocks_without_directional_bias():
    snap, state = fixture()
    decision = evaluate(replace(snap, news_risk="severe"), state)
    assert decision.status == "BLOCKED"
    assert "news-risk" in decision.reasons[0]


def test_trade_count_and_position_limits_block():
    snap, state = fixture()
    assert evaluate(snap, replace(state, entries_today=2)).status == "BLOCKED"
    assert evaluate(snap, replace(state, open_positions=1)).status == "BLOCKED"


def test_outside_entry_cutoff_blocks():
    snap, state = fixture()
    late = replace(snap, as_of=datetime(2026, 11, 26, 14, 45, tzinfo=IST))
    assert evaluate(late, state).status == "BLOCKED"


def test_elevated_news_requires_all_four_confirmations():
    snap, state = fixture()
    # Break the RSI confirmation; other three checks remain.
    elevated = replace(snap, rsi14=48, news_risk="elevated")
    decision = evaluate(elevated, state)
    assert decision.status == "NO_SIGNAL"
    assert decision.score == 3


def test_timezone_naive_timestamp_blocks():
    snap, state = fixture()
    naive = replace(snap, as_of=datetime(2026, 11, 26, 10, 15))
    decision = evaluate(naive, state)
    assert decision.status == "BLOCKED"
    assert "timezone-aware" in decision.reasons[0]


def test_non_finite_market_data_fails_safe():
    snap, state = fixture()
    invalid = replace(snap, spot_price=float("nan"))
    decision = evaluate(invalid, state)
    assert decision.status == "BLOCKED"
