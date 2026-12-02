
from datetime import date, datetime, timedelta, timezone

import pytest

from niftybot_stage4.historical_data import (
    HistoricalDataError,
    fetch_completed_candles,
)


IST = timezone(timedelta(hours=5, minutes=30))

START = datetime(2026, 11, 27, 9, 15, tzinfo=IST)
END = datetime(2026, 11, 27, 9, 20, tzinfo=IST)


class FakeKite:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def historical_data(self, **kwargs):
        self.calls.append(kwargs)
        return self.rows


def make_row(minute):
    return {
        "date": START + timedelta(minutes=minute),
        "open": 100.0,
        "high": 102.0,
        "low": 99.0,
        "close": 101.0,
        "volume": 0,
    }


def test_fetches_completed_candles():
    kite = FakeKite([
        make_row(0),
        make_row(1),
        make_row(2),
    ])

    result = fetch_completed_candles(
        kite,
        256265,
        START,
        END,
        START + timedelta(minutes=3),
    )

    assert len(result) == 3
    assert result[0].timestamp == START
    assert result[-1].timestamp == START + timedelta(minutes=2)


def test_excludes_incomplete_candle():
    kite = FakeKite([
        make_row(0),
        make_row(1),
        make_row(2),
    ])

    result = fetch_completed_candles(
        kite,
        256265,
        START,
        END,
        START + timedelta(minutes=2, seconds=30),
    )

    assert len(result) == 2


def test_excludes_future_candle():
    kite = FakeKite([
        make_row(0),
        make_row(1),
    ])

    result = fetch_completed_candles(
        kite,
        256265,
        START,
        END,
        START + timedelta(minutes=1),
    )

    assert len(result) == 1


def test_rejects_duplicate_timestamps():
    kite = FakeKite([
        make_row(0),
        make_row(0),
    ])

    with pytest.raises(HistoricalDataError, match="duplicate"):
        fetch_completed_candles(
            kite, 256265, START, END,
            START + timedelta(minutes=2),
        )


def test_rejects_invalid_ohlc():
    row = make_row(0)
    row["high"] = 90.0

    kite = FakeKite([row])

    with pytest.raises(HistoricalDataError, match="Invalid historical candle"):
        fetch_completed_candles(
            kite, 256265, START, END,
            START + timedelta(minutes=2),
        )


def test_rejects_invalid_instrument_token():
    kite = FakeKite([])

    with pytest.raises(ValueError, match="Instrument token"):
        fetch_completed_candles(
            kite, 0, START, END,
            START + timedelta(minutes=2),
        )


def test_rejects_naive_datetime():
    kite = FakeKite([])

    with pytest.raises(ValueError, match="timezone-aware IST"):
        fetch_completed_candles(
            kite,
            256265,
            datetime(2026, 11, 27, 9, 15),
            END,
            START + timedelta(minutes=2),
        )


def test_rejects_reversed_date_range():
    kite = FakeKite([])

    with pytest.raises(ValueError, match="before"):
        fetch_completed_candles(
            kite,
            256265,
            END,
            START,
            END + timedelta(minutes=1),
        )


def test_kite_api_failure_is_wrapped():
    class BrokenKite:
        def historical_data(self, **kwargs):
            raise RuntimeError("API unavailable")

    with pytest.raises(HistoricalDataError, match="historical-data request failed"):
        fetch_completed_candles(
            BrokenKite(),
            256265,
            START,
            END,
            START + timedelta(minutes=2),
        )


def test_uses_one_minute_interval():
    kite = FakeKite([make_row(0)])

    fetch_completed_candles(
        kite,
        256265,
        START,
        END,
        START + timedelta(minutes=2),
    )

    assert kite.calls[0]["interval"] == "minute"
    assert kite.calls[0]["continuous"] is False
    assert kite.calls[0]["oi"] is False
