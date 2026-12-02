
from datetime import datetime, timedelta, timezone

import pytest

from niftybot_stage4.live_candles import LiveCandleBuilder


IST = timezone(timedelta(hours=5, minutes=30))


def tick_time(minute, second=0):
    return datetime(
        2026, 11, 27, 9, 15, second, tzinfo=IST
    ) + timedelta(minutes=minute)


def test_first_tick_starts_candle():
    builder = LiveCandleBuilder()

    result = builder.update(100.0, tick_time(0))

    assert result is None


def test_multiple_ticks_build_correct_ohlc():
    builder = LiveCandleBuilder()

    builder.update(100.0, tick_time(0, 5))
    builder.update(105.0, tick_time(0, 15))
    builder.update(98.0, tick_time(0, 30))
    builder.update(103.0, tick_time(0, 50))

    result = builder.update(110.0, tick_time(1, 0))

    assert result.timestamp == tick_time(0)
    assert result.open == 100.0
    assert result.high == 105.0
    assert result.low == 98.0
    assert result.close == 103.0


def test_new_minute_finalizes_previous_candle():
    builder = LiveCandleBuilder()

    builder.update(100.0, tick_time(0))
    result = builder.update(101.0, tick_time(1))

    assert result is not None
    assert result.timestamp == tick_time(0)


def test_missing_minutes_are_not_fabricated():
    builder = LiveCandleBuilder()

    builder.update(100.0, tick_time(0))
    result = builder.update(105.0, tick_time(3))

    assert result.timestamp == tick_time(0)

    # The new current candle belongs to minute 3.
    next_result = builder.update(106.0, tick_time(4))

    assert next_result.timestamp == tick_time(3)


def test_out_of_order_tick_is_rejected():
    builder = LiveCandleBuilder()

    builder.update(100.0, tick_time(2))

    with pytest.raises(ValueError, match="Out-of-order"):
        builder.update(101.0, tick_time(1))


@pytest.mark.parametrize("price", [0, -1, float("nan"), float("inf"), True])
def test_invalid_prices_are_rejected(price):
    builder = LiveCandleBuilder()

    with pytest.raises(ValueError, match="positive finite"):
        builder.update(price, tick_time(0))


def test_naive_timestamp_is_rejected():
    builder = LiveCandleBuilder()

    with pytest.raises(ValueError, match="timezone-aware IST"):
        builder.update(
            100.0,
            datetime(2026, 11, 27, 9, 15),
        )


def test_flush_does_not_finalize_incomplete_minute():
    builder = LiveCandleBuilder()

    builder.update(100.0, tick_time(0, 30))

    result = builder.flush(tick_time(0, 59))

    assert result is None


def test_flush_finalizes_completed_minute():
    builder = LiveCandleBuilder()

    builder.update(100.0, tick_time(0, 30))

    result = builder.flush(tick_time(1, 0))

    assert result is not None
    assert result.timestamp == tick_time(0)
    assert result.open == 100.0
    assert result.high == 100.0
    assert result.low == 100.0
    assert result.close == 100.0


def test_flush_clears_current_candle():
    builder = LiveCandleBuilder()

    builder.update(100.0, tick_time(0, 30))
    builder.flush(tick_time(1, 0))

    result = builder.flush(tick_time(2, 0))

    assert result is None

def test_out_of_order_tick_within_same_minute_is_rejected():
    builder = LiveCandleBuilder()

    builder.update(100.0, tick_time(0, 30))

    with pytest.raises(ValueError, match="Out-of-order"):
        builder.update(101.0, tick_time(0, 20))
