from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True, slots=True)
class EntryCheck:
    allowed: bool
    reason: str
    lots: int = 0
    quantity: int = 0
    premium_debit: Decimal = Decimal("0")
    planned_stop_risk: Decimal = Decimal("0")
    full_premium_at_risk: Decimal = Decimal("0")


def _money(value: Decimal | int | float | str, label: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{label} must be numeric") from exc
    if not number.is_finite():
        raise ValueError(f"{label} must be finite")
    return number


def check_data_freshness(
    exchange_timestamp: datetime,
    now: datetime | None = None,
    max_age_seconds: int = 10,
    future_clock_tolerance_seconds: int = 2,
) -> tuple[bool, str]:
    """Reject naive timestamps, stale ticks and materially future-dated ticks."""
    if exchange_timestamp.tzinfo is None or exchange_timestamp.utcoffset() is None:
        return False, "exchange timestamp has no timezone"
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        return False, "current time has no timezone"
    age = (current - exchange_timestamp).total_seconds()
    if age < -future_clock_tolerance_seconds:
        return False, f"tick timestamp is {-age:.1f}s in the future"
    if age > max_age_seconds:
        return False, f"stale tick: {age:.1f}s old (limit {max_age_seconds}s)"
    return True, "fresh"


def check_long_option_entry(
    *, entry_premium: Decimal | int | float | str,
    stop_premium: Decimal | int | float | str,
    lot_size: int,
    available_capital: Decimal | int | float | str,
    max_risk_per_trade: Decimal | int | float | str,
    open_positions: int = 0,
    trades_taken_today: int = 0,
    max_trades_per_day: int = 2,
    is_expiry_day: bool = False,
    allow_expiry_day: bool = False,
) -> EntryCheck:
    """Validate a one-lot long-option entry before a later paper fill.

    Planned stop risk = (entry premium - stop premium) * lot size.
    Full premium at risk = entry premium * lot size; a stop can slip or fail to fill.
    The check enforces planned stop risk and available-cash affordability. It reports
    full-premium exposure separately for later stress tests.
    """
    entry = _money(entry_premium, "entry_premium")
    stop = _money(stop_premium, "stop_premium")
    capital = _money(available_capital, "available_capital")
    risk_cap = _money(max_risk_per_trade, "max_risk_per_trade")
    if lot_size <= 0:
        return EntryCheck(False, "invalid lot size")
    if entry <= 0:
        return EntryCheck(False, "entry premium must be positive")
    if stop < 0 or stop >= entry:
        return EntryCheck(False, "stop premium must be non-negative and below entry")
    if capital <= 0 or risk_cap <= 0:
        return EntryCheck(False, "capital and risk limit must be positive")
    if open_positions >= 1:
        return EntryCheck(False, "one-position limit already reached")
    if trades_taken_today >= max_trades_per_day:
        return EntryCheck(False, "daily trade limit already reached")
    if is_expiry_day and not allow_expiry_day:
        return EntryCheck(False, "expiry-day trading is disabled")

    premium_debit = entry * lot_size
    planned_risk = (entry - stop) * lot_size
    if planned_risk > risk_cap:
        return EntryCheck(
            False, f"planned stop risk ₹{planned_risk} exceeds ₹{risk_cap} limit",
            premium_debit=premium_debit, planned_stop_risk=planned_risk,
            full_premium_at_risk=premium_debit,
        )
    if premium_debit > capital:
        return EntryCheck(
            False, f"one-lot premium debit ₹{premium_debit} exceeds available capital ₹{capital}",
            premium_debit=premium_debit, planned_stop_risk=planned_risk,
            full_premium_at_risk=premium_debit,
        )
    return EntryCheck(
        True, "entry passes Stage 1 pre-trade checks", lots=1, quantity=lot_size,
        premium_debit=premium_debit, planned_stop_risk=planned_risk,
        full_premium_at_risk=premium_debit,
    )
