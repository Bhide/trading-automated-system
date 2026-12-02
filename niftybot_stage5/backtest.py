"""Chronological offline backtesting through the existing paper runtime.

The runner only accepts supplied snapshots and creates its paper database in a
private temporary directory. It never connects to Kite and exposes no database
path parameter that could target an existing account.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, fields
from datetime import date, datetime, timedelta
import json
import math
from pathlib import Path
import tempfile
import threading
from typing import Iterable, Iterator

from niftybot_stage3.models import MarketSnapshot, OptionQuote
from niftybot_stage4.database import PaperDatabase
from niftybot_stage4.paper_engine import PaperConfig, PaperEngine
from niftybot_stage4.paper_runtime import PaperRuntime


SCHEMA_VERSION = 1
INITIAL_CAPITAL = 10_000.0


@dataclass(frozen=True)
class BacktestFrame:
    """One timestamped strategy input and the feed state observed at that time."""

    snapshot: MarketSnapshot
    feed_connected: bool


@dataclass(frozen=True)
class BacktestResult:
    snapshots_processed: int
    session_days: tuple[date, ...]
    first_as_of: datetime
    last_as_of: datetime
    initial_capital: float
    ending_cash: float
    realised_pnl: float
    closed_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float | None
    profit_factor: float | None
    max_drawdown: float
    max_drawdown_pct: float
    strategy_config: dict
    execution_config: dict
    unresolved_open_position: dict | None
    status_counts: dict[str, int]
    trades: tuple[dict, ...]

    def to_dict(self) -> dict:
        return {
            "snapshots_processed": self.snapshots_processed,
            "session_days": [day.isoformat() for day in self.session_days],
            "first_as_of": self.first_as_of.isoformat(),
            "last_as_of": self.last_as_of.isoformat(),
            "initial_capital": self.initial_capital,
            "ending_cash": self.ending_cash,
            "realised_pnl": self.realised_pnl,
            "closed_trades": self.closed_trades,
            "winning_trades": self.winning_trades,
            "losing_trades": self.losing_trades,
            "win_rate": self.win_rate,
            "profit_factor": self.profit_factor,
            "max_drawdown": self.max_drawdown,
            "max_drawdown_pct": self.max_drawdown_pct,
            "strategy_config": dict(self.strategy_config),
            "execution_config": dict(self.execution_config),
            "unresolved_open_position": self.unresolved_open_position,
            "status_counts": dict(self.status_counts),
            "trades": list(self.trades),
        }


@dataclass(frozen=True)
class OutOfSampleResult:
    split_date: date
    in_sample: BacktestResult
    out_of_sample: BacktestResult

    def to_dict(self) -> dict:
        return {
            "split_date": self.split_date.isoformat(),
            "method": "strict chronological session-date split; fixed strategy and risk settings",
            "in_sample": self.in_sample.to_dict(),
            "out_of_sample": self.out_of_sample.to_dict(),
        }


def _validate_frame(frame: BacktestFrame, previous: datetime | None) -> datetime:
    if not isinstance(frame, BacktestFrame):
        raise ValueError("Every input row must be a BacktestFrame")
    if type(frame.feed_connected) is not bool:
        raise ValueError("feed_connected must be a boolean")
    snapshot = frame.snapshot
    if not isinstance(snapshot, MarketSnapshot):
        raise ValueError("frame.snapshot must be a MarketSnapshot")
    stamp = snapshot.as_of
    if not isinstance(stamp, datetime) or stamp.tzinfo is None or stamp.utcoffset() != timedelta(hours=5, minutes=30):
        raise ValueError("Snapshot as_of must be a timezone-aware IST datetime")
    if not isinstance(snapshot.session_date, date) or isinstance(snapshot.session_date, datetime):
        raise ValueError("Snapshot session_date must be a date")
    if stamp.date() != snapshot.session_date:
        raise ValueError("Snapshot as_of date must match session_date")
    if snapshot.news_risk not in {"normal", "elevated", "severe", "unknown"}:
        raise ValueError("news_risk must be normal, elevated, severe, or unknown")
    numeric_snapshot_fields = (
        "spot_price", "spot_age_seconds", "future_price", "future_age_seconds",
        "future_vwap", "ema9", "ema21", "rsi14", "atr14",
        "opening_range_high", "opening_range_low", "local_pcr",
    )
    for name in numeric_snapshot_fields:
        value = getattr(snapshot, name)
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            raise ValueError(f"Snapshot {name} must be finite numeric data or None")
    if snapshot.spot_age_seconds is not None and snapshot.spot_age_seconds < 0:
        raise ValueError("spot_age_seconds cannot be negative")
    if snapshot.future_age_seconds is not None and snapshot.future_age_seconds < 0:
        raise ValueError("future_age_seconds cannot be negative")
    if not isinstance(snapshot.option_quotes, tuple):
        raise ValueError("option_quotes must be a tuple")
    for quote in snapshot.option_quotes:
        if not isinstance(quote, OptionQuote):
            raise ValueError("Every option quote must be an OptionQuote")
        if isinstance(quote.instrument_token, bool) or not isinstance(quote.instrument_token, int) or quote.instrument_token <= 0:
            raise ValueError("Option instrument_token must be a positive integer")
        if not isinstance(quote.symbol, str) or not quote.symbol.strip():
            raise ValueError("Option symbol must be a non-empty string")
        if quote.option_type not in {"CE", "PE"}:
            raise ValueError("Option type must be CE or PE")
        if not isinstance(quote.expiry, date) or isinstance(quote.expiry, datetime):
            raise ValueError("Option expiry must be a date")
        if isinstance(quote.lot_size, bool) or not isinstance(quote.lot_size, int) or quote.lot_size <= 0:
            raise ValueError("Option lot_size must be a positive integer")
        quote_numbers = ("strike", "tick_size", "last_price", "bid", "ask", "volume", "oi", "oi_change", "estimated_iv", "age_seconds")
        for name in quote_numbers:
            value = getattr(quote, name)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
            ):
                raise ValueError(f"Option {name} must be finite numeric data or None")
        if quote.strike <= 0 or quote.tick_size <= 0:
            raise ValueError("Option strike and tick_size must be positive")
        if quote.age_seconds is not None and quote.age_seconds < 0:
            raise ValueError("Option age_seconds cannot be negative")
        for name in ("volume", "oi", "oi_change"):
            value = getattr(quote, name)
            if value is not None and (not float(value).is_integer() or value < 0):
                raise ValueError(f"Option {name} must be a non-negative integer or None")
    if previous is not None and stamp <= previous:
        raise ValueError("Snapshots must be strictly chronological with no duplicate timestamps")
    return stamp


def _metrics(trades: list[dict]) -> tuple[int, int, float | None, float | None, float, float]:
    pnl_values = [float(trade["net_pnl"]) for trade in trades]
    wins = sum(value > 0 for value in pnl_values)
    losses = sum(value < 0 for value in pnl_values)
    win_rate = wins / len(pnl_values) if pnl_values else None
    winning_total = sum(value for value in pnl_values if value > 0)
    losing_total = sum(value for value in pnl_values if value < 0)
    profit_factor = winning_total / abs(losing_total) if losing_total < 0 else None

    equity = INITIAL_CAPITAL
    peak = equity
    max_drawdown = 0.0
    max_drawdown_pct = 0.0
    for value in pnl_values:
        equity += value
        peak = max(peak, equity)
        drawdown = peak - equity
        max_drawdown = max(max_drawdown, drawdown)
        if peak > 0:
            max_drawdown_pct = max(max_drawdown_pct, drawdown / peak)
    return wins, losses, win_rate, profit_factor, max_drawdown, max_drawdown_pct


def run_backtest(frames: Iterable[BacktestFrame]) -> BacktestResult:
    """Run fixed Stage 3 rules and Stage 4 paper fills over chronological data."""
    with tempfile.TemporaryDirectory(prefix="niftybot-stage5-") as temp_dir:
        database = PaperDatabase(Path(temp_dir) / "paper-backtest.sqlite3", INITIAL_CAPITAL)
        paper_config = PaperConfig(initial_capital=INITIAL_CAPITAL)
        engine = PaperEngine(database, paper_config)
        runtime = PaperRuntime(database, engine)
        statuses: Counter[str] = Counter()
        days: set[date] = set()
        previous: datetime | None = None
        first: datetime | None = None
        last: datetime | None = None
        count = 0

        for frame in frames:
            stamp = _validate_frame(frame, previous)
            previous = stamp
            first = first or stamp
            last = stamp
            days.add(frame.snapshot.session_date)
            result = runtime.process_snapshot(
                frame.snapshot,
                feed_connected=frame.feed_connected,
            )
            statuses[result.status] += 1
            count += 1

        if count == 0 or first is None or last is None:
            raise ValueError("At least one historical snapshot is required")

        trades = tuple(database.list_trades())
        account = database.get_account()
        open_position = database.get_open_position()
        wins, losses, win_rate, profit_factor, max_dd, max_dd_pct = _metrics(list(trades))
        return BacktestResult(
            snapshots_processed=count,
            session_days=tuple(sorted(days)),
            first_as_of=first,
            last_as_of=last,
            initial_capital=INITIAL_CAPITAL,
            ending_cash=float(account["cash_balance"]),
            realised_pnl=float(account["realised_pnl"]),
            closed_trades=len(trades),
            winning_trades=wins,
            losing_trades=losses,
            win_rate=win_rate,
            profit_factor=profit_factor,
            max_drawdown=max_dd,
            max_drawdown_pct=max_dd_pct,
            strategy_config=asdict(runtime.cfg.engine_config),
            execution_config={
                "entry_reference": "option ask",
                "exit_reference": "option bid",
                "slippage_ticks_each_side": engine.cfg.slippage_ticks,
                "brokerage_per_order": engine.cfg.brokerage_per_order,
                "max_quote_age_seconds": engine.cfg.max_quote_age_seconds,
                "initial_capital": engine.cfg.initial_capital,
                "max_risk_per_trade": engine.cfg.max_risk_per_trade,
                "max_daily_loss": engine.cfg.max_daily_loss,
                "max_trades_per_day": engine.cfg.max_trades_per_day,
                "max_open_positions": engine.cfg.max_open_positions,
                "charge_rates": {
                    item.name: str(getattr(engine.charge_rates, item.name))
                    for item in fields(engine.charge_rates)
                },
            },
            unresolved_open_position=open_position,
            status_counts=dict(sorted(statuses.items())),
            trades=trades,
        )


def run_out_of_sample(
    frames: Iterable[BacktestFrame], split_date: date
) -> OutOfSampleResult:
    """Evaluate separate pre/post-cutoff runs; test data cannot affect training."""
    if not isinstance(split_date, date) or isinstance(split_date, datetime):
        raise ValueError("split_date must be a date")
    in_sample: list[BacktestFrame] = []
    out_of_sample: list[BacktestFrame] = []
    previous: datetime | None = None
    for frame in frames:
        stamp = _validate_frame(frame, previous)
        previous = stamp
        (in_sample if frame.snapshot.session_date < split_date else out_of_sample).append(frame)
    if not in_sample:
        raise ValueError("No in-sample sessions occur before split_date")
    if not out_of_sample:
        raise ValueError("No out-of-sample sessions occur on or after split_date")
    return OutOfSampleResult(
        split_date=split_date,
        in_sample=run_backtest(in_sample),
        out_of_sample=run_backtest(out_of_sample),
    )


def _parse_snapshot(data: dict) -> MarketSnapshot:
    if not isinstance(data, dict):
        raise ValueError("snapshot must be an object")
    required_snapshot_fields = {
        "as_of", "session_date", "spot_price", "spot_age_seconds",
        "future_price", "future_age_seconds", "future_vwap", "ema9", "ema21",
        "rsi14", "atr14", "opening_range_high", "opening_range_low",
        "local_pcr", "option_quotes", "news_risk",
    }
    if not required_snapshot_fields.issubset(data):
        missing = sorted(required_snapshot_fields - set(data))
        raise ValueError(f"snapshot is missing fields: {', '.join(missing)}")
    try:
        stamp = datetime.fromisoformat(data["as_of"])
        session = date.fromisoformat(data["session_date"])
        raw_quotes = data["option_quotes"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("snapshot requires valid as_of, session_date, and option_quotes") from exc
    if not isinstance(raw_quotes, list):
        raise ValueError("option_quotes must be an array")
    quotes = []
    for raw in raw_quotes:
        if not isinstance(raw, dict):
            raise ValueError("Each option quote must be an object")
        required_quote_fields = {
            "instrument_token", "symbol", "strike", "option_type", "expiry",
            "last_price", "bid", "ask", "volume", "oi", "oi_change",
            "estimated_iv", "lot_size", "tick_size", "age_seconds",
        }
        if not required_quote_fields.issubset(raw):
            raise ValueError("Option quote is missing schema fields")
        try:
            expiry = date.fromisoformat(raw["expiry"])
            quotes.append(OptionQuote(
                instrument_token=raw["instrument_token"],
                symbol=raw["symbol"],
                strike=raw["strike"],
                option_type=raw["option_type"],
                expiry=expiry,
                last_price=raw.get("last_price"),
                bid=raw.get("bid"),
                ask=raw.get("ask"),
                volume=raw.get("volume"),
                oi=raw.get("oi"),
                oi_change=raw.get("oi_change"),
                estimated_iv=raw.get("estimated_iv"),
                lot_size=raw["lot_size"],
                tick_size=raw["tick_size"],
                age_seconds=raw.get("age_seconds"),
            ))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Invalid option quote record") from exc
    return MarketSnapshot(
        as_of=stamp,
        session_date=session,
        spot_price=data.get("spot_price"),
        spot_age_seconds=data.get("spot_age_seconds"),
        future_price=data.get("future_price"),
        future_age_seconds=data.get("future_age_seconds"),
        future_vwap=data.get("future_vwap"),
        ema9=data.get("ema9"),
        ema21=data.get("ema21"),
        rsi14=data.get("rsi14"),
        atr14=data.get("atr14"),
        opening_range_high=data.get("opening_range_high"),
        opening_range_low=data.get("opening_range_low"),
        local_pcr=data.get("local_pcr"),
        option_quotes=tuple(quotes),
        news_risk=data.get("news_risk", "unknown"),
    )


def load_jsonl(path: str | Path) -> Iterator[BacktestFrame]:
    """Read version-1 JSONL frames without touching any project database."""
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                if (not isinstance(record, dict)
                        or type(record.get("schema_version")) is not int
                        or record.get("schema_version") != SCHEMA_VERSION):
                    raise ValueError("unsupported or missing schema_version")
                if type(record.get("feed_connected")) is not bool:
                    raise ValueError("feed_connected must be a boolean")
                snapshot = _parse_snapshot(record.get("snapshot"))
                frame = BacktestFrame(snapshot, record.get("feed_connected"))
                _validate_frame(frame, None)
                yield frame
            except (json.JSONDecodeError, TypeError, ValueError) as exc:
                raise ValueError(f"Invalid backtest JSONL row {line_number}: {exc}") from exc


def _snapshot_record(snapshot: MarketSnapshot) -> dict:
    return {
        "as_of": snapshot.as_of.isoformat(),
        "session_date": snapshot.session_date.isoformat(),
        "spot_price": snapshot.spot_price,
        "spot_age_seconds": snapshot.spot_age_seconds,
        "future_price": snapshot.future_price,
        "future_age_seconds": snapshot.future_age_seconds,
        "future_vwap": snapshot.future_vwap,
        "ema9": snapshot.ema9,
        "ema21": snapshot.ema21,
        "rsi14": snapshot.rsi14,
        "atr14": snapshot.atr14,
        "opening_range_high": snapshot.opening_range_high,
        "opening_range_low": snapshot.opening_range_low,
        "local_pcr": snapshot.local_pcr,
        "news_risk": snapshot.news_risk,
        "option_quotes": [
            {
                "instrument_token": q.instrument_token,
                "symbol": q.symbol,
                "strike": q.strike,
                "option_type": q.option_type,
                "expiry": q.expiry.isoformat(),
                "last_price": q.last_price,
                "bid": q.bid,
                "ask": q.ask,
                "volume": q.volume,
                "oi": q.oi,
                "oi_change": q.oi_change,
                "estimated_iv": q.estimated_iv,
                "lot_size": q.lot_size,
                "tick_size": q.tick_size,
                "age_seconds": q.age_seconds,
            }
            for q in snapshot.option_quotes
        ],
    }


def write_jsonl(frames: Iterable[BacktestFrame], path: str | Path) -> None:
    """Write the explicit version-1 input format; caller chooses the output path."""
    previous: datetime | None = None
    with Path(path).open("x", encoding="utf-8", newline="\n") as handle:
        for frame in frames:
            previous = _validate_frame(frame, previous)
            record = {
                "schema_version": SCHEMA_VERSION,
                "feed_connected": frame.feed_connected,
                "snapshot": _snapshot_record(frame.snapshot),
            }
            handle.write(json.dumps(record, allow_nan=False, separators=(",", ":")) + "\n")


class JsonlSnapshotRecorder:
    """Append Stage 5 snapshots to a new file, refusing to overwrite any path."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._handle = self.path.open("x", encoding="utf-8", newline="\n")
        self._previous: datetime | None = None
        self._lock = threading.Lock()
        self._closed = False

    def record(self, snapshot: MarketSnapshot, feed_connected: bool) -> None:
        frame = BacktestFrame(snapshot=snapshot, feed_connected=feed_connected)
        with self._lock:
            if self._closed:
                raise RuntimeError("snapshot recorder is closed")
            previous = _validate_frame(frame, self._previous)
            record = {
                "schema_version": SCHEMA_VERSION,
                "feed_connected": frame.feed_connected,
                "snapshot": _snapshot_record(snapshot),
            }
            self._handle.write(json.dumps(record, allow_nan=False, separators=(",", ":")) + "\n")
            self._handle.flush()
            self._previous = previous

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._handle.close()
                self._closed = True
