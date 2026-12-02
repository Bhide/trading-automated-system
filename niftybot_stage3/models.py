from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

NewsRisk = Literal["normal", "elevated", "severe", "unknown"]
OptionType = Literal["CE", "PE"]


@dataclass(frozen=True)
class OptionQuote:
    instrument_token: int
    symbol: str
    strike: float
    option_type: OptionType
    expiry: date
    last_price: float | None
    bid: float | None
    ask: float | None
    volume: int | None
    oi: int | None
    oi_change: int | None
    estimated_iv: float | None
    lot_size: int
    tick_size: float
    age_seconds: float | None


@dataclass(frozen=True)
class MarketSnapshot:
    as_of: datetime
    session_date: date
    spot_price: float | None
    spot_age_seconds: float | None
    future_price: float | None
    future_age_seconds: float | None
    future_vwap: float | None
    ema9: float | None
    ema21: float | None
    rsi14: float | None
    atr14: float | None
    opening_range_high: float | None
    opening_range_low: float | None
    local_pcr: float | None
    option_quotes: tuple[OptionQuote, ...] = field(default_factory=tuple)
    news_risk: NewsRisk = "unknown"


@dataclass(frozen=True)
class RiskState:
    session_date: date
    realized_daily_pnl: float = 0.0
    entries_today: int = 0
    open_positions: int = 0
    available_capital: float = 10_000.0
    open_position_symbols: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class EngineConfig:
    capital: float = 10_000.0
    max_risk_per_trade: float = 250.0
    max_daily_loss: float = 500.0
    max_trades_per_day: int = 2
    max_open_positions: int = 1
    max_tick_age_seconds: float = 10.0
    max_spread_pct: float = 0.05
    min_volume_lots: int = 5
    min_oi_lots: int = 20
    strike_step: float = 50.0
    stop_loss_pct: float = 0.25
    estimated_round_trip_cost_pct: float = 0.01
    entry_start_hour: int = 9
    entry_start_minute: int = 30
    entry_cutoff_hour: int = 14
    entry_cutoff_minute: int = 45
    elevated_news_requires_full_score: bool = True
    minimum_score: int = 3


@dataclass(frozen=True)
class Decision:
    status: str
    direction: str | None
    score: int
    score_max: int
    contract_symbol: str | None
    instrument_token: int | None
    strike: float | None
    option_type: str | None
    expiry: str | None
    lot_size: int | None
    quantity: int | None
    reference_entry_price: float | None
    indicative_stop_price: float | None
    estimated_debit: float | None
    estimated_max_loss: float | None
    reasons: tuple[str, ...]
    warnings: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "direction": self.direction,
            "score": self.score,
            "score_max": self.score_max,
            "contract_symbol": self.contract_symbol,
            "instrument_token": self.instrument_token,
            "strike": self.strike,
            "option_type": self.option_type,
            "expiry": self.expiry,
            "lot_size": self.lot_size,
            "quantity": self.quantity,
            "reference_entry_price": self.reference_entry_price,
            "indicative_stop_price": self.indicative_stop_price,
            "estimated_debit": self.estimated_debit,
            "estimated_max_loss": self.estimated_max_loss,
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
        }
