from datetime import date, datetime, timedelta, timezone

import pytest

from niftybot_stage4.candles import (
    Candle,
    calculate_indicators,
    opening_range,
)


IST = timezone(timedelta(hours=5, minutes=30))
SESSION = date(2026, 11, 27)


def make_candle(minute, open_price=100.0, high=102.0,
                low=99.0, close=101.0):
    timestamp = datetime(
        2026, 11, 27, 9, 15, tzinfo=IST
    ) + timedelta(minutes=minute)

    return Candle(
        timestamp=timestamp,
        open=open_price,
        high=max(high, open_price, close),
        low=min(low, open_price, close),
        close=close,
    )


def test_ema_values_are_calculated():
    candles = [
        make_candle(i, close=100.0 + i)
        for i in range(30)
    ]

    result = calculate_indicators(candles, SESSION)

    assert result.ema9 is not None
    assert result.ema21 is not None
    assert result.ema9 > result.ema21


def test_rsi_is_100_for_continuous_rise():
    candles = [
        make_candle(i, close=100.0 + i)
        for i in range(30)
    ]

    result = calculate_indicators(candles, SESSION)

    assert result.rsi14 == pytest.approx(100.0)


def test_rsi_is_50_for_flat_prices():
    candles = [
        make_candle(i, open_price=100.0, high=101.0,
                    low=99.0, close=100.0)
        for i in range(30)
    ]

    result = calculate_indicators(candles, SESSION)

    assert result.rsi14 == pytest.approx(50.0)


def test_atr_is_calculated():
    candles = [
        make_candle(i, open_price=100.0, high=102.0,
                    low=99.0, close=101.0)
        for i in range(30)
    ]

    result = calculate_indicators(candles, SESSION)

    assert result.atr14 is not None
    assert result.atr14 > 0


def test_opening_range_uses_15_candles():
    candles = [
        make_candle(
            i,
            high=110.0 + i,
            low=90.0 - i,
        )
        for i in range(15)
    ]

    result = opening_range(candles, SESSION)

    assert result == (124.0, 76.0)


def test_missing_opening_range_candle_returns_none():
    candles = [
        make_candle(i)
        for i in range(15)
        if i != 7
    ]

    assert opening_range(candles, SESSION) is None


def test_insufficient_history_returns_none():
    candles = [
        make_candle(i)
        for i in range(10)
    ]

    result = calculate_indicators(candles, SESSION)

    assert result.ema9 is not None
    assert result.ema21 is None
    assert result.rsi14 is None
    assert result.atr14 is None


def test_duplicate_timestamps_are_rejected():
    candle = make_candle(0)

    with pytest.raises(ValueError, match="Duplicate"):
        calculate_indicators(
            [candle, candle],
            SESSION,
        )


def test_naive_timestamp_is_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        Candle(
            timestamp=datetime(2026, 11, 27, 9, 15),
            open=100.0,
            high=102.0,
            low=99.0,
            close=101.0,
        )