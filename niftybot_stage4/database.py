from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_account (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    initial_capital REAL NOT NULL,
    cash_balance REAL NOT NULL,
    realised_pnl REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    instrument_token INTEGER NOT NULL,
    direction TEXT NOT NULL CHECK(direction IN ('CE', 'PE')),
    quantity INTEGER NOT NULL CHECK(quantity > 0),
    lot_size INTEGER NOT NULL CHECK(lot_size > 0),
    entry_price REAL NOT NULL,
    entry_time TEXT NOT NULL,
    stop_price REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('OPEN', 'CLOSED')),
    exit_price REAL,
    exit_time TEXT,
    gross_pnl REAL,
    total_costs REAL,
    net_pnl REAL,
    exit_reason TEXT,
    session_date TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS one_open_paper_position
ON paper_positions(status)
WHERE status = 'OPEN';

CREATE TABLE IF NOT EXISTS paper_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    position_id INTEGER,
    signal_id TEXT,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK(side IN ('BUY', 'SELL')),
    quantity INTEGER NOT NULL CHECK(quantity > 0),
    reference_price REAL NOT NULL,
    simulated_fill_price REAL,
    slippage REAL,
    status TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY(position_id) REFERENCES paper_positions(id)
);

CREATE TABLE IF NOT EXISTS paper_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    position_id INTEGER NOT NULL UNIQUE,
    session_date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    entry_price REAL NOT NULL,
    exit_price REAL NOT NULL,
    gross_pnl REAL NOT NULL,
    brokerage REAL NOT NULL,
    stt REAL NOT NULL,
    exchange_charges REAL NOT NULL,
    gst REAL NOT NULL,
    sebi_charges REAL NOT NULL,
    stamp_duty REAL NOT NULL,
    slippage_cost REAL NOT NULL,
    total_costs REAL NOT NULL,
    net_pnl REAL NOT NULL,
    entry_time TEXT NOT NULL,
    exit_time TEXT NOT NULL,
    exit_reason TEXT NOT NULL,
    FOREIGN KEY(position_id) REFERENCES paper_positions(id)
);

CREATE TABLE IF NOT EXISTS paper_daily_stats (
    session_date TEXT PRIMARY KEY,
    entries INTEGER NOT NULL DEFAULT 0,
    realised_pnl REAL NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_time TEXT NOT NULL,
    event_type TEXT NOT NULL,
    message TEXT NOT NULL,
    details_json TEXT
);
"""


class PaperDatabase:
    """SQLite persistence for the paper-only trading engine."""

    def __init__(
        self,
        path: str | Path,
        initial_capital: float = 10_000.0,
    ) -> None:
        if initial_capital <= 0:
            raise ValueError("initial_capital must be positive")

        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initial_capital = float(initial_capital)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.path),
            timeout=10,
            isolation_level="DEFERRED",
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        return conn

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            now = self._now()
            conn.execute(
                """
                INSERT OR IGNORE INTO paper_account
                    (id, initial_capital, cash_balance, realised_pnl,
                     created_at, updated_at)
                VALUES (1, ?, ?, 0, ?, ?)
                """,
                (self.initial_capital, self.initial_capital, now, now),
            )

    def get_account(self) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM paper_account WHERE id = 1"
            ).fetchone()
            return dict(row)

    def get_open_position(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM paper_positions
                WHERE status = 'OPEN'
                ORDER BY id DESC LIMIT 1
                """
            ).fetchone()
            return dict(row) if row else None

    def get_daily_stats(self, session_date: date | str) -> dict[str, Any]:
        day = session_date.isoformat() if isinstance(session_date, date) else str(session_date)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM paper_daily_stats WHERE session_date = ?",
                (day,),
            ).fetchone()

            if row:
                return dict(row)

            return {
                "session_date": day,
                "entries": 0,
                "realised_pnl": 0.0,
                "updated_at": None,
            }

    def record_event(
        self,
        event_type: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        payload = json.dumps(details, default=str) if details is not None else None

        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO paper_events
                    (event_time, event_type, message, details_json)
                VALUES (?, ?, ?, ?)
                """,
                (self._now(), event_type, message, payload),
            )

    def list_events(self, limit: int = 100) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be positive")

        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM paper_events
                ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def list_trades(self, session_date: date | str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if session_date is None:
                rows = conn.execute(
                    "SELECT * FROM paper_trades ORDER BY id"
                ).fetchall()
            else:
                day = (
                    session_date.isoformat()
                    if isinstance(session_date, date)
                    else str(session_date)
                )
                rows = conn.execute(
                    """
                    SELECT * FROM paper_trades
                    WHERE session_date = ?
                    ORDER BY id
                    """,
                    (day,),
                ).fetchall()

            return [dict(row) for row in rows]
