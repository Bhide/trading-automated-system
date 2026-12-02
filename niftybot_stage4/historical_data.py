
from __future__ import annotations

from datetime import datetime, timedelta

from niftybot_stage4.candles import Candle


IST_OFFSET = timedelta(hours=5, minutes=30)


class HistoricalDataError(Exception):
    """Raised when historical market data is invalid or unavailable."""


def _validate_datetime(value: datetime, name: str) -> None:
    if not isinstance(value, datetime):
        raise ValueError(f"{name} must be a datetime")

    if value.tzinfo is None or value.utcoffset() != IST_OFFSET:
        raise ValueError(f"{name} must be timezone-aware IST")


def fetch_completed_candles(
    kite,
    instrument_token: int,
    from_datetime: datetime,
    to_datetime: datetime,
    as_of: datetime,
) -> list[Candle]:
    """
    Fetch historical one-minute candles and retain completed candles only.

    A candle labelled 09:15 represents the interval 09:15–09:16.
    It is included only when that complete interval has elapsed.
    """

    if (
        isinstance(instrument_token, bool)
        or not isinstance(instrument_token, int)
        or instrument_token <= 0
    ):
        raise ValueError("Instrument token must be a positive integer")

    _validate_datetime(from_datetime, "from_datetime")
    _validate_datetime(to_datetime, "to_datetime")
    _validate_datetime(as_of, "as_of")

    if from_datetime >= to_datetime:
        raise ValueError("from_datetime must be before to_datetime")

    if from_datetime > as_of:
        raise ValueError("from_datetime cannot be in the future")

    try:
        rows = kite.historical_data(
            instrument_token=instrument_token,
            from_date=from_datetime,
            to_date=to_datetime,
            interval="minute",
            continuous=False,
            oi=False,
        )
    except Exception as exc:
        raise HistoricalDataError(
            f"Kite historical-data request failed: {exc}"
        ) from exc

    if not isinstance(rows, list):
        raise HistoricalDataError(
            "Kite returned an unexpected historical-data response"
        )

    candles: list[Candle] = []

    for row in rows:
        if not isinstance(row, dict):
            raise HistoricalDataError("Invalid candle record returned by Kite")

        try:
            timestamp = row["date"]

            if not isinstance(timestamp, datetime):
                raise ValueError("Candle date is not a datetime")

            _validate_datetime(timestamp, "historical candle timestamp")

            # Exclude incomplete and future candles.
            if timestamp + timedelta(minutes=1) > as_of:
                continue

            candle = Candle(
                timestamp=timestamp,
                open=row["open"],
                high=row["high"],
                low=row["low"],
                close=row["close"],
                volume=row.get("volume"),
            )

            candles.append(candle)

        except (KeyError, TypeError, ValueError) as exc:
            raise HistoricalDataError(
                f"Invalid historical candle: {exc}"
            ) from exc

    candles.sort(key=lambda candle: candle.timestamp)

    timestamps = [c.timestamp for c in candles]

    if len(timestamps) != len(set(timestamps)):
        raise HistoricalDataError(
            "Kite returned duplicate candle timestamps"
        )

    return candles
