from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, level TEXT NOT NULL,
 event_type TEXT NOT NULL, message TEXT NOT NULL, payload_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_created_at ON events(created_at);
CREATE TABLE IF NOT EXISTS market_ticks (
 id INTEGER PRIMARY KEY AUTOINCREMENT, exchange_timestamp TEXT NOT NULL,
 received_at TEXT NOT NULL, instrument_token INTEGER NOT NULL, exchange TEXT NOT NULL,
 tradingsymbol TEXT NOT NULL, last_price REAL NOT NULL, volume INTEGER, oi INTEGER,
 best_bid REAL, best_ask REAL
);
CREATE INDEX IF NOT EXISTS idx_ticks_symbol_time
 ON market_ticks(exchange, tradingsymbol, exchange_timestamp);
CREATE TABLE IF NOT EXISTS candles (
 id INTEGER PRIMARY KEY AUTOINCREMENT, exchange TEXT NOT NULL, tradingsymbol TEXT NOT NULL,
 interval TEXT NOT NULL, candle_timestamp TEXT NOT NULL, open REAL NOT NULL, high REAL NOT NULL,
 low REAL NOT NULL, close REAL NOT NULL, volume INTEGER NOT NULL DEFAULT 0, oi INTEGER,
 UNIQUE(exchange, tradingsymbol, interval, candle_timestamp)
);
CREATE TABLE IF NOT EXISTS paper_trades (
 id INTEGER PRIMARY KEY AUTOINCREMENT, signal_id TEXT, trade_date TEXT NOT NULL,
 tradingsymbol TEXT NOT NULL, option_type TEXT NOT NULL CHECK(option_type IN ('CE','PE')),
 expiry TEXT NOT NULL, strike REAL NOT NULL, lot_size INTEGER NOT NULL, quantity INTEGER NOT NULL,
 entry_time TEXT NOT NULL, entry_price REAL NOT NULL, planned_stop REAL NOT NULL,
 planned_risk REAL NOT NULL, premium_debit REAL NOT NULL, exit_time TEXT, exit_price REAL,
 gross_pnl REAL, charges REAL, net_pnl REAL,
 status TEXT NOT NULL CHECK(status IN ('OPEN','CLOSED','REJECTED')), notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_paper_trades_date ON paper_trades(trade_date);
CREATE TABLE IF NOT EXISTS bot_state (
 state_key TEXT PRIMARY KEY, state_value TEXT NOT NULL, updated_at TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialise()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _initialise(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    def log_event(
        self, event_type: str, message: str, *, level: str = "INFO",
        payload: dict[str, Any] | None = None,
    ) -> None:
        created_at = datetime.now(timezone.utc).isoformat()
        encoded = json.dumps(payload or {}, separators=(",", ":"), default=str)
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO events(created_at,level,event_type,message,payload_json) VALUES(?,?,?,?,?)",
                (created_at, level, event_type, message, encoded),
            )
