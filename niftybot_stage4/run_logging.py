"""Per-run file logging and rate-limited paper-runtime status messages."""
from __future__ import annotations

import logging
from pathlib import Path
import time
from typing import Callable


class RunLogSession:
    """Attach a new exclusive log file to the root logger for one run."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handler = logging.FileHandler(self.path, mode="x", encoding="utf-8")
        self.handler.setLevel(logging.INFO)
        self.handler.setFormatter(logging.Formatter(
            "%(asctime)s | %(levelname)s | %(message)s"
        ))
        self.root = logging.getLogger()
        self.previous_root_level = self.root.level
        self.root.setLevel(min(self.root.level, logging.INFO))
        self.root.addHandler(self.handler)
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self.root.removeHandler(self.handler)
        self.handler.flush()
        self.handler.close()
        self.root.setLevel(self.previous_root_level)
        self._closed = True


class RateLimitedRuntimeLogger:
    """Log runtime status changes and a periodic heartbeat, not every cycle."""

    def __init__(self, logger: logging.Logger, *, min_interval: float = 5.0,
                 heartbeat: float = 60.0,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        if min_interval <= 0 or heartbeat < min_interval:
            raise ValueError("heartbeat must be at least the positive minimum interval")
        self.logger = logger
        self.min_interval = min_interval
        self.heartbeat = heartbeat
        self.monotonic = monotonic
        self._last_status: str | None = None
        self._last_logged_at: float | None = None

    def __call__(self, result) -> None:
        now = self.monotonic()
        changed = result.status != self._last_status
        elapsed = now - self._last_logged_at if self._last_logged_at is not None else None
        if elapsed is not None:
            if changed and elapsed < self.min_interval:
                return
            if not changed and elapsed < self.heartbeat:
                return
        self.logger.info("Paper runtime cycle: %s | %s", result.status, result.message)
        self._last_status = result.status
        self._last_logged_at = now
