"""Validated, read-only conversion of collector state into Stage 3 snapshots."""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
import math
from typing import Any
from zoneinfo import ZoneInfo

from niftybot_stage3.models import MarketSnapshot, OptionQuote
from .candles import calculate_indicators

IST = ZoneInfo("Asia/Kolkata")


def _number(value: Any, *, positive: bool = False, integer: bool = False):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(n) or (positive and n <= 0) or (integer and (n < 0 or not n.is_integer())):
        return None
    return int(n) if integer else n


def _received(tick: dict[str, Any], now_utc: datetime) -> tuple[datetime, float] | None:
    raw = tick.get("received_at")
    try:
        stamp = datetime.fromisoformat(raw) if isinstance(raw, str) else raw
        if not isinstance(stamp, datetime) or stamp.tzinfo is None or stamp.utcoffset() is None:
            return None
        stamp = stamp.astimezone(timezone.utc)
        age = (now_utc - stamp).total_seconds()
        if age < -2:
            return None
        return stamp, max(0.0, age)
    except (TypeError, ValueError, OverflowError):
        return None


def _depth(depth_json: Any) -> tuple[float, float] | None:
    try:
        depth = json.loads(depth_json) if isinstance(depth_json, str) else depth_json
        if not isinstance(depth, dict):
            return None
        buy, sell = depth.get("buy"), depth.get("sell")
        if not isinstance(buy, list) or not isinstance(sell, list):
            return None
        def prices(levels):
            found = []
            for level in levels:
                if not isinstance(level, dict):
                    continue
                price = _number(level.get("price"), positive=True)
                qty = _number(level.get("quantity"), positive=True, integer=True)
                if price is not None and qty is not None:
                    found.append(price)
            return found
        bids, asks = prices(buy), prices(sell)
        if not bids or not asks:
            return None
        if any(left < right for left, right in zip(bids, bids[1:])):
            return None
        if any(left > right for left, right in zip(asks, asks[1:])):
            return None
        bid, ask = bids[0], asks[0]
        if ask < bid:
            return None
        return bid, ask
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def build_market_snapshot(*, market_ticks: dict[int, dict[str, Any]], token_map: dict[int, dict[str, Any]],
                          active_option_tokens: set[int], candles: list, spot_token: int,
                          future_token: int, now: datetime | None = None,
                          session_date: date | None = None) -> MarketSnapshot:
    """Build from copied collector state; malformed/missing data stays unavailable."""
    now = now or datetime.now(IST)
    if now.tzinfo is None or now.utcoffset() is None or now.utcoffset().total_seconds() != 19800:
        raise ValueError("now must be a timezone-aware Asia/Kolkata datetime")
    day = session_date or now.date()
    if day != now.date():
        raise ValueError("session_date must match current IST date")
    now_utc = now.astimezone(timezone.utc)

    def basic(token):
        tick = market_ticks.get(token)
        if not isinstance(tick, dict):
            return None, None, None
        age_info = _received(tick, now_utc)
        price = _number(tick.get("last_price"), positive=True)
        if age_info is None:
            return price, None, tick
        return price, age_info[1], tick

    spot, spot_age, _ = basic(spot_token)
    future, future_age, future_tick = basic(future_token)
    # Kite's average_traded_price is retained only as a documented VWAP proxy.
    avg = _number(future_tick.get("average_traded_price"), positive=True) if future_tick else None
    indicators = calculate_indicators(list(candles), day)
    if indicators is not None and (indicators.as_of.tzinfo is None or indicators.as_of.utcoffset() is None or indicators.as_of.utcoffset().total_seconds() != 19800):
        raise ValueError("indicator timestamp must be timezone-aware IST")

    options = []
    valid_oi: dict[tuple[float, str], int] = {}
    for token in sorted(set(active_option_tokens)):
        meta, tick = token_map.get(token), market_ticks.get(token)
        if (not isinstance(meta, dict) or not isinstance(tick, dict)
                or tick.get("instrument_token") != token
                or tick.get("tradingsymbol") != meta.get("tradingsymbol")
                or tick.get("exchange") != meta.get("exchange")):
            continue
        expiry, strike = meta.get("expiry"), _number(meta.get("strike"), positive=True)
        kind = meta.get("instrument_type")
        lot, tick_size = _number(meta.get("lot_size"), positive=True, integer=True), _number(meta.get("tick_size"), positive=True)
        received = _received(tick, now_utc)
        depth = _depth(tick.get("depth_json"))
        if not isinstance(expiry, date) or isinstance(expiry, datetime) or kind not in ("CE", "PE") or strike is None or lot is None or tick_size is None or received is None or depth is None:
            continue
        volume = _number(tick.get("volume_traded"), integer=True)
        oi = _number(tick.get("open_interest"), integer=True)
        quote = OptionQuote(token, str(meta.get("tradingsymbol", "")), strike, kind, expiry,
                            _number(tick.get("last_price"), positive=True), depth[0], depth[1], volume, oi,
                            None, None, lot, tick_size, received[1])
        if not quote.symbol:
            continue
        options.append(quote)
        # Local PCR uses valid, fresh active OI within three NIFTY strikes
        # (₹50 each) of spot; a zero call denominator remains unavailable.
        if oi is not None and received[1] <= 10 and strike is not None and spot is not None and abs(strike - spot) <= 3 * 50:
            key = (strike, kind)
            valid_oi[key] = valid_oi.get(key, 0) + oi

    calls = sum(v for (_, kind), v in valid_oi.items() if kind == "CE")
    puts = sum(v for (_, kind), v in valid_oi.items() if kind == "PE")
    pcr = puts / calls if calls > 0 and puts > 0 else None
    return MarketSnapshot(now, day, spot, spot_age, future, future_age, avg,
                          indicators.ema9 if indicators else None,
                          indicators.ema21 if indicators else None,
                          indicators.rsi14 if indicators else None,
                          indicators.atr14 if indicators else None,
                          indicators.opening_range_high if indicators else None,
                          indicators.opening_range_low if indicators else None,
                          pcr, tuple(options), "unknown")
