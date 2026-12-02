import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import option_chain_snapshot as snapshot


def make_db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row

    conn.execute("""
        CREATE TABLE market_ticks (
            id INTEGER PRIMARY KEY,
            tradingsymbol TEXT NOT NULL,
            received_at TEXT NOT NULL
        )
    """)

    return conn


def test_latest_ticks_at_cutoff_selects_latest_eligible_tick():
    conn = make_db()

    conn.executemany("""
        INSERT INTO market_ticks (id, tradingsymbol, received_at)
        VALUES (?, ?, ?)
    """, [
        (1, "A", "2026-11-25T09:00:00+00:00"),
        (2, "A", "2026-11-25T09:01:00+00:00"),
        (3, "A", "2026-11-25T09:03:00+00:00"),
        (4, "B", "2026-11-25T09:00:30+00:00"),
    ])

    result = snapshot.latest_ticks_at_cutoff(
        conn,
        ["A", "B"],
        "2026-11-25T09:02:00+00:00",
    )

    assert result["A"]["id"] == 2
    assert result["B"]["id"] == 4

    conn.close()


def test_latest_ticks_at_cutoff_uses_highest_id_for_duplicate_timestamp():
    conn = make_db()

    conn.executemany("""
        INSERT INTO market_ticks (id, tradingsymbol, received_at)
        VALUES (?, ?, ?)
    """, [
        (10, "A", "2026-11-25T09:01:00+00:00"),
        (11, "A", "2026-11-25T09:01:00+00:00"),
    ])

    result = snapshot.latest_ticks_at_cutoff(
        conn,
        ["A"],
        "2026-11-25T09:02:00+00:00",
    )

    assert result["A"]["id"] == 11

    conn.close()


def test_latest_ticks_at_cutoff_omits_symbols_without_eligible_ticks():
    conn = make_db()

    conn.execute("""
        INSERT INTO market_ticks (id, tradingsymbol, received_at)
        VALUES (?, ?, ?)
    """, (1, "A", "2026-11-25T09:03:00+00:00"))

    result = snapshot.latest_ticks_at_cutoff(
        conn,
        ["A", "B"],
        "2026-11-25T09:02:00+00:00",
    )

    assert result == {}

    conn.close()


def test_latest_ticks_at_cutoff_empty_symbols_returns_empty_dict():
    conn = make_db()

    result = snapshot.latest_ticks_at_cutoff(
        conn,
        [],
        "2026-11-25T09:02:00+00:00",
    )

    assert result == {}

    conn.close()
