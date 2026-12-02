"""Market-session timing helpers for safe collector shutdown."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
DEFAULT_MARKET_CLOSE = time(15, 45)


def parse_market_close(value: str | None) -> time:
    """Parse an optional local HH:MM override, defaulting to 15:45 IST."""
    if value is None or not value.strip():
        return DEFAULT_MARKET_CLOSE
    try:
        return datetime.strptime(value.strip(), "%H:%M").time()
    except ValueError as exc:
        raise ValueError("market close override must use HH:MM") from exc


def seconds_until_market_close(now: datetime, close_time: time = DEFAULT_MARKET_CLOSE) -> float:
    """Return seconds until today's close in IST, or zero after close."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    local_now = now.astimezone(IST)
    close = datetime.combine(local_now.date(), close_time, tzinfo=IST)
    return max(0.0, (close - local_now).total_seconds())
