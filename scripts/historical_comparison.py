import sqlite3
from datetime import datetime, timedelta
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "nifty_bot.sqlite3"

INTERVALS = {
    "1 MINUTE": 60,
    "3 MINUTES": 180,
    "5 MINUTES": 300,
}

MAX_TOLERANCE_SECONDS = 15


def parse_time(value):
    return datetime.fromisoformat(value)


def load_latest_snapshot(conn):
    return conn.execute("""
        SELECT *
        FROM option_chain_snapshots
        WHERE analytics_valid = 1
        ORDER BY snapshot_time DESC
        LIMIT 1
    """).fetchone()


def find_reference_snapshot(conn, latest, target_seconds):
    latest_time = parse_time(latest["snapshot_time"])
    target_time = latest_time - timedelta(seconds=target_seconds)

    rows = conn.execute("""
        SELECT *
        FROM option_chain_snapshots
        WHERE analytics_valid = 1
          AND trading_date = ?
          AND expiry = ?
          AND snapshot_time < ?
        ORDER BY snapshot_time DESC
    """, (
        latest["trading_date"],
        latest["expiry"],
        latest["snapshot_time"],
    )).fetchall()

    candidates = []

    for row in rows:
        difference = abs(
            (parse_time(row["snapshot_time"]) - target_time).total_seconds()
        )

        if difference <= MAX_TOLERANCE_SECONDS:
            candidates.append((difference, row))

    if not candidates:
        return None

    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def load_details(conn, snapshot_id):
    rows = conn.execute("""
        SELECT
            tradingsymbol,
            strike,
            option_type,
            oi,
            volume,
            ltp
        FROM option_chain_snapshot_details
        WHERE snapshot_id = ?
    """, (snapshot_id,)).fetchall()

    return {row["tradingsymbol"]: row for row in rows}


def print_value_change(label, current, previous, decimals=0):
    if current is None or previous is None:
        print(f"{label:<22} Current: N/A | Previous: N/A | Change: N/A")
        return

    change = current - previous

    if decimals == 0:
        print(
            f"{label:<22} Current: {current:,.0f} | "
            f"Previous: {previous:,.0f} | Change: {change:+,.0f}"
        )
    else:
        print(
            f"{label:<22} Current: {current:.{decimals}f} | "
            f"Previous: {previous:.{decimals}f} | "
            f"Change: {change:+.{decimals}f}"
        )


def print_comparison(conn, latest, reference, label, seconds):
    latest_time = parse_time(latest["snapshot_time"])
    reference_time = parse_time(reference["snapshot_time"])

    actual_seconds = (latest_time - reference_time).total_seconds()

    print("\n" + "=" * 100)
    print(f"{label} COMPARISON")
    print("=" * 100)

    print(f"Latest snapshot ID:   {latest['id']}")
    print(f"Reference snapshot:   {reference['id']}")
    print(f"Actual time gap:      {actual_seconds:.1f} seconds")
    print(f"Target time gap:      {seconds} seconds")

    print("\nAGGREGATE CHANGES")
    print("-" * 100)

    metrics = [
        ("NIFTY spot", "spot", 2),
        ("PCR", "pcr", 4),
        ("Full-universe Call OI", "total_call_oi", 0),
        ("Full-universe Put OI", "total_put_oi", 0),
    ]

    for metric_label, field, decimals in metrics:
        print_value_change(
            metric_label,
            latest[field],
            reference[field],
            decimals
        )

    latest_details = load_details(conn, latest["id"])
    reference_details = load_details(conn, reference["id"])

    common_symbols = set(latest_details) & set(reference_details)
    added_symbols = set(latest_details) - set(reference_details)
    dropped_symbols = set(reference_details) - set(latest_details)

    print("\nCONTRACT COVERAGE")
    print("-" * 100)
    print(f"Current contracts:       {len(latest_details)}")
    print(f"Reference contracts:     {len(reference_details)}")
    print(f"Matching contracts:      {len(common_symbols)}")
    print(f"Added contracts:         {len(added_symbols)}")
    print(f"Dropped contracts:       {len(dropped_symbols)}")

    if added_symbols or dropped_symbols:
        print("COVERAGE WARNING: Aggregate OI changes include contracts")
        print("entering or leaving the tracked option universe.")
        print("Matched-contract OI changes exclude these boundary effects.")
        print("Added:", ", ".join(sorted(added_symbols)) or "None")
        print("Dropped:", ", ".join(sorted(dropped_symbols)) or "None")
    else:
        print("Coverage: All contracts match.")

    changes = []

    for symbol, current in latest_details.items():
        previous = reference_details.get(symbol)

        if previous is None:
            continue

        changes.append({
            "symbol": symbol,
            "strike": current["strike"],
            "type": current["option_type"],
            "oi_change": (
                current["oi"] - previous["oi"]
                if current["oi"] is not None
                and previous["oi"] is not None else None
            ),
            "volume_change": (
                current["volume"] - previous["volume"]
                if current["volume"] is not None
                and previous["volume"] is not None else None
            ),
            "ltp_change": (
                current["ltp"] - previous["ltp"]
                if current["ltp"] is not None
                and previous["ltp"] is not None else None
            ),
            "current_ltp": current["ltp"],
            "previous_ltp": previous["ltp"],
        })

    for option_type in ('CE', 'PE'):
        matched_oi_change = sum(
            item['oi_change'] for item in changes
            if item['type'] == option_type
            and item['oi_change'] is not None
        )
        print(f"Matched-contract {option_type} OI change: {matched_oi_change:+,}")

    for option_type in ("CE", "PE"):
        selected = [
            item for item in changes
            if item["type"] == option_type
        ]

        print(f"\n{option_type} — LARGEST OI CHANGES")
        print("-" * 75)

        valid = [item for item in selected if item["oi_change"] is not None]
        valid.sort(
            key=lambda item: abs(item["oi_change"]),
            reverse=True
        )

        for item in valid[:5]:
            print(
                f"Strike {item['strike']:>7.0f} | "
                f"OI change: {item['oi_change']:+,}"
            )

        print(f"\n{option_type} — LARGEST PREMIUM MOVEMENTS")
        print("-" * 75)

        valid = [item for item in selected if item["ltp_change"] is not None]
        valid.sort(
            key=lambda item: abs(item["ltp_change"]),
            reverse=True
        )

        for item in valid[:5]:
            print(
                f"Strike {item['strike']:>7.0f} | "
                f"Previous: {item['previous_ltp']:>8.2f} | "
                f"Current: {item['current_ltp']:>8.2f} | "
                f"Change: {item['ltp_change']:+.2f}"
            )

        print(f"\n{option_type} — LARGEST VOLUME CHANGES")
        print("-" * 75)

        valid = [
            item for item in selected
            if item["volume_change"] is not None
        ]
        valid.sort(
            key=lambda item: abs(item["volume_change"]),
            reverse=True
        )

        for item in valid[:5]:
            print(
                f"Strike {item['strike']:>7.0f} | "
                f"Volume change: {item['volume_change']:+,}"
            )


def main():
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Database not found: {DB_PATH}")

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    try:
        latest = load_latest_snapshot(conn)

        print("=" * 100)
        print("NIFTY HISTORICAL SNAPSHOT COMPARISON")
        print("=" * 100)
        print("READ-ONLY ANALYTICS — NO TRADING SIGNALS OR ORDERS")
        print("Matched-contract changes exclude contracts entering or leaving the tracked option universe.")

        if latest is None:
            print("\nNo valid snapshots available.")
            return

        latest_time = parse_time(latest["snapshot_time"])

        print(f"\nLatest valid snapshot ID: {latest['id']}")
        print(
            "Latest snapshot time (IST): "
            + latest_time.astimezone().strftime("%Y-%m-%d %H:%M:%S")
        )
        print(f"NIFTY spot: {latest['spot']}")
        print(f"PCR: {latest['pcr']}")

        for label, seconds in INTERVALS.items():
            reference = find_reference_snapshot(
                conn, latest, seconds
            )

            if reference is None:
                print("\n" + "=" * 100)
                print(f"{label} COMPARISON")
                print("=" * 100)
                print(
                    "INSUFFICIENT HISTORY: No valid earlier snapshot "
                    f"within {MAX_TOLERANCE_SECONDS} seconds of the target."
                )
                continue

            print_comparison(
                conn, latest, reference, label, seconds
            )

        print("\n" + "=" * 100)
        print("END OF HISTORICAL COMPARISON")
        print("=" * 100)
        print("All values are raw quantity changes, not lot counts.")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
