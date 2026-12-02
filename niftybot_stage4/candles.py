from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import math
from typing import Iterable


IST_OFFSET = timedelta(hours=5, minutes=30)


@dataclass(frozen=True)
class Candle:
    """One actual one-minute OHLC candle, timestamped in IST."""

    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.timestamp, datetime):
            raise ValueError("Candle timestamp must be a datetime")

        if self.timestamp.tzinfo is None:
            raise ValueError("Candle timestamp must be timezone-aware")

        if self.timestamp.utcoffset() != IST_OFFSET:
            raise ValueError("Candle timestamp must use IST (UTC+05:30)")

        if self.timestamp.second != 0 or self.timestamp.microsecond != 0:
            raise ValueError("Candle timestamp must be aligned to a minute")

        prices = (self.open, self.high, self.low, self.close)

        if not all(
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
            for value in prices
        ):
            raise ValueError("OHLC values must be finite numbers")

        if min(prices) <= 0:
            raise ValueError("OHLC prices must be positive")

        if self.high < max(self.open, self.close, self.low):
            raise ValueError("Candle high is inconsistent with OHLC values")

        if self.low > min(self.open, self.close, self.high):
            raise ValueError("Candle low is inconsistent with OHLC values")

        if self.volume is not None:
            if (
                isinstance(self.volume, bool)
                or not isinstance(self.volume, int)
                or self.volume < 0
            ):
                raise ValueError("Volume must be a non-negative integer or None")


@dataclass(frozen=True)
class IndicatorSnapshot:
    as_of: datetime
    ema9: float | None
    ema21: float | None
    rsi14: float | None
    atr14: float | None
    opening_range_high: float | None
    opening_range_low: float | None


def _validate_candles(
    candles: Iterable[Candle],
) -> list[Candle]:
    result = list(candles)

    if not result:
        return []

    if not all(isinstance(candle, Candle) for candle in result):
        raise ValueError("All items must be Candle instances")

    result.sort(key=lambda candle: candle.timestamp)

    timestamps = [candle.timestamp for candle in result]

    if len(timestamps) != len(set(timestamps)):
        raise ValueError("Duplicate candle timestamps are not allowed")

    return result


def _ema(
    closes: list[float],
    period: int,
) -> float | None:
    if len(closes) < period:
        return None

    # Seed the EMA with the simple average of the first period closes.
    value = sum(closes[:period]) / period
    multiplier = 2.0 / (period + 1)

    for close in closes[period:]:
        value = (close - value) * multiplier + value

    return value


def _rsi(
    closes: list[float],
    period: int = 14,
) -> float | None:
    if len(closes) < period + 1:
        return None

    gains = []
    losses = []

    for previous, current in zip(closes, closes[1:]):
        change = current - previous
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))

    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period

    for index in range(period, len(gains)):
        average_gain = (
            average_gain * (period - 1) + gains[index]
        ) / period

        average_loss = (
            average_loss * (period - 1) + losses[index]
        ) / period

    if average_loss == 0:
        return 100.0 if average_gain > 0 else 50.0

    relative_strength = average_gain / average_loss
    return 100.0 - (100.0 / (1.0 + relative_strength))


def _atr(
    candles: list[Candle],
    period: int = 14,
) -> float | None:
    if len(candles) < period:
        return None

    true_ranges = []

    for index, candle in enumerate(candles):
        if index == 0:
            true_range = candle.high - candle.low
        else:
            previous_close = candles[index - 1].close

            true_range = max(
                candle.high - candle.low,
                abs(candle.high - previous_close),
                abs(candle.low - previous_close),
            )

        true_ranges.append(true_range)

    if len(true_ranges) < period:
        return None

    # Wilder's initial ATR is the simple average of the first
    # period true ranges, followed by Wilder smoothing.
    value = sum(true_ranges[:period]) / period

    for true_range in true_ranges[period:]:
        value = (
            value * (period - 1) + true_range
        ) / period

    return value


def opening_range(
    candles: Iterable[Candle],
    session_date: date,
) -> tuple[float, float] | None:
    """Return the 09:15–09:30 IST opening range.

    All 15 one-minute candles from 09:15 through 09:29
    must be present. No missing candles are fabricated.
    """

    session_candles = _validate_candles(
        candle
        for candle in candles
        if candle.timestamp.date() == session_date
        and time(9, 15) <= candle.timestamp.time() < time(9, 30)
    )

    expected_times = {
        datetime.combine(
            session_date,
            time(9, 15),
        ).replace(tzinfo=session_candles[0].timestamp.tzinfo)
        + timedelta(minutes=minute)
        for minute in range(15)
    } if session_candles else set()

    actual_times = {
        candle.timestamp for candle in session_candles
    }

    if actual_times != expected_times:
        return None

    return (
        max(candle.high for candle in session_candles),
        min(candle.low for candle in session_candles),
    )


def calculate_indicators(
    candles: Iterable[Candle],
    session_date: date,
) -> IndicatorSnapshot | None:
    """Calculate indicators from actual completed candles.

    The caller must supply completed candles only. This function
    does not create missing candles or use an unfinished candle.
    """

    ordered = _validate_candles(candles)

    if not ordered:
        return None

    closes = [candle.close for candle in ordered]

    range_values = opening_range(ordered, session_date)

    return IndicatorSnapshot(
        as_of=ordered[-1].timestamp,
        ema9=_ema(closes, 9),
        ema21=_ema(closes, 21),
        rsi14=_rsi(closes, 14),
        atr14=_atr(ordered, 14),
        opening_range_high=(
            range_values[0] if range_values is not None else None
        ),
        opening_range_low=(
            range_values[1] if range_values is not None else None
        ),
    )