
from __future__ import annotations

from datetime import datetime, timedelta

import math
from threading import RLock

from niftybot_stage4.candles import Candle, IST_OFFSET


class LiveCandleBuilder:
    """
    Builds one-minute OHLC candles from live spot-price ticks.

    Timestamps represent local receipt time in IST.
    A candle is emitted only when a tick arrives in a later minute.
    Missing minutes are never filled artificially.
    """

    def __init__(self) -> None:
        self._last_received_at: datetime | None = None
        self._lock = RLock()
        self._current_minute: datetime | None = None
        self._open: float | None = None
        self._high: float | None = None
        self._low: float | None = None
        self._close: float | None = None

    @staticmethod
    def _validate_tick(price: float, received_at: datetime) -> None:
        if not isinstance(received_at, datetime):
            raise ValueError("Tick timestamp must be a datetime")

        if (
            received_at.tzinfo is None
            or received_at.utcoffset() != IST_OFFSET
        ):
            raise ValueError("Tick timestamp must use timezone-aware IST")

        if (
            isinstance(price, bool)
            or not isinstance(price, (int, float))
            or not math.isfinite(float(price))
            or price <= 0
        ):
            raise ValueError("Tick price must be a positive finite number")

    @staticmethod
    def _minute_start(timestamp: datetime) -> datetime:
        return timestamp.replace(second=0, microsecond=0)

    def update(
        self,
        price: float,
        received_at: datetime,
    ) -> Candle | None:
        """
        Add a spot tick.

        Returns a completed candle when the minute changes.
        Otherwise returns None.
        """

        self._validate_tick(price, received_at)

        price = float(price)
        minute = self._minute_start(received_at)

        with self._lock:
            if (
                self._last_received_at is not None
                and received_at < self._last_received_at
            ):
                raise ValueError("Out-of-order tick received")

            self._last_received_at = received_at

            if self._current_minute is None:
                self._start_minute(minute, price)
                return None

            if minute == self._current_minute:
                self._high = max(self._high, price)
                self._low = min(self._low, price)
                self._close = price
                return None

            completed = Candle(
                timestamp=self._current_minute,
                open=self._open,
                high=self._high,
                low=self._low,
                close=self._close,
            )

            self._start_minute(minute, price)

            return completed

    def _start_minute(
        self,
        minute: datetime,
        price: float,
    ) -> None:
        self._current_minute = minute
        self._open = price
        self._high = price
        self._low = price
        self._close = price

    def flush(self, as_of: datetime) -> Candle | None:
        """
        Finalize the current candle only if its minute has ended.

        This is useful during controlled shutdown.
        """

        if (
            not isinstance(as_of, datetime)
            or as_of.tzinfo is None
            or as_of.utcoffset() != IST_OFFSET
        ):
            raise ValueError("as_of must use timezone-aware IST")

        with self._lock:
            if self._current_minute is None:
                return None

            if as_of < self._current_minute + timedelta(minutes=1):
                return None

            completed = Candle(
                timestamp=self._current_minute,
                open=self._open,
                high=self._high,
                low=self._low,
                close=self._close,
            )

            self._current_minute = None
            self._open = None
            self._high = None
            self._low = None
            self._close = None

            return completed
