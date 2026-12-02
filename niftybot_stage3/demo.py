from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .engine import evaluate
from .models import EngineConfig, MarketSnapshot, OptionQuote, RiskState

IST = ZoneInfo("Asia/Kolkata")


def sample_decision():
    session = date(2026, 11, 26)
    as_of = datetime(2026, 11, 26, 10, 15, tzinfo=IST)
    quote = OptionQuote(
        instrument_token=999001,
        symbol="NIFTY-DEMO-25300-CE",
        strike=25300.0,
        option_type="CE",
        expiry=session + timedelta(days=5),
        last_price=9.95,
        bid=9.95,
        ask=10.00,
        volume=6500,
        oi=52000,
        oi_change=6500,
        estimated_iv=0.20,
        lot_size=65,
        tick_size=0.05,
        age_seconds=1.0,
    )
    snapshot = MarketSnapshot(
        as_of=as_of,
        session_date=session,
        spot_price=25320.0,
        spot_age_seconds=0.8,
        future_price=25345.0,
        future_age_seconds=0.9,
        future_vwap=25330.0,
        ema9=25310.0,
        ema21=25295.0,
        rsi14=58.0,
        atr14=38.0,
        opening_range_high=25305.0,
        opening_range_low=25260.0,
        local_pcr=1.12,
        option_quotes=(quote,),
        news_risk="unknown",
    )
    state = RiskState(session_date=session, available_capital=10_000.0)
    return evaluate(snapshot, state, EngineConfig())
