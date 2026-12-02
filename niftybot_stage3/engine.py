from __future__ import annotations

from dataclasses import replace
from datetime import time, timedelta
from decimal import Decimal, ROUND_FLOOR
import math
from typing import Iterable

from .models import Decision, EngineConfig, MarketSnapshot, OptionQuote, RiskState


def _finite(value) -> bool:
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _blocked(reason: str, warnings: Iterable[str] = ()) -> Decision:
    return Decision(
        status="BLOCKED", direction=None, score=0, score_max=4,
        contract_symbol=None, instrument_token=None, strike=None,
        option_type=None, expiry=None, lot_size=None, quantity=None,
        reference_entry_price=None, indicative_stop_price=None,
        estimated_debit=None, estimated_max_loss=None,
        reasons=(reason,), warnings=tuple(warnings),
    )


def _no_signal(reason: str, score: int = 0, warnings: Iterable[str] = ()) -> Decision:
    return Decision(
        status="NO_SIGNAL", direction=None, score=score, score_max=4,
        contract_symbol=None, instrument_token=None, strike=None,
        option_type=None, expiry=None, lot_size=None, quantity=None,
        reference_entry_price=None, indicative_stop_price=None,
        estimated_debit=None, estimated_max_loss=None,
        reasons=(reason,), warnings=tuple(warnings),
    )


def _floor_to_tick(value: float, tick: float) -> float:
    if tick <= 0:
        raise ValueError("tick_size must be positive")
    units = (Decimal(str(value)) / Decimal(str(tick))).to_integral_value(rounding=ROUND_FLOOR)
    return float(units * Decimal(str(tick)))


def _in_entry_window(snapshot: MarketSnapshot, cfg: EngineConfig) -> bool:
    stamp = snapshot.as_of
    start = time(cfg.entry_start_hour, cfg.entry_start_minute)
    cutoff = time(cfg.entry_cutoff_hour, cfg.entry_cutoff_minute)
    current = stamp.timetz().replace(tzinfo=None)
    return start <= current < cutoff


def _directional_score(snapshot: MarketSnapshot):
    """Return (direction, score, reasons). Trend alignment is mandatory.

    The score has four components: EMA trend, futures-vs-VWAP, RSI zone, and
    opening-range break. Three of four are required; EMA alignment is mandatory.
    PCR and OI changes remain context, not stand-alone direction generators.
    """
    spot, e9, e21 = snapshot.spot_price, snapshot.ema9, snapshot.ema21
    required = (spot, e9, e21, snapshot.future_price, snapshot.future_vwap,
                snapshot.rsi14, snapshot.opening_range_high, snapshot.opening_range_low)
    if not all(_finite(value) for value in required):
        return None, 0, ("Required indicator or opening-range value is unavailable/invalid",)

    call_trend = spot > e9 > e21
    put_trend = spot < e9 < e21
    if not call_trend and not put_trend:
        return None, 0, ("EMA 9/21 and spot do not show aligned directional trend",)

    if call_trend:
        direction = "CALL"
        checks = {
            "EMA trend: spot > EMA9 > EMA21": True,
            "NIFTY future above futures VWAP": snapshot.future_price > snapshot.future_vwap,
            "RSI in bullish confirmation zone (50, 70]": 50.0 < snapshot.rsi14 <= 70.0,
            "Spot above 09:15–09:30 opening-range high": spot > snapshot.opening_range_high,
        }
    else:
        direction = "PUT"
        checks = {
            "EMA trend: spot < EMA9 < EMA21": True,
            "NIFTY future below futures VWAP": snapshot.future_price < snapshot.future_vwap,
            "RSI in bearish confirmation zone [30, 50)": 30.0 <= snapshot.rsi14 < 50.0,
            "Spot below 09:15–09:30 opening-range low": spot < snapshot.opening_range_low,
        }
    score = sum(bool(v) for v in checks.values())
    reasons = tuple(name for name, passed in checks.items() if passed)
    failures = tuple(name for name, passed in checks.items() if not passed)
    return direction, score, reasons + tuple(f"Not confirmed: {x}" for x in failures)


def _eligible_option(quotes: Iterable[OptionQuote], direction: str,
                     snapshot: MarketSnapshot, cfg: EngineConfig):
    wanted_type = "CE" if direction == "CALL" else "PE"
    candidates = []
    rejected = []
    for q in quotes:
        if q.option_type != wanted_type:
            continue
        if q.expiry <= snapshot.session_date:
            rejected.append(f"{q.symbol}: expiry is today or already passed")
            continue
        if (q.lot_size <= 0 or not _finite(q.tick_size) or q.tick_size <= 0
                or not _finite(q.strike)):
            rejected.append(f"{q.symbol}: invalid strike, lot size or tick size")
            continue
        if not _finite(q.age_seconds) or q.age_seconds < 0 or q.age_seconds > cfg.max_tick_age_seconds:
            rejected.append(f"{q.symbol}: stale option quote")
            continue
        if (not _finite(q.bid) or not _finite(q.ask)
                or q.bid <= 0 or q.ask < q.bid):
            rejected.append(f"{q.symbol}: valid two-sided market depth unavailable")
            continue
        mid = (q.bid + q.ask) / 2.0
        spread_pct = (q.ask - q.bid) / mid if mid > 0 else 999.0
        if spread_pct > cfg.max_spread_pct:
            rejected.append(f"{q.symbol}: spread {spread_pct:.1%} exceeds limit")
            continue
        if not _finite(q.volume) or q.volume < cfg.min_volume_lots * q.lot_size:
            rejected.append(f"{q.symbol}: volume below {cfg.min_volume_lots} lots")
            continue
        if not _finite(q.oi) or q.oi < cfg.min_oi_lots * q.lot_size:
            rejected.append(f"{q.symbol}: OI below {cfg.min_oi_lots} lots")
            continue
        if q.ask <= 0:
            rejected.append(f"{q.symbol}: invalid ask price")
            continue
        distance = abs(q.strike - float(snapshot.spot_price))
        if distance > cfg.strike_step + 1e-9:
            continue
        candidates.append((distance, spread_pct, -int(q.oi), q))

    if not candidates:
        return None, tuple(rejected[-8:])
    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    return candidates[0][3], tuple(rejected[-8:])


def evaluate(snapshot: MarketSnapshot, state: RiskState,
             cfg: EngineConfig = EngineConfig()) -> Decision:
    """Evaluate a closed-rule-set signal and pre-trade one-lot risk.

    This function is pure: it does not place orders, persist trades, or change state.
    """
    warnings = []
    if snapshot.session_date != state.session_date:
        return _blocked("Risk state date does not match market snapshot date; refresh session state")
    if snapshot.as_of.tzinfo is None or snapshot.as_of.utcoffset() != timedelta(hours=5, minutes=30):
        return _blocked("Snapshot timestamp must be timezone-aware Asia/Kolkata time")
    if snapshot.as_of.date() != snapshot.session_date:
        return _blocked("Snapshot timestamp date does not match session date")
    if not _in_entry_window(snapshot, cfg):
        return _blocked("Outside entry window (default 09:30–14:45 IST)")
    if snapshot.news_risk == "severe":
        return _blocked("Severe news-risk state: new entries disabled")
    if snapshot.news_risk not in ("normal", "elevated", "severe", "unknown"):
        return _blocked("Unrecognised news-risk value; fail-safe block")
    if state.open_positions >= cfg.max_open_positions:
        return _blocked("Maximum open-position limit reached")
    if state.entries_today >= cfg.max_trades_per_day:
        return _blocked("Maximum trades per day reached")
    if not _finite(state.realized_daily_pnl) or not _finite(state.available_capital):
        return _blocked("Risk state contains invalid capital or P&L values")
    if state.realized_daily_pnl <= -cfg.max_daily_loss:
        return _blocked("Daily realised-loss limit reached")
    if not _finite(snapshot.spot_price) or not _finite(snapshot.future_price):
        return _blocked("Spot or futures price unavailable/invalid")
    if not _finite(snapshot.spot_age_seconds) or snapshot.spot_age_seconds < 0 or snapshot.spot_age_seconds > cfg.max_tick_age_seconds:
        return _blocked("NIFTY spot feed is stale or timestamp missing")
    if not _finite(snapshot.future_age_seconds) or snapshot.future_age_seconds < 0 or snapshot.future_age_seconds > cfg.max_tick_age_seconds:
        return _blocked("NIFTY futures feed is stale or timestamp missing")
    if snapshot.news_risk == "unknown":
        warnings.append("News-risk feed unavailable: no news-based confirmation applied")
    if snapshot.local_pcr is not None and (snapshot.local_pcr < 0.4 or snapshot.local_pcr > 2.5):
        warnings.append("Selected-strike local PCR is extreme; treated as a risk warning, not a directional signal")

    direction, score, reasons = _directional_score(snapshot)
    if direction is None:
        return _no_signal(reasons[0], score, warnings)
    required_score = cfg.minimum_score
    if snapshot.news_risk == "elevated" and cfg.elevated_news_requires_full_score:
        required_score = 4
        warnings.append("Elevated news risk: all four technical confirmations required")
    if score < required_score:
        return _no_signal(
            f"Technical score {score}/4 is below required {required_score}/4",
            score, warnings + list(reasons),
        )

    option, option_warnings = _eligible_option(snapshot.option_quotes, direction, snapshot, cfg)
    warnings.extend(option_warnings)
    if option is None:
        return _blocked("No liquid, fresh, non-expiry option quote passed contract filters", warnings)

    if option.symbol in state.open_position_symbols:
        return _blocked("Selected contract already exists in an open position; averaging/add-on is disabled", warnings)

    entry = float(option.ask)  # conservative buy-side reference; Stage 4 will model fills/slippage.
    lot = int(option.lot_size)  # always use dynamic instrument-master lot size
    tick = float(option.tick_size)
    stop = _floor_to_tick(entry * (1.0 - cfg.stop_loss_pct), tick)
    if stop <= 0 or stop >= entry:
        return _blocked("Indicative stop cannot be represented at a valid exchange tick size", warnings)

    notional = entry * lot
    cost_buffer = notional * cfg.estimated_round_trip_cost_pct
    estimated_debit = notional + cost_buffer
    estimated_max_loss = (entry - stop) * lot + cost_buffer

    available = min(float(state.available_capital), cfg.capital)
    if available <= 0 or estimated_debit > available:
        return _blocked(
            f"One-lot premium debit plus cost buffer (₹{estimated_debit:.2f}) exceeds available paper capital (₹{available:.2f})",
            warnings,
        )
    if estimated_max_loss > cfg.max_risk_per_trade:
        return _blocked(
            f"One-lot estimated risk (₹{estimated_max_loss:.2f}) exceeds per-trade cap (₹{cfg.max_risk_per_trade:.2f}); no fractional lots allowed",
            warnings,
        )
    if state.realized_daily_pnl - estimated_max_loss < -cfg.max_daily_loss:
        return _blocked(
            f"This trade could take daily P&L beyond the ₹{cfg.max_daily_loss:.2f} daily-loss cap",
            warnings,
        )

    return Decision(
        status="PAPER_READY_NOT_EXECUTED",
        direction=direction,
        score=score,
        score_max=4,
        contract_symbol=option.symbol,
        instrument_token=option.instrument_token,
        strike=option.strike,
        option_type=option.option_type,
        expiry=option.expiry.isoformat(),
        lot_size=lot,
        quantity=lot,
        reference_entry_price=entry,
        indicative_stop_price=stop,
        estimated_debit=round(estimated_debit, 2),
        estimated_max_loss=round(estimated_max_loss, 2),
        reasons=tuple(reasons),
        warnings=tuple(warnings + [
            "Indicative stop is premium-based; it is not an exchange order",
            "Cost buffer is provisional (1% by default), not a verified tax/brokerage calculation",
            "Signal is not a paper fill; Stage 4 simulator must validate fill and exits",
        ]),
    )
