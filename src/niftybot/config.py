from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from dotenv import load_dotenv


def _decimal_env(name: str, default: str) -> Decimal:
    try:
        value = Decimal(os.getenv(name, default).strip())
    except InvalidOperation as exc:
        raise ValueError(f"{name} must be a valid decimal number") from exc
    if not value.is_finite():
        raise ValueError(f"{name} must be finite")
    return value


def _int_env(name: str, default: str) -> int:
    try:
        return int(os.getenv(name, default).strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc


def _bool_env(name: str, default: str) -> bool:
    raw = os.getenv(name, default).strip().lower()
    if raw not in {"true", "false"}:
        raise ValueError(f"{name} must be true or false")
    return raw == "true"


@dataclass(frozen=True, slots=True)
class BotConfig:
    trading_mode: str
    database_path: Path
    paper_capital: Decimal
    max_risk_per_trade: Decimal
    max_daily_loss: Decimal
    max_trades_per_day: int
    max_open_positions: int
    max_consecutive_losses: int
    max_tick_age_seconds: int
    allow_expiry_day: bool
    allow_overnight: bool
    allow_averaging_down: bool

    @classmethod
    def from_env(cls, env_file: str | Path = ".env") -> "BotConfig":
        load_dotenv(dotenv_path=env_file, override=False)
        mode = os.getenv("TRADING_MODE", "paper").strip().lower()
        if mode != "paper":
            raise ValueError("This build is PAPER ONLY. Set TRADING_MODE=paper.")
        cfg = cls(
            trading_mode=mode,
            database_path=Path(os.getenv("DATABASE_PATH", "data/nifty_bot.sqlite3")),
            paper_capital=_decimal_env("PAPER_CAPITAL", "10000"),
            max_risk_per_trade=_decimal_env("MAX_RISK_PER_TRADE", "250"),
            max_daily_loss=_decimal_env("MAX_DAILY_LOSS", "500"),
            max_trades_per_day=_int_env("MAX_TRADES_PER_DAY", "2"),
            max_open_positions=_int_env("MAX_OPEN_POSITIONS", "1"),
            max_consecutive_losses=_int_env("MAX_CONSECUTIVE_LOSSES", "2"),
            max_tick_age_seconds=_int_env("MAX_TICK_AGE_SECONDS", "10"),
            allow_expiry_day=_bool_env("ALLOW_EXPIRY_DAY", "false"),
            allow_overnight=_bool_env("ALLOW_OVERNIGHT", "false"),
            allow_averaging_down=_bool_env("ALLOW_AVERAGING_DOWN", "false"),
        )
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if self.paper_capital <= 0:
            raise ValueError("PAPER_CAPITAL must be positive")
        if self.max_risk_per_trade <= 0 or self.max_daily_loss <= 0:
            raise ValueError("Risk limits must be positive")
        if self.max_risk_per_trade > self.max_daily_loss:
            raise ValueError("Per-trade risk cannot exceed the daily loss limit")
        if self.max_daily_loss >= self.paper_capital:
            raise ValueError("Daily loss limit must be below paper capital")
        if self.max_trades_per_day < 1:
            raise ValueError("MAX_TRADES_PER_DAY must be at least 1")
        if self.max_open_positions != 1:
            raise ValueError("Stage 1 supports exactly one concurrent paper position")
        if self.max_consecutive_losses < 1 or self.max_tick_age_seconds < 1:
            raise ValueError("Loss lockout and tick-age limits must be positive")
        if self.allow_expiry_day or self.allow_overnight or self.allow_averaging_down:
            raise ValueError("Expiry-day entries, overnight positions and averaging down are disabled")
