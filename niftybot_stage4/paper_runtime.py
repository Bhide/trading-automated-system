"""Paper-only orchestration between Stage 3 decisions and the Stage 4 engine.

This module deliberately has no Zerodha/Kite client and no live-order interface.
It consumes a fully formed Stage 3 MarketSnapshot. The existing market-data
collector should call it from a worker thread after constructing a snapshot,
not directly from KiteTicker's on_ticks callback.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
import hashlib
import logging
import math
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from niftybot_stage3.engine import evaluate
from niftybot_stage3.models import Decision, EngineConfig, MarketSnapshot, OptionQuote, RiskState


IST = ZoneInfo("Asia/Kolkata")


class PaperDatabaseProtocol(Protocol):
    def get_account(self) -> dict[str, Any]: ...
    def get_daily_stats(self, session_date: Any) -> dict[str, Any]: ...
    def get_open_position(self) -> dict[str, Any] | None: ...
    def record_event(
        self, event_type: str, message: str, details: dict[str, Any] | None = None
    ) -> None: ...


class PaperEngineProtocol(Protocol):
    def open_position(
        self,
        decision: Decision,
        quote: OptionQuote,
        session_date: Any,
        as_of: datetime,
        signal_id: str,
    ) -> int: ...

    def close_position(
        self, quote: OptionQuote, as_of: datetime, reason: str
    ) -> float: ...


@dataclass(frozen=True)
class PaperRuntimeConfig:
    """Runtime safety settings; all times are India Standard Time."""

    engine_config: EngineConfig = EngineConfig()
    max_quote_age_seconds: float = 10.0
    square_off_time: time = time(15, 20)
    timezone_name: str = "Asia/Kolkata"

    def __post_init__(self) -> None:
        if not math.isfinite(self.max_quote_age_seconds) or self.max_quote_age_seconds <= 0:
            raise ValueError("max_quote_age_seconds must be finite and positive")
        if self.square_off_time.tzinfo is not None:
            raise ValueError("square_off_time must be a local wall-clock time")
        if self.timezone_name != "Asia/Kolkata":
            # Stage 3 currently requires the +05:30 offset. Do not silently run
            # this runtime in a different timezone.
            raise ValueError("Stage 3 integration currently requires Asia/Kolkata")


@dataclass(frozen=True)
class RuntimeCycleResult:
    status: str
    message: str
    decision: Decision | None = None
    position_id: int | None = None
    net_pnl: float | None = None
    signal_id: str | None = None


class PaperRuntime:
    """Run one paper-only decision/position-management cycle per snapshot.

    The caller must pass the current collector connection state explicitly.
    When an open position exists, this runtime prioritises exit monitoring and
    never evaluates a second entry. Missing/stale quotes do not get replaced by
    LTP or synthetic prices.
    """

    def __init__(
        self,
        database: PaperDatabaseProtocol,
        engine: PaperEngineProtocol,
        config: PaperRuntimeConfig = PaperRuntimeConfig(),
        logger: logging.Logger | None = None,
    ) -> None:
        self.db = database
        self.engine = engine
        self.cfg = config
        self.log = logger or logging.getLogger("niftybot.stage4.paper_runtime")
        self._tz = ZoneInfo(config.timezone_name)

    def process_snapshot(
        self,
        snapshot: MarketSnapshot,
        *,
        feed_connected: bool,
    ) -> RuntimeCycleResult:
        """Process one snapshot; perform no live Kite order calls."""

        time_error = self._snapshot_time_error(snapshot)
        if time_error:
            return self._result("BLOCKED_BAD_TIMESTAMP", time_error)

        try:
            open_position = self.db.get_open_position()
        except Exception as exc:  # fail closed if position state cannot be read
            self.log.exception("Could not read open paper position")
            return self._result(
                "BLOCKED_DATABASE_READ",
                f"Cannot verify paper position state: {type(exc).__name__}: {exc}",
            )

        if open_position is not None:
            return self._manage_open_position(
                snapshot, open_position, feed_connected=feed_connected
            )

        if not feed_connected:
            return self._result(
                "BLOCKED_FEED_DISCONNECTED",
                "Market feed is disconnected; new paper entries are disabled.",
            )

        local_stamp = snapshot.as_of.astimezone(self._tz)
        if local_stamp.timetz().replace(tzinfo=None) >= self.cfg.square_off_time:
            return self._result(
                "ENTRY_WINDOW_CLOSED",
                "Runtime square-off time has passed; no new paper entries are allowed.",
            )

        try:
            risk_state = self._risk_state(snapshot)
        except Exception as exc:  # never infer account/risk state from missing data
            self.log.exception("Could not build paper risk state")
            return self._result(
                "BLOCKED_RISK_STATE_UNAVAILABLE",
                f"Cannot verify paper account limits: {type(exc).__name__}: {exc}",
            )

        decision = evaluate(snapshot, risk_state, self.cfg.engine_config)
        if decision.status != "PAPER_READY_NOT_EXECUTED":
            self._audit(
                "SIGNAL_NOT_EXECUTED",
                "Stage 3 did not approve a paper entry.",
                {"status": decision.status, "reasons": decision.reasons,
                 "warnings": decision.warnings},
            )
            return RuntimeCycleResult(
                status=decision.status,
                message="; ".join(decision.reasons) or decision.status,
                decision=decision,
            )

        quote = self._quote_for_decision(snapshot, decision)
        if quote is None:
            return RuntimeCycleResult(
                status="BLOCKED_DECISION_QUOTE_MISSING",
                message="Approved contract is not present in the current snapshot; no entry attempted.",
                decision=decision,
            )

        quote_error = self._quote_error(quote)
        if quote_error:
            return RuntimeCycleResult(
                status="BLOCKED_ENTRY_QUOTE",
                message=quote_error,
                decision=decision,
            )

        signal_id = self._signal_id(snapshot, decision)
        try:
            position_id = self.engine.open_position(
                decision,
                quote,
                snapshot.session_date,
                snapshot.as_of,
                signal_id,
            )
        except Exception as exc:
            # Engine rejects (or DB failures) are returned as a fail-closed
            # paper result. No fallback or alternate execution path exists.
            self.log.exception("Paper entry rejected or failed")
            self._audit(
                "PAPER_ENTRY_REJECTED",
                "Paper engine did not confirm an entry.",
                {"signal_id": signal_id, "error_type": type(exc).__name__,
                 "error": str(exc)},
            )
            return RuntimeCycleResult(
                status="PAPER_ENTRY_REJECTED",
                message=f"Paper engine did not confirm entry: {type(exc).__name__}: {exc}",
                decision=decision,
                signal_id=signal_id,
            )

        self._audit(
            "PAPER_ENTRY_OPENED",
            "Paper engine confirmed a simulated entry.",
            {"position_id": position_id, "signal_id": signal_id,
             "symbol": quote.symbol, "quantity": decision.quantity,
             "reference_ask": quote.ask},
        )
        return RuntimeCycleResult(
            status="PAPER_ENTRY_OPENED",
            message="Paper engine confirmed a simulated position.",
            decision=decision,
            position_id=position_id,
            signal_id=signal_id,
        )

    def _manage_open_position(
        self,
        snapshot: MarketSnapshot,
        position: dict[str, Any],
        *,
        feed_connected: bool,
    ) -> RuntimeCycleResult:
        if not feed_connected:
            return self._result(
                "POSITION_UNMONITORED_FEED_DISCONNECTED",
                "An open paper position exists, but the market feed is disconnected. "
                "No synthetic exit price was created; reconnect/reconcile before resuming.",
            )

        position_day = str(position.get("session_date") or "")
        if position_day != snapshot.session_date.isoformat():
            return self._result(
                "OVERNIGHT_POSITION_UNRESOLVED",
                "An open paper position belongs to a different session. Automatic next-day "
                "closure is blocked; reconcile the prior session before any new entry.",
            )

        symbol = position.get("symbol")
        token = position.get("instrument_token")
        if not symbol or token is None:
            return self._result(
                "POSITION_RECORD_INVALID",
                "Open paper position lacks its contract symbol or instrument token; entries remain blocked.",
            )

        try:
            token_value = int(token)
        except (TypeError, ValueError, OverflowError):
            return self._result(
                "POSITION_RECORD_INVALID",
                "Open paper position has an invalid instrument token; entries remain blocked.",
            )
        if token_value <= 0:
            return self._result(
                "POSITION_RECORD_INVALID",
                "Open paper position has a non-positive instrument token; entries remain blocked.",
            )

        quote = self._find_quote(snapshot.option_quotes, str(symbol), token_value)
        if quote is None:
            return self._result(
                "POSITION_QUOTE_MISSING",
                "No current quote matches both the open position symbol and token; no exit was simulated.",
            )

        quote_error = self._quote_error(quote)
        if quote_error:
            return self._result(
                "POSITION_EXIT_PENDING_BAD_QUOTE",
                f"Open position remains unresolved because its exit quote is unsafe: {quote_error}",
            )

        stop_price = self._positive_finite(position.get("stop_price"))
        if stop_price is None:
            return self._result(
                "POSITION_STOP_INVALID",
                "Open paper position has no valid stop price; new entries remain blocked.",
            )

        local_stamp = snapshot.as_of.astimezone(self._tz)
        is_square_off = (
            local_stamp.timetz().replace(tzinfo=None) >= self.cfg.square_off_time
        )
        is_stop_hit = float(quote.bid) <= stop_price
        if not is_stop_hit and not is_square_off:
            return self._result(
                "POSITION_MONITORED",
                "Open paper position is monitored; stop and end-of-day conditions are not met.",
            )

        reason = "STOP_LOSS" if is_stop_hit else "EOD_SQUARE_OFF"
        try:
            net_pnl = self.engine.close_position(quote, snapshot.as_of, reason)
        except Exception as exc:
            self.log.exception("Paper exit rejected or failed")
            self._audit(
                "PAPER_EXIT_REJECTED",
                "Paper engine could not confirm the simulated exit.",
                {"symbol": symbol, "reason": reason,
                 "error_type": type(exc).__name__, "error": str(exc)},
            )
            return self._result(
                "POSITION_EXIT_UNRESOLVED",
                f"Paper exit was not confirmed: {type(exc).__name__}: {exc}. "
                "The position remains blocked from new entries.",
            )

        self._audit(
            "PAPER_POSITION_CLOSED",
            "Paper engine confirmed a simulated exit.",
            {"symbol": symbol, "reason": reason, "net_pnl": net_pnl,
             "bid_reference": quote.bid},
        )
        status = "POSITION_CLOSED_STOP" if is_stop_hit else "POSITION_CLOSED_EOD"
        return RuntimeCycleResult(
            status=status,
            message=f"Paper position closed by {reason}.",
            net_pnl=float(net_pnl),
        )

    def _risk_state(self, snapshot: MarketSnapshot) -> RiskState:
        account = self.db.get_account()
        daily = self.db.get_daily_stats(snapshot.session_date)
        position = self.db.get_open_position()

        if not isinstance(account, dict) or "cash_balance" not in account:
            raise ValueError("Paper account has no cash_balance")
        if not isinstance(daily, dict):
            raise ValueError("Paper daily statistics are unavailable")
        if "entries" not in daily:
            raise ValueError("Paper daily statistics have no entry count")
        if "realised_pnl" not in daily and "realized_pnl" not in daily:
            raise ValueError("Paper daily statistics have no realised P&L")

        cash = self._finite_number(account["cash_balance"])
        realised_value = (
            daily["realised_pnl"]
            if "realised_pnl" in daily
            else daily["realized_pnl"]
        )
        realised = self._finite_number(realised_value)
        entries = daily["entries"]
        if cash is None or cash < 0:
            raise ValueError("Paper cash balance is invalid")
        if realised is None:
            raise ValueError("Daily realised P&L is invalid")
        if isinstance(entries, bool) or not isinstance(entries, int) or entries < 0:
            raise ValueError("Daily entry count is invalid")

        open_symbols: tuple[str, ...] = ()
        if position is not None:
            symbol = position.get("symbol")
            if symbol:
                open_symbols = (str(symbol),)

        return RiskState(
            session_date=snapshot.session_date,
            realized_daily_pnl=realised,
            entries_today=entries,
            open_positions=1 if position is not None else 0,
            available_capital=cash,
            open_position_symbols=open_symbols,
        )

    def _snapshot_time_error(self, snapshot: MarketSnapshot) -> str | None:
        stamp = snapshot.as_of
        if not isinstance(stamp, datetime) or stamp.tzinfo is None or stamp.utcoffset() is None:
            return "Snapshot timestamp must be timezone-aware Asia/Kolkata time."
        if stamp.utcoffset() != timedelta(hours=5, minutes=30):
            return "Snapshot timestamp must use the Asia/Kolkata UTC+05:30 offset."
        local = stamp.astimezone(self._tz)
        if local.date() != snapshot.session_date or stamp.date() != snapshot.session_date:
            return "Snapshot date does not match the Asia/Kolkata session date."
        return None

    def _quote_error(self, quote: OptionQuote) -> str | None:
        age = self._finite_number(quote.age_seconds)
        bid = self._positive_finite(quote.bid)
        ask = self._positive_finite(quote.ask)
        tick = self._positive_finite(quote.tick_size)
        if age is None or age < 0 or age > self.cfg.max_quote_age_seconds:
            return "option quote is stale or has no valid age"
        if bid is None or ask is None:
            return "a positive two-sided bid/ask quote is required"
        if ask < bid:
            return "option quote is crossed"
        if tick is None or quote.lot_size <= 0:
            return "option tick size or lot size is invalid"
        return None

    @staticmethod
    def _quote_for_decision(
        snapshot: MarketSnapshot, decision: Decision
    ) -> OptionQuote | None:
        if decision.contract_symbol is None or decision.instrument_token is None:
            return None
        return PaperRuntime._find_quote(
            snapshot.option_quotes,
            decision.contract_symbol,
            int(decision.instrument_token),
        )

    @staticmethod
    def _find_quote(
        quotes: tuple[OptionQuote, ...], symbol: str, token: int
    ) -> OptionQuote | None:
        matches = [
            quote for quote in quotes
            if quote.symbol == symbol and quote.instrument_token == token
        ]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _signal_id(snapshot: MarketSnapshot, decision: Decision) -> str:
        """Stable within a one-minute signal bucket, preventing tick spam."""
        minute = snapshot.as_of.replace(second=0, microsecond=0).isoformat()
        raw = "|".join((
            snapshot.session_date.isoformat(),
            str(decision.contract_symbol),
            str(decision.direction),
            minute,
        ))
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]
        return f"paper-{snapshot.session_date:%Y%m%d}-{digest}"

    def _audit(
        self, event_type: str, message: str, details: dict[str, Any]
    ) -> None:
        try:
            self.db.record_event(event_type, message, details)
        except Exception:
            # Audit failure must be visible in logs. It must not cause an
            # alternate execution path or create a synthetic fill.
            self.log.exception("Could not persist paper runtime audit event")

    @staticmethod
    def _finite_number(value: Any) -> float | None:
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    @classmethod
    def _positive_finite(cls, value: Any) -> float | None:
        number = cls._finite_number(value)
        return number if number is not None and number > 0 else None

    @staticmethod
    def _result(status: str, message: str) -> RuntimeCycleResult:
        return RuntimeCycleResult(status=status, message=message)
