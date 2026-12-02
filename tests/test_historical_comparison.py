import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import historical_comparison as hc


def make_snapshot_db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row

    conn.execute("""
        CREATE TABLE option_chain_snapshots (
            id INTEGER PRIMARY KEY,
            snapshot_time TEXT,
            trading_date TEXT,
            expiry TEXT,
            analytics_valid INTEGER
        )
    """)

    conn.execute("""
        CREATE TABLE option_chain_snapshot_details (
            snapshot_id INTEGER,
            tradingsymbol TEXT,
            strike REAL,
            option_type TEXT,
            oi INTEGER,
            volume INTEGER,
            ltp REAL
        )
    """)

    return conn


def test_reference_snapshot_selects_closest_valid_candidate():
    conn = make_snapshot_db()

    rows = [
        (1, "2026-11-25T11:59:50", "2026-11-25", "2026-12-01", 1),
        (2, "2026-11-25T12:00:08", "2026-11-25", "2026-12-01", 1),
        (3, "2026-11-25T12:00:04", "2026-11-25", "2026-12-08", 1),
        (4, "2026-11-25T12:00:05", "2026-11-24", "2026-12-01", 1),
        (5, "2026-11-25T12:00:06", "2026-11-25", "2026-12-01", 0),
    ]

    conn.executemany(
        "INSERT INTO option_chain_snapshots VALUES (?, ?, ?, ?, ?)",
        rows,
    )

    latest = {
        "snapshot_time": "2026-11-25T12:05:00",
        "trading_date": "2026-11-25",
        "expiry": "2026-12-01",
    }

    result = hc.find_reference_snapshot(conn, latest, 300)

    assert result["id"] == 2
    conn.close()


def test_reference_snapshot_rejects_candidates_outside_tolerance():
    conn = make_snapshot_db()

    conn.execute("""
        INSERT INTO option_chain_snapshots
        VALUES (1, '2026-11-25T11:59:40', '2026-11-25', '2026-12-01', 1)
    """)

    latest = {
        "snapshot_time": "2026-11-25T12:05:00",
        "trading_date": "2026-11-25",
        "expiry": "2026-12-01",
    }

    assert hc.find_reference_snapshot(conn, latest, 300) is None
    conn.close()


def test_load_details_indexes_rows_by_trading_symbol():
    conn = make_snapshot_db()

    conn.execute("""
        INSERT INTO option_chain_snapshot_details
        VALUES (10, 'NIFTY26D0125900CE', 25900, 'CE', 1500, 5000, 125.50)
    """)

    result = hc.load_details(conn, 10)

    assert list(result) == ["NIFTY26D0125900CE"]
    assert result["NIFTY26D0125900CE"]["oi"] == 1500
    assert result["NIFTY26D0125900CE"]["ltp"] == 125.50
    conn.close()


def test_comparison_reports_contract_boundary_and_matched_oi(capsys):
    conn = make_snapshot_db()

    conn.executemany("""
        INSERT INTO option_chain_snapshot_details
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, [
        (1, "NIFTY26D0125900CE", 25900, "CE", 100, 1000, 100.0),
        (1, "NIFTY26D0125800PE", 25800, "PE", 200, 2000, 90.0),
        (2, "NIFTY26D0125900CE", 25900, "CE", 150, 1300, 105.0),
        (2, "NIFTY26D0125700PE", 25700, "PE", 80, 500, 85.0),
    ])

    reference = {
        "id": 1,
        "snapshot_time": "2026-11-25T12:00:00",
        "spot": 25900.0,
        "pcr": 0.95,
        "total_call_oi": 100,
        "total_put_oi": 200,
    }

    latest = {
        "id": 2,
        "snapshot_time": "2026-11-25T12:05:00",
        "spot": 25910.0,
        "pcr": 0.96,
        "total_call_oi": 150,
        "total_put_oi": 80,
    }

    hc.print_comparison(conn, latest, reference, "TEST", 300)

    output = capsys.readouterr().out

    assert "Current contracts:       2" in output
    assert "Reference contracts:     2" in output
    assert "Matching contracts:      1" in output
    assert "Added contracts:         1" in output
    assert "Dropped contracts:       1" in output
    assert "COVERAGE WARNING" in output
    assert "NIFTY26D0125700PE" in output
    assert "NIFTY26D0125800PE" in output
    assert "Matched-contract CE OI change: +50" in output
    assert "Matched-contract PE OI change: +0" in output
    assert "Full-universe Call OI" in output
    assert "Full-universe Put OI" in output

    conn.close()
