import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import option_chain_snapshot as snapshot


def make_db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row

    conn.execute("""
        CREATE TABLE option_chain_snapshots (
            id INTEGER PRIMARY KEY,
            snapshot_time TEXT,
            trading_date TEXT,
            expiry TEXT,
            spot REAL,
            atm_strike INTEGER,
            expected_contracts INTEGER,
            fresh_contracts INTEGER,
            chain_spread_seconds REAL,
            total_call_oi INTEGER,
            total_put_oi INTEGER,
            pcr REAL,
            call_oi_change INTEGER,
            put_oi_change INTEGER,
            call_volume_change INTEGER,
            put_volume_change INTEGER,
            is_complete INTEGER,
            is_synchronized INTEGER,
            analytics_valid INTEGER,
            quality_message TEXT
        )
    """)

    conn.execute("""
        CREATE TABLE option_chain_snapshot_details (
            id INTEGER PRIMARY KEY,
            snapshot_id INTEGER,
            tradingsymbol TEXT,
            strike REAL,
            option_type TEXT,
            lot_size INTEGER,
            ltp REAL,
            oi INTEGER,
            oi_change INTEGER,
            volume INTEGER,
            volume_change INTEGER,
            bid REAL,
            ask REAL,
            spread REAL,
            spread_pct REAL,
            tick_age_seconds REAL,
            market_tick_id INTEGER,
            tick_received_at TEXT
        )
    """)

    return conn


def make_chain():
    common = {
        "lot_size": 65,
        "oi_change": 100,
        "volume": 5000,
        "volume_change": 500,
        "bid": 100.0,
        "ask": 101.0,
        "spread": 1.0,
        "spread_pct": 0.995,
        "age": 0.5,
        "market_tick_id": 1001,
        "tick_received_at": "2026-11-25T07:00:00+00:00",
        "status": "FRESH",
    }

    return [
        {
            **common,
            "symbol": "NIFTY26D0125900CE",
            "strike": 25900,
            "type": "CE",
            "ltp": 100.5,
            "oi": 15000,
        },
        {
            **common,
            "symbol": "NIFTY26D0125900PE",
            "strike": 25900,
            "type": "PE",
            "ltp": 110.5,
            "oi": 18000,
        },
    ]


def make_persist_args():
    return {
        "snapshot_time": datetime(2026, 11, 25, 7, 0, tzinfo=timezone.utc),
        "trading_date": "2026-11-25",
        "expiry": "2026-12-01",
        "spot": 25900.0,
        "atm": 25900,
        "expected_count": 2,
        "chain": make_chain(),
        "chain_spread": 1.5,
        "call_oi": 15000,
        "put_oi": 18000,
        "pcr": 1.2,
        "call_oi_change": 100,
        "put_oi_change": 200,
        "call_volume_change": 300,
        "put_volume_change": 400,
        "complete": True,
        "synchronized": True,
        "analytics_valid": True,
    }


def test_persist_snapshot_saves_header_quality_and_details():
    conn = make_db()

    snapshot_id = snapshot.persist_snapshot(
        conn=conn,
        **make_persist_args(),
    )

    header = conn.execute(
        "SELECT * FROM option_chain_snapshots WHERE id = ?",
        (snapshot_id,),
    ).fetchone()

    details = conn.execute(
        """
        SELECT * FROM option_chain_snapshot_details
        WHERE snapshot_id = ?
        ORDER BY option_type
        """,
        (snapshot_id,),
    ).fetchall()

    assert header["expected_contracts"] == 2
    assert header["fresh_contracts"] == 2
    assert header["is_complete"] == 1
    assert header["is_synchronized"] == 1
    assert header["analytics_valid"] == 1
    assert header["quality_message"] == (
        "Complete, synchronized and OI validated"
    )

    assert len(details) == 2
    assert {row["option_type"] for row in details} == {"CE", "PE"}
    assert {row["tradingsymbol"] for row in details} == {
        "NIFTY26D0125900CE",
        "NIFTY26D0125900PE",
    }

    assert {row["market_tick_id"] for row in details} == {1001}
    assert {row["tick_received_at"] for row in details} == {
        "2026-11-25T07:00:00+00:00"
    }
    conn.close()


def test_persist_snapshot_rejects_wrong_detail_count():
    conn = make_db()
    args = make_persist_args()
    args["expected_count"] = 3

    with pytest.raises(
        ValueError,
        match="Expected 3 detail rows; got 2",
    ):
        snapshot.persist_snapshot(conn=conn, **args)

    assert conn.execute(
        "SELECT COUNT(*) FROM option_chain_snapshots"
    ).fetchone()[0] == 0

    conn.close()


def test_persist_snapshot_rolls_back_header_if_detail_insert_fails():
    conn = make_db()

    conn.execute("""
        CREATE TRIGGER reject_snapshot_detail
        BEFORE INSERT ON option_chain_snapshot_details
        BEGIN
            SELECT RAISE(ABORT, 'simulated detail insert failure');
        END
    """)

    with pytest.raises(
        sqlite3.IntegrityError,
        match="simulated detail insert failure",
    ):
        snapshot.persist_snapshot(
            conn=conn,
            **make_persist_args(),
        )

    header_count = conn.execute(
        "SELECT COUNT(*) FROM option_chain_snapshots"
    ).fetchone()[0]

    detail_count = conn.execute(
        "SELECT COUNT(*) FROM option_chain_snapshot_details"
    ).fetchone()[0]

    assert header_count == 0
    assert detail_count == 0

    conn.close()
