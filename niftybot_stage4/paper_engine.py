from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from decimal import Decimal
import math

from niftybot_stage3.models import Decision, OptionQuote

from .charges import (
    OptionChargeRates,
    calculate_option_order_charges,
)
from .database import PaperDatabase


@dataclass(frozen=True)
class PaperConfig:
    initial_capital: float = 10_000.0
    max_risk_per_trade: float = 250.0
    max_daily_loss: float = 500.0
    max_trades_per_day: int = 2
    max_open_positions: int = 1
    max_quote_age_seconds: float = 10.0
    slippage_ticks: int = 1
    brokerage_per_order: float = 20.0
    charge_rates: OptionChargeRates = OptionChargeRates()


class PaperExecutionError(Exception):
    """A simulated order was rejected or could not be executed."""


class PaperEngine:
    """Paper-only execution. This class has no Kite order interface."""

    def __init__(
        self,
        database: PaperDatabase,
        config: PaperConfig = PaperConfig(),
    ) -> None:
        self.cfg = config
        self.db = database
        self.cfg = config
        self.charge_rates = replace(
            config.charge_rates,
            brokerage_per_order=Decimal(str(config.brokerage_per_order)),
        )

        if config.initial_capital <= 0:
            raise ValueError("Initial capital must be positive")
        if config.max_risk_per_trade <= 0 or config.max_daily_loss <= 0:
            raise ValueError("Risk limits must be positive")
        if config.slippage_ticks < 0 or config.brokerage_per_order < 0:
            raise ValueError("Slippage and brokerage cannot be negative")

        account = self.db.get_account()
        if not math.isclose(
            account["initial_capital"],
            config.initial_capital,
            rel_tol=0,
            abs_tol=0.01,
        ):
            raise ValueError(
                "PaperConfig initial capital does not match the existing "
                "database account. Do not reset an existing paper account."
            )

    @staticmethod
    def _stamp(value: datetime) -> str:
        if value.tzinfo is None or value.utcoffset() is None:
            raise PaperExecutionError("Timestamp must be timezone-aware")
        return value.isoformat()

    @staticmethod
    def _valid_number(value: float | None) -> bool:
        return (
            value is not None
            and math.isfinite(float(value))
            and float(value) > 0
        )

    def _validate_quote(self, quote: OptionQuote) -> None:
        if quote.age_seconds is None or not math.isfinite(quote.age_seconds):
            raise PaperExecutionError("Quote age is unavailable")
        if quote.age_seconds < 0 or quote.age_seconds > self.cfg.max_quote_age_seconds:
            raise PaperExecutionError("Option quote is stale")
        if not self._valid_number(quote.bid) or not self._valid_number(quote.ask):
            raise PaperExecutionError("Valid bid and ask are required")
        if quote.ask < quote.bid:
            raise PaperExecutionError("Crossed option quote")
        if not self._valid_number(quote.tick_size):
            raise PaperExecutionError("Invalid option tick size")
        if quote.lot_size <= 0:
            raise PaperExecutionError("Invalid lot size")

    def _reject(self, reason: str, details: dict | None = None) -> None:
        raise PaperExecutionError(reason)

    def open_position(
        self,
        decision: Decision,
        quote: OptionQuote,
        session_date: date,
        as_of: datetime,
        signal_id: str,
    ) -> int:
        """Open one paper position using the current option ask."""

        stamp = self._stamp(as_of)

        if not signal_id or not signal_id.strip():
            self._reject("A non-empty signal_id is required")

        if decision.status != "PAPER_READY_NOT_EXECUTED":
            self._reject("Decision is not approved for paper execution")

        if not all((
            decision.contract_symbol,
            decision.instrument_token,
            decision.option_type,
            decision.quantity,
            decision.lot_size,
            decision.indicative_stop_price,
        )):
            self._reject("Decision is missing required contract or risk fields")

        if quote.symbol != decision.contract_symbol:
            self._reject("Option quote symbol does not match the decision")

        if quote.instrument_token != decision.instrument_token:
            self._reject("Option quote token does not match the decision")

        if quote.option_type != decision.option_type:
            self._reject("Option type does not match the decision")

        if quote.lot_size != decision.lot_size:
            self._reject("Lot size does not match the decision")

        self._validate_quote(quote)

        quantity = int(decision.quantity)
        lot_size = int(decision.lot_size)

        if quantity <= 0 or quantity % lot_size != 0:
            self._reject("Quantity must be a positive whole number of lots")

        if quantity != lot_size:
            self._reject("Initial Stage 4 version permits exactly one lot")

        stop_price = float(decision.indicative_stop_price)
        if not math.isfinite(stop_price) or stop_price <= 0:
            self._reject("Invalid stop price")

        if stop_price >= float(quote.ask):
            self._reject("Stop price must be below the entry ask")

        tick = float(quote.tick_size)
        reference_entry = float(quote.ask)
        entry_price = math.ceil(
            (reference_entry + self.cfg.slippage_ticks * tick) / tick - 1e-10
        ) * tick
        entry_price = round(entry_price, 8)

        entry_slippage = (entry_price - reference_entry) * quantity

        buy_charges = calculate_option_order_charges(
            price=entry_price,
            quantity=quantity,
            side="BUY",
            rates=self.charge_rates,
        )

        estimated_sell_charges = calculate_option_order_charges(
            price=stop_price,
            quantity=quantity,
            side="SELL",
            rates=self.charge_rates,
        )

        estimated_risk = (
            (entry_price - stop_price) * quantity
            + buy_charges["total_charges"]
            + estimated_sell_charges["total_charges"]
        )

        if estimated_risk > self.cfg.max_risk_per_trade:
            self._reject(
                "Estimated trade risk exceeds the per-trade limit",
                {"estimated_risk": estimated_risk},
            )

        debit = (
            entry_price * quantity
            + buy_charges["total_charges"]
        )

        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")

            duplicate = conn.execute(
                """
                SELECT id FROM paper_orders
                WHERE signal_id = ? AND side = 'BUY'
                LIMIT 1
                """,
                (signal_id,),
            ).fetchone()

            if duplicate:
                self._reject("Duplicate signal_id")

            open_count = conn.execute(
                "SELECT COUNT(*) AS n FROM paper_positions WHERE status='OPEN'"
            ).fetchone()["n"]

            if open_count >= self.cfg.max_open_positions:
                self._reject("Maximum open paper positions reached")

            daily = conn.execute(
                """
                SELECT entries, realised_pnl
                FROM paper_daily_stats WHERE session_date = ?
                """,
                (session_date.isoformat(),),
            ).fetchone()

            entries = daily["entries"] if daily else 0
            realised = daily["realised_pnl"] if daily else 0.0

            if entries >= self.cfg.max_trades_per_day:
                self._reject("Maximum daily paper trades reached")

            if realised <= -self.cfg.max_daily_loss:
                self._reject("Daily loss limit already reached")

            account = conn.execute(
                "SELECT cash_balance FROM paper_account WHERE id=1"
            ).fetchone()

            if account is None or account["cash_balance"] < debit:
                self._reject("Insufficient paper cash for this position")

            now = datetime.now(timezone.utc).isoformat()

            cursor = conn.execute(
                """
                INSERT INTO paper_positions (
                    symbol, instrument_token, direction, quantity, lot_size,
                    entry_price, entry_time, stop_price, status, session_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)
                """,
                (
                    quote.symbol,
                    quote.instrument_token,
                    quote.option_type,
                    quantity,
                    lot_size,
                    entry_price,
                    stamp,
                    stop_price,
                    session_date.isoformat(),
                ),
            )
            position_id = cursor.lastrowid

            conn.execute(
                """
                INSERT INTO paper_orders (
                    position_id, signal_id, symbol, side, quantity,
                    reference_price, simulated_fill_price, slippage,
                    status, reason, created_at
                ) VALUES (?, ?, ?, 'BUY', ?, ?, ?, ?, 'FILLED',
                          'PAPER_ENTRY', ?)
                """,
                (
                    position_id,
                    signal_id,
                    quote.symbol,
                    quantity,
                    reference_entry,
                    entry_price,
                    entry_slippage,
                    now,
                ),
            )

            conn.execute(
                """
                UPDATE paper_account
                SET cash_balance = cash_balance - ?,
                    updated_at = ?
                WHERE id = 1
                """,
                (debit, now),
            )

            conn.execute(
                """
                INSERT INTO paper_daily_stats
                    (session_date, entries, realised_pnl, updated_at)
                VALUES (?, 1, 0, ?)
                ON CONFLICT(session_date) DO UPDATE SET
                    entries = entries + 1,
                    updated_at = excluded.updated_at
                """,
                (session_date.isoformat(), now),
            )

            conn.execute(
                """
                INSERT INTO paper_events
                    (event_time, event_type, message, details_json)
                VALUES (?, 'PAPER_ENTRY', ?, ?)
                """,
                (
                    now,
                    f"Paper entry filled: {quote.symbol}",
                    (
                        '{"position_id": %d, "quantity": %d, '
                        '"fill_price": %.8f, "estimated_risk": %.2f}'
                        % (position_id, quantity, entry_price, estimated_risk)
                    ),
                ),
            )

        return int(position_id)

    def close_position(
        self,
        quote: OptionQuote,
        as_of: datetime,
        reason: str = "MANUAL_PAPER_EXIT",
    ) -> float:
        """Close the open paper position using the current option bid."""

        stamp = self._stamp(as_of)
        self._validate_quote(quote)

        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")

            position = conn.execute(
                """
                SELECT * FROM paper_positions
                WHERE status='OPEN'
                ORDER BY id DESC LIMIT 1
                """
            ).fetchone()

            if position is None:
                self._reject("No open paper position")

            if quote.symbol != position["symbol"]:
                self._reject("Exit quote symbol does not match open position")

            if quote.instrument_token != position["instrument_token"]:
                self._reject("Exit quote token does not match open position")

            if quote.option_type != position["direction"]:
                self._reject("Exit option type does not match open position")

            if quote.lot_size != position["lot_size"]:
                self._reject("Exit lot size does not match open position")

            if as_of.date().isoformat() != position["session_date"]:
                self._reject("Overnight paper positions are prohibited")

            tick = float(quote.tick_size)
            reference_exit = float(quote.bid)
            exit_price = math.floor(
                (reference_exit - self.cfg.slippage_ticks * tick) / tick + 1e-10
            ) * tick
            exit_price = round(exit_price, 8)

            if exit_price <= 0:
                self._reject("Exit price is not positive after slippage")












            quantity = int(position["quantity"])
            entry_price = float(position["entry_price"])

            # Retrieve the original simulated BUY order.
            buy_order = conn.execute(
                """
                SELECT slippage
                FROM paper_orders
                WHERE position_id=? AND side='BUY'
                ORDER BY id ASC LIMIT 1
                """,
                (position["id"],),
            ).fetchone()

            if buy_order is None:
                self._reject("Original BUY order not found")

            # Calculate BUY-side charges.
            buy_charges = calculate_option_order_charges(
                price=entry_price,
                quantity=quantity,
                side="BUY",
                rates=self.charge_rates,
            )

            # Calculate SELL-side charges.
            sell_charges = calculate_option_order_charges(
                price=exit_price,
                quantity=quantity,
                side="SELL",
                rates=self.charge_rates,
            )

            gross_pnl = (exit_price - entry_price) * quantity

            entry_slippage = float(buy_order["slippage"])
            exit_slippage = (reference_exit - exit_price) * quantity
            slippage_cost = entry_slippage + exit_slippage

            # Aggregate both order charge breakdowns.
            brokerage = (
                buy_charges["brokerage"]
                + sell_charges["brokerage"]
            )
            stt = sell_charges["stt"]

            exchange_charges = (
                buy_charges["exchange_charges"]
                + sell_charges["exchange_charges"]
            )
            sebi_charges = (
                buy_charges["sebi_charges"]
                + sell_charges["sebi_charges"]
            )
            gst = buy_charges["gst"] + sell_charges["gst"]
            stamp_duty = buy_charges["stamp_duty"]

            total_costs = (
                brokerage
                + stt
                + exchange_charges
                + sebi_charges
                + gst
                + stamp_duty
            )

            net_pnl = gross_pnl - total_costs

            now = datetime.now(timezone.utc).isoformat()
            session_day = position["session_date"]

            conn.execute(
                """
                UPDATE paper_positions
                SET status='CLOSED', exit_price=?, exit_time=?,
                    gross_pnl=?, total_costs=?, net_pnl=?, exit_reason=?
                WHERE id=? AND status='OPEN'
                """,
                (
                    exit_price,
                    stamp,
                    gross_pnl,
                    total_costs,
                    net_pnl,
                    reason,
                    position["id"],
                ),
            )

            conn.execute(
                """
                INSERT INTO paper_orders (
                    position_id, symbol, side, quantity,
                    reference_price, simulated_fill_price, slippage,
                    status, reason, created_at
                ) VALUES (?, ?, 'SELL', ?, ?, ?, ?, 'FILLED', ?, ?)
                """,
                (
                    position["id"],
                    position["symbol"],
                    quantity,
                    reference_exit,
                    exit_price,
                    exit_slippage,
                    reason,
                    now,
                ),
            )

            conn.execute(
                """
                INSERT INTO paper_trades (
                    position_id, session_date, symbol, direction, quantity,
                    entry_price, exit_price, gross_pnl, brokerage, stt,
                    exchange_charges, gst, sebi_charges, stamp_duty,
                    slippage_cost, total_costs, net_pnl, entry_time,
                    exit_time, exit_reason
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    position["id"],
                    session_day,
                    position["symbol"],
                    position["direction"],
                    quantity,
                    entry_price,
                    exit_price,
                    gross_pnl,
                    brokerage,
                    stt,
                    exchange_charges,
                    gst,
                    sebi_charges,
                    stamp_duty,
                    slippage_cost,
                    total_costs,
                    net_pnl,
                    position["entry_time"],
                    stamp,
                    reason,
                ),
            )

            conn.execute(
                """
                UPDATE paper_account
                SET cash_balance = cash_balance + ?,
                    realised_pnl = realised_pnl + ?,
                    updated_at = ?
                WHERE id=1
                """,
                (
                    exit_price * quantity - sell_charges["total_charges"],
                    net_pnl,
                    now,
                ),
            )

            conn.execute(
                """
                INSERT INTO paper_daily_stats
                    (session_date, entries, realised_pnl, updated_at)
                VALUES (?, 0, ?, ?)
                ON CONFLICT(session_date) DO UPDATE SET
                    realised_pnl = realised_pnl + excluded.realised_pnl,
                    updated_at = excluded.updated_at
                """,
                (session_day, net_pnl, now),
            )

            conn.execute(
                """
                INSERT INTO paper_events
                    (event_time, event_type, message, details_json)
                VALUES (?, 'PAPER_EXIT', ?, ?)
                """,
                (
                    now,
                    f"Paper exit filled: {position['symbol']}",
                    (
                        '{"position_id": %d, "exit_price": %.8f, '
                        '"gross_pnl": %.2f, "net_pnl": %.2f, "reason": "%s"}'
                        % (
                            position["id"], exit_price,
                            gross_pnl, net_pnl, reason.replace('"', ""),
                        )
                    ),
                ),
            )

        return net_pnl

    def check_stop_loss(
        self,
        quote: OptionQuote,
        as_of: datetime,
    ) -> float | None:
        """
        Check the open paper position against a fresh option quote.

        Returns:
            Net realised P&L if the stop-loss exit is triggered.
            None if there is no open position or the stop is not reached.
        """
        self._stamp(as_of)
        self._validate_quote(quote)

        position = self.db.get_open_position()

        if position is None:
            return None

        expected_option_type = position["direction"]

        if (
            quote.symbol != position["symbol"]
            or quote.instrument_token != position["instrument_token"]
            or quote.option_type != expected_option_type
            or quote.lot_size != position["lot_size"]
        ):
            raise PaperExecutionError(
                "Stop-loss quote does not match the open position"
            )

        stop_price = float(position["stop_price"])

        if float(quote.bid) > stop_price:
            return None

        return self.close_position(
            quote=quote,
            as_of=as_of,
            reason="STOP_LOSS",
        )