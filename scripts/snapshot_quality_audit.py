import sqlite3
from datetime import datetime, timezone
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "nifty_bot.sqlite3"

MAX_TICK_AGE_SECONDS = 10
MAX_CHAIN_SPREAD_SECONDS = 3
FLOAT_TOLERANCE_SECONDS = 0.00001


def parse_time(value):
    if not value:
        return None

    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None

    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)

    return result.astimezone(timezone.utc)


def audit_snapshot(conn, snapshot):
    snapshot_id = snapshot["id"]

    details = conn.execute("""
        SELECT
            id, tradingsymbol, option_type, tick_age_seconds,
            market_tick_id, tick_received_at, oi
        FROM option_chain_snapshot_details
        WHERE snapshot_id = ?
        ORDER BY id
    """, (snapshot_id,)).fetchall()

    expected = snapshot["expected_contracts"]
    detail_count = len(details)

    if detail_count == 0:
        return {
            "id": snapshot_id,
            "status": "NO_DETAILS",
            "issues": ["Snapshot has no detail rows"],
        }

    audit_fields_present = [
        row["market_tick_id"] is not None
        and row["tick_received_at"] is not None
        for row in details
    ]

    if not any(audit_fields_present):
        return {
            "id": snapshot_id,
            "status": "LEGACY_NO_AUDIT_DATA",
            "issues": [],
        }

    if not all(audit_fields_present):
        return {
            "id": snapshot_id,
            "status": "AUDIT_INCOMPLETE",
            "issues": ["Some detail rows lack tick IDs or timestamps"],
        }

    issues = []

    if detail_count != expected:
        issues.append(
            f"Detail count mismatch: expected {expected}, got {detail_count}"
        )

    fresh = []
    for row in details:
        age = row["tick_age_seconds"]

        if age is not None and 0 <= age <= MAX_TICK_AGE_SECONDS:
            fresh.append(row)

    fresh_calls = sum(row["option_type"] == "CE" for row in fresh)
    fresh_puts = sum(row["option_type"] == "PE" for row in fresh)

    expected_per_side = expected // 2
    reconstructed_complete = (
        detail_count == expected
        and fresh_calls == expected_per_side
        and fresh_puts == expected_per_side
    )

    if snapshot["fresh_contracts"] != len(fresh):
        issues.append(
            "Fresh count mismatch: "
            f"stored {snapshot['fresh_contracts']}, reconstructed {len(fresh)}"
        )

    if len(fresh) != len([
        row for row in details
        if row["tick_age_seconds"] is not None
        and 0 <= row["tick_age_seconds"] <= MAX_TICK_AGE_SECONDS
    ]):
        issues.append("Fresh contract classification is inconsistent")

    tick_ids = [row["market_tick_id"] for row in details]
    placeholders = ",".join("?" for _ in tick_ids)

    source_rows = conn.execute(
        f"""
        SELECT id, tradingsymbol, received_at
        FROM market_ticks
        WHERE id IN ({placeholders})
        """,
        tick_ids,
    ).fetchall()

    source_by_id = {row["id"]: row for row in source_rows}

    for row in details:
        source = source_by_id.get(row["market_tick_id"])

        if source is None:
            issues.append(
                f"Unmatched source tick ID for {row['tradingsymbol']}"
            )
            continue

        if source["tradingsymbol"] != row["tradingsymbol"]:
            issues.append(
                f"Source symbol mismatch for {row['tradingsymbol']}"
            )

        source_time = parse_time(source["received_at"])
        saved_time = parse_time(row["tick_received_at"])

        if source_time is None or saved_time is None:
            issues.append(
                f"Invalid source or saved timestamp for {row['tradingsymbol']}"
            )
        elif source_time != saved_time:
            issues.append(
                f"Timestamp mismatch for {row['tradingsymbol']}"
            )

    timestamps = [
        parse_time(row["tick_received_at"])
        for row in fresh
    ]

    if timestamps and all(value is not None for value in timestamps):
        reconstructed_spread = (
            max(timestamps) - min(timestamps)
        ).total_seconds()
    else:
        reconstructed_spread = None

    stored_spread = snapshot["chain_spread_seconds"]

    if reconstructed_spread is None:
        if fresh:
            issues.append("Could not reconstruct fresh-contract timestamp spread")
    elif stored_spread is None:
        issues.append("Stored chain spread is missing")
    elif abs(reconstructed_spread - stored_spread) > FLOAT_TOLERANCE_SECONDS:
        issues.append(
            "Spread mismatch: "
            f"stored {stored_spread:.6f}s, "
            f"reconstructed {reconstructed_spread:.6f}s"
        )

    reconstructed_synchronized = (
        reconstructed_complete
        and reconstructed_spread is not None
        and reconstructed_spread <= MAX_CHAIN_SPREAD_SECONDS
    )

    stored_complete = bool(snapshot["is_complete"])
    stored_synchronized = bool(snapshot["is_synchronized"])

    if stored_complete != reconstructed_complete:
        issues.append(
            "Completeness flag mismatch: "
            f"stored {stored_complete}, reconstructed {reconstructed_complete}"
        )

    if stored_synchronized != reconstructed_synchronized:
        issues.append(
            "Synchronization flag mismatch: "
            f"stored {stored_synchronized}, "
            f"reconstructed {reconstructed_synchronized}"
        )

    all_oi_available = all(row["oi"] is not None for row in details)
    reconstructed_analytics_valid = (
        reconstructed_synchronized and all_oi_available
    )

    if bool(snapshot["analytics_valid"]) != reconstructed_analytics_valid:
        issues.append(
            "Analytics-valid flag mismatch: "
            f"stored {bool(snapshot['analytics_valid'])}, "
            f"reconstructed {reconstructed_analytics_valid}"
        )

    return {
        "id": snapshot_id,
        "status": "MISMATCH" if issues else "AUDITABLE",
        "issues": issues,
        "detail_count": detail_count,
        "fresh_count": len(fresh),
        "fresh_calls": fresh_calls,
        "fresh_puts": fresh_puts,
        "stored_spread": stored_spread,
        "reconstructed_spread": reconstructed_spread,
        "stored_synchronized": stored_synchronized,
        "reconstructed_synchronized": reconstructed_synchronized,
    }


def main():
    if not DB_PATH.exists():
        raise SystemExit(f"Database not found: {DB_PATH}")

    conn = sqlite3.connect(
        f"file:{DB_PATH}?mode=ro",
        uri=True,
    )
    conn.row_factory = sqlite3.Row

    try:
        snapshots = conn.execute("""
            SELECT *
            FROM option_chain_snapshots
            ORDER BY id
        """).fetchall()

        results = [
            audit_snapshot(conn, snapshot)
            for snapshot in snapshots
        ]

        counts = {}
        for result in results:
            counts[result["status"]] = (
                counts.get(result["status"], 0) + 1
            )

        print("=" * 90)
        print("NIFTY SNAPSHOT QUALITY AUDIT")
        print("=" * 90)
        print("READ-ONLY AUDIT — NO DATABASE UPDATES OR TRADING SIGNALS")
        print(f"Database: {DB_PATH}")
        print(f"Synchronization threshold: {MAX_CHAIN_SPREAD_SECONDS:.1f} seconds")
        print(f"Freshness threshold: {MAX_TICK_AGE_SECONDS} seconds")
        print(f"Snapshots examined: {len(results)}")

        print("\n===== AUDIT SUMMARY =====")
        for status in (
            "AUDITABLE",
            "LEGACY_NO_AUDIT_DATA",
            "AUDIT_INCOMPLETE",
            "MISMATCH",
            "NO_DETAILS",
        ):
            print(f"{status}: {counts.get(status, 0)}")

        print("\n===== RECENT SNAPSHOTS =====")
        for result in results[-10:]:
            spread = result.get("reconstructed_spread")
            spread_text = (
                f"{spread:.6f}s" if spread is not None else "N/A"
            )
            print(
                f"ID {result['id']}: {result['status']} "
                f"| reconstructed spread: {spread_text}"
            )

            for issue in result["issues"]:
                print(f"  - {issue}")

        mismatches = [
            result for result in results
            if result["status"] in ("MISMATCH", "AUDIT_INCOMPLETE", "NO_DETAILS")
        ]

        print("\n===== AUDIT CONCLUSION =====")
        if mismatches:
            print(f"Snapshots requiring investigation: {len(mismatches)}")
        else:
            print("No mismatches or incomplete audit records found.")

        print("END OF READ-ONLY AUDIT")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
