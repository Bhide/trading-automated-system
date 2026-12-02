
from __future__ import annotations

from copy import deepcopy
from threading import RLock
from typing import Any


class MarketState:
    """Thread-safe storage for the latest market tick per instrument."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._ticks: dict[int, dict[str, Any]] = {}

    def update(self, instrument_token: int, tick: dict[str, Any]) -> None:
        if isinstance(instrument_token, bool) or not isinstance(
            instrument_token, int
        ):
            raise ValueError("Instrument token must be an integer")

        if instrument_token <= 0:
            raise ValueError("Instrument token must be positive")

        if not isinstance(tick, dict):
            raise ValueError("Tick must be a dictionary")

        tick_copy = deepcopy(tick)

        with self._lock:
            self._ticks[instrument_token] = tick_copy

    def get(self, instrument_token: int) -> dict[str, Any] | None:
        with self._lock:
            tick = self._ticks.get(instrument_token)

            if tick is None:
                return None

            return deepcopy(tick)

    def snapshot(self) -> dict[int, dict[str, Any]]:
        with self._lock:
            return deepcopy(self._ticks)

    def remove(self, instrument_token: int) -> None:
        with self._lock:
            self._ticks.pop(instrument_token, None)

    def clear(self) -> None:
        with self._lock:
            self._ticks.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._ticks)
