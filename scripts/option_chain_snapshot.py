import csv
import json
import math
import sqlite3
from datetime import datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parents[1]
DB_FILE = BASE_DIR / "data" / "nifty_bot.sqlite3"
INSTRUMENT_FILE = BASE_DIR / "data" / "nfo_instruments.csv"

IST = ZoneInfo("Asia/Kolkata")

MAX_TICK_AGE_SECONDS = 10
MAX_CHAIN_SPREAD_SECONDS = 3
STRIKES_EACH_SIDE = 5
STRIKE_STEP = 50


def parse_time(value):
    if not value:
        return None

    dt = datetime.fromisoformat(value)

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    return dt.astimezone(timezone.utc)


def load_instruments():
    instruments = {}

    with INSTRUMENT_FILE.open(newline="") as f:
        for row in csv.DictReader(f):
            if (
                row.get("name") == "NIFTY"
                and row.get("exchange") == "NFO"
                and row.get("segment") == "NFO-OPT"
                and row.get("instrument_type") in ("CE", "PE")
            ):
                instruments[row["tradingsymbol"]] = {
                    "expiry": row["expiry"],
                    "strike": float(row["strike"]),
                    "lot_size": int(row["lot_size"]),
                    "option_type": row["instrument_type"],
                }

    return instruments


def latest_tick(conn, symbol):
    return conn.execute("""
        SELECT *
        FROM market_ticks
        WHERE tradingsymbol = ?
        ORDER BY id DESC
        LIMIT 1
    """, (symbol,)).fetchone()


def latest_ticks_at_cutoff(conn, symbols, cutoff):
    """Return the latest tick per symbol received at or before cutoff."""

    symbols = tuple(dict.fromkeys(symbols))

    if not symbols:
        return {}

    placeholders = ",".join("?" for _ in symbols)

    query = f"""
        WITH latest_times AS (
            SELECT tradingsymbol, MAX(received_at) AS received_at
            FROM market_ticks
            WHERE tradingsymbol IN ({placeholders})
              AND received_at <= ?
            GROUP BY tradingsymbol
        )
        SELECT m.*
        FROM market_ticks AS m
        JOIN latest_times AS latest
          ON latest.tradingsymbol = m.tradingsymbol
         AND latest.received_at = m.received_at
        WHERE m.id = (
            SELECT MAX(m2.id)
            FROM market_ticks AS m2
            WHERE m2.tradingsymbol = m.tradingsymbol
              AND m2.received_at = m.received_at
        )
    """

    rows = conn.execute(query, symbols + (cutoff,)).fetchall()
    return {row["tradingsymbol"]: row for row in rows}


def first_session_tick(conn, symbol, session_start):
    return conn.execute("""
        SELECT volume_traded, volume, open_interest, oi
        FROM market_ticks
        WHERE tradingsymbol = ?
          AND received_at >= ?
        ORDER BY id ASC
        LIMIT 1
    """, (symbol, session_start)).fetchone()


def get_oi(row):
    if row["open_interest"] is not None:
        return row["open_interest"]

    return row["oi"]


def get_volume(row):
    if row["volume_traded"] is not None:
        return row["volume_traded"]

    return row["volume"]


def get_depth_prices(row):
    try:
        depth = json.loads(row["depth_json"] or "{}")

        buys = depth.get("buy", [])
        sells = depth.get("sell", [])

        bid = buys[0].get("price") if buys else None
        ask = sells[0].get("price") if sells else None

        return bid, ask

    except (ValueError, TypeError, AttributeError, IndexError):
        return None, None


def format_number(value, decimals=0):
    if value is None:
        return "-"

    if decimals == 0:
        return f"{value:,.0f}"

    return f"{value:,.{decimals}f}"




def quality_message_for_snapshot(complete, synchronized, analytics_valid):
    """Return the established human-readable snapshot quality message."""

    if analytics_valid:
        return "Complete, synchronized and OI validated"
    elif not complete:
        return "Incomplete contract data"
    elif not synchronized:
        return "Chain synchronization failed"
    else:
        return "OI data unavailable"


def persist_snapshot(
    conn,
    snapshot_time,
    trading_date,
    expiry,
    spot,
    atm,
    expected_count,
    chain,
    chain_spread,
    call_oi,
    put_oi,
    pcr,
    call_oi_change,
    put_oi_change,
    call_volume_change,
    put_volume_change,
    complete,
    synchronized,
    analytics_valid,
):
    """Save one snapshot and all expected contract rows atomically."""

    if len(chain) != expected_count:
        raise ValueError(
            f"Expected {expected_count} detail rows; got {len(chain)}"
        )

    quality_message = quality_message_for_snapshot(
        complete, synchronized, analytics_valid
    )

    with conn:
        cursor = conn.execute("""
            INSERT INTO option_chain_snapshots (
                snapshot_time,
                trading_date,
                expiry,
                spot,
                atm_strike,
                expected_contracts,
                fresh_contracts,
                chain_spread_seconds,
                total_call_oi,
                total_put_oi,
                pcr,
                call_oi_change,
                put_oi_change,
                call_volume_change,
                put_volume_change,
                is_complete,
                is_synchronized,
                analytics_valid,
                quality_message
            )
            VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
        """, (
            snapshot_time.isoformat(),
            trading_date,
            expiry,
            spot,
            atm,
            expected_count,
            sum(x["status"] == "FRESH" for x in chain),
            chain_spread,
            call_oi,
            put_oi,
            pcr,
            call_oi_change,
            put_oi_change,
            call_volume_change,
            put_volume_change,
            int(complete),
            int(synchronized),
            int(analytics_valid),
            quality_message,
        ))

        snapshot_id = cursor.lastrowid

        details = []

        for item in chain:
            details.append((
                snapshot_id,
                item["symbol"],
                item["strike"],
                item["type"],
                item["lot_size"],
                item["ltp"],
                item["oi"],
                item["oi_change"],
                item["volume"],
                item["volume_change"],
                item["bid"],
                item["ask"],
                item["spread"],
                item["spread_pct"],
                item["age"],
                item["market_tick_id"],
                item["tick_received_at"],
            ))

        conn.executemany("""
            INSERT INTO option_chain_snapshot_details (
                snapshot_id,
                tradingsymbol,
                strike,
                option_type,
                lot_size,
                ltp,
                oi,
                oi_change,
                volume,
                volume_change,
                bid,
                ask,
                spread,
                spread_pct,
                tick_age_seconds,
                market_tick_id,
                tick_received_at
            )
            VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
        """, details)

    return snapshot_id


def validate_chain_quality(chain, selected_strikes, missing, stale):
    """Validate option-chain completeness, synchronization and OI quality."""

    fresh = [
        item for item in chain
        if item["status"] == "FRESH"
    ]

    calls = [
        item for item in chain
        if item["type"] == "CE"
    ]

    puts = [
        item for item in chain
        if item["type"] == "PE"
    ]

    fresh_calls = [
        item for item in calls
        if item["status"] == "FRESH"
    ]

    fresh_puts = [
        item for item in puts
        if item["status"] == "FRESH"
    ]

    complete = (
        len(fresh_calls) == len(selected_strikes)
        and len(fresh_puts) == len(selected_strikes)
        and not missing
        and not stale
    )

    chain_spread = None
    if fresh:
        timestamps = [
            item["received"] for item in fresh
        ]
        chain_spread = (
            max(timestamps) - min(timestamps)
        ).total_seconds()

    synchronized = (
        complete
        and chain_spread is not None
        and chain_spread <= MAX_CHAIN_SPREAD_SECONDS
    )

    all_oi_available = all(
        item["oi"] is not None for item in chain
    )

    analytics_valid = synchronized and all_oi_available

    return {
        "complete": complete,
        "chain_spread": chain_spread,
        "synchronized": synchronized,
        "all_oi_available": all_oi_available,
        "analytics_valid": analytics_valid,
    }


def main():
    if not DB_FILE.exists():
        raise SystemExit(f"Database not found: {DB_FILE}")

    if not INSTRUMENT_FILE.exists():
        raise SystemExit(
            f"Instrument master not found: {INSTRUMENT_FILE}"
        )

    now = datetime.now(timezone.utc)
    today_ist = datetime.now(IST).date()

    session_start = datetime.combine(
        today_ist,
        time(9, 15),
        tzinfo=IST
    ).astimezone(timezone.utc).isoformat()

    instruments = load_instruments()

    conn = sqlite3.connect(DB_FILE, timeout=30)
    conn.row_factory = sqlite3.Row

    try:
        # -------------------------------------------------
        # NIFTY SPOT
        # -------------------------------------------------

        cutoff_dt = datetime.now(timezone.utc)
        cutoff = cutoff_dt.isoformat()
        conn.execute("BEGIN")

        spot_ticks = latest_ticks_at_cutoff(
            conn,
            ["NIFTY 50"],
            cutoff
        )
        spot_row = spot_ticks.get("NIFTY 50")

        if not spot_row:
            raise SystemExit("No NIFTY 50 spot data found.")

        spot = float(spot_row["last_price"])
        spot_time = parse_time(spot_row["received_at"])

        if spot_time is None:
            raise SystemExit("NIFTY spot timestamp is unavailable.")

        spot_age = (cutoff_dt - spot_time).total_seconds()

        if spot_age < 0 or spot_age > MAX_TICK_AGE_SECONDS:
            raise SystemExit(
                f"NIFTY spot data is stale or invalid: "
                f"{spot_age:.1f} seconds. "
                "Start the collector and retry."
            )

        # -------------------------------------------------
        # EXPIRY AND STRIKE SELECTION
        # -------------------------------------------------

        today_expiries = sorted({
            data["expiry"]
            for data in instruments.values()
            if data["expiry"] >= today_ist.isoformat()
        })

        if not today_expiries:
            raise SystemExit("No upcoming NIFTY option expiry found.")

        expiry = today_expiries[0]

        atm = int(
            math.floor(spot / STRIKE_STEP + 0.5) * STRIKE_STEP
        )

        selected_strikes = {
            atm + i * STRIKE_STEP
            for i in range(
                -STRIKES_EACH_SIDE,
                STRIKES_EACH_SIDE + 1
            )
        }

        expected = {}

        for symbol, metadata in instruments.items():
            if metadata["expiry"] != expiry:
                continue

            if metadata["strike"] not in selected_strikes:
                continue

            expected[(metadata["strike"], metadata["option_type"])] = (
                symbol,
                metadata
            )

        expected_count = len(selected_strikes) * 2

        if len(expected) != expected_count:
            raise SystemExit(
                f"Instrument master contains only {len(expected)} "
                f"of {expected_count} expected contracts. "
                "Check the NFO instrument master."
            )

        # -------------------------------------------------
        # SELECT OPTION TICKS AND BASELINES AT THE SAME CUTOFF

        option_symbols = [
            symbol
            for symbol, metadata in expected.values()
        ]

        option_ticks = latest_ticks_at_cutoff(
            conn,
            option_symbols,
            cutoff
        )

        first_ticks = {
            symbol: first_session_tick(conn, symbol, session_start)
            for symbol in option_symbols
        }

        # End the read transaction before analytics and persistence.
        conn.commit()

        # BUILD COMPLETE CONTRACT STATUS LIST
        # -------------------------------------------------

        chain = []
        missing = []
        stale = []

        for key, (symbol, metadata) in sorted(expected.items()):
            row = option_ticks.get(symbol)

            item = {
                "symbol": symbol,
                "strike": metadata["strike"],
                "type": metadata["option_type"],
                "lot_size": metadata["lot_size"],
                "ltp": None,
                "oi": None,
                "oi_change": None,
                "volume": None,
                "volume_change": None,
                "bid": None,
                "ask": None,
                "spread": None,
                "spread_pct": None,
                "age": None,
                "received": None,
                "market_tick_id": None,
                "tick_received_at": None,
                "status": "MISSING",
            }

            if row is None:
                missing.append(symbol)
                chain.append(item)
                continue

            received = parse_time(row["received_at"])

            if received is None:
                missing.append(symbol)
                chain.append(item)
                continue

            age = (cutoff_dt - received).total_seconds()

            item["age"] = age
            item["received"] = received
            item["market_tick_id"] = row["id"]
            item["tick_received_at"] = row["received_at"]

            if age < 0 or age > MAX_TICK_AGE_SECONDS:
                item["status"] = "STALE"
                stale.append((symbol, age))
                chain.append(item)
                continue

            item["status"] = "FRESH"
            item["ltp"] = row["last_price"]
            item["oi"] = get_oi(row)
            item["volume"] = get_volume(row)

            # First observation captured by this collector today.
            first = first_ticks.get(symbol)

            if first:
                first_oi = get_oi(first)
                first_volume = get_volume(first)

                if (
                    item["oi"] is not None
                    and first_oi is not None
                ):
                    item["oi_change"] = (
                        item["oi"] - first_oi
                    )

                if (
                    item["volume"] is not None
                    and first_volume is not None
                ):
                    item["volume_change"] = (
                        item["volume"] - first_volume
                    )

            bid, ask = get_depth_prices(row)

            item["bid"] = bid
            item["ask"] = ask

            if (
                bid is not None
                and ask is not None
                and bid > 0
                and ask >= bid
            ):
                item["spread"] = ask - bid

                mid = (ask + bid) / 2

                if mid > 0:
                    item["spread_pct"] = (
                        item["spread"] / mid
                    ) * 100

            chain.append(item)

        # -------------------------------------------------
        # DATA QUALITY AND SYNCHRONIZATION
        # -------------------------------------------------

        # Retain contract counts for snapshot display.
        fresh = [
            item for item in chain
            if item["status"] == "FRESH"
        ]
        fresh_calls = [
            item for item in chain
            if item["type"] == "CE" and item["status"] == "FRESH"
        ]
        fresh_puts = [
            item for item in chain
            if item["type"] == "PE" and item["status"] == "FRESH"
        ]

        quality = validate_chain_quality(
            chain=chain,
            selected_strikes=selected_strikes,
            missing=missing,
            stale=stale,
        )

        complete = quality["complete"]
        chain_spread = quality["chain_spread"]
        synchronized = quality["synchronized"]
        all_oi_available = quality["all_oi_available"]
        analytics_valid = quality["analytics_valid"]

        # -------------------------------------------------
        # AGGREGATE ANALYTICS
        # -------------------------------------------------

        call_oi = None
        put_oi = None
        pcr = None

        call_oi_change = None
        put_oi_change = None

        call_volume_change = None
        put_volume_change = None

        if analytics_valid:
            call_oi = sum(x["oi"] for x in fresh_calls)
            put_oi = sum(x["oi"] for x in fresh_puts)

            if call_oi > 0:
                pcr = put_oi / call_oi

            if all(x["oi_change"] is not None for x in chain):
                call_oi_change = sum(
                    x["oi_change"] for x in fresh_calls
                )

                put_oi_change = sum(
                    x["oi_change"] for x in fresh_puts
                )

            if all(
                x["volume_change"] is not None
                for x in chain
            ):
                call_volume_change = sum(
                    x["volume_change"] for x in fresh_calls
                )

                put_volume_change = sum(
                    x["volume_change"] for x in fresh_puts
                )

        # -------------------------------------------------
        # PERSIST SNAPSHOT AND CONTRACT DETAILS
        # -------------------------------------------------

        snapshot_time = datetime.now(timezone.utc)
        trading_date = snapshot_time.astimezone(IST).date().isoformat()

        snapshot_id = persist_snapshot(
            conn=conn,
            snapshot_time=snapshot_time,
            trading_date=trading_date,
            expiry=expiry,
            spot=spot,
            atm=atm,
            expected_count=expected_count,
            chain=chain,
            chain_spread=chain_spread,
            call_oi=call_oi,
            put_oi=put_oi,
            pcr=pcr,
            call_oi_change=call_oi_change,
            put_oi_change=put_oi_change,
            call_volume_change=call_volume_change,
            put_volume_change=put_volume_change,
            complete=complete,
            synchronized=synchronized,
            analytics_valid=analytics_valid,
        )



        # -------------------------------------------------
        # DISPLAY
        # -------------------------------------------------

        now = datetime.now(timezone.utc)

        print("\n" + "=" * 110)
        print("NIFTY OPTION CHAIN SNAPSHOT — PAPER ANALYTICS")
        print("=" * 110)

        print(
            f"Snapshot time (IST): "
            f"{now.astimezone(IST):%Y-%m-%d %H:%M:%S}"
        )

        print(f"NIFTY spot:              {spot:.2f}")
        print(f"Spot tick age:           {spot_age:.2f} seconds")
        print(f"ATM strike:              {atm}")
        print(f"Expiry:                  {expiry}")
        print(
            f"Fresh contracts:         "
            f"{len(fresh)} / {expected_count}"
        )
        print(
            f"Fresh Calls / Puts:      "
            f"{len(fresh_calls)} / {len(fresh_puts)}"
        )

        if chain_spread is not None:
            print(
                f"Chain timestamp spread:  "
                f"{chain_spread:.2f} seconds"
            )
        else:
            print("Chain timestamp spread:  unavailable")

        print("\n" + "-" * 110)
        print("OPTION CHAIN")
        print("-" * 110)

        print(
            f"{'STRIKE':>7} "
            f"{'CE LTP':>9} {'CE OI':>12} {'CE ΔOI':>11} "
            f"{'CE SPR%':>8} "
            f"{'PE LTP':>9} {'PE OI':>12} {'PE ΔOI':>11} "
            f"{'PE SPR%':>8}"
        )

        for strike in sorted(selected_strikes):
            ce = next(
                (
                    x for x in chain
                    if x["strike"] == strike
                    and x["type"] == "CE"
                ),
                None
            )

            pe = next(
                (
                    x for x in chain
                    if x["strike"] == strike
                    and x["type"] == "PE"
                ),
                None
            )

            def cell(item, field, decimals=0):
                if item is None or item[field] is None:
                    return "-"

                return format_number(
                    item[field],
                    decimals
                )

            print(
                f"{strike:>7.0f} "
                f"{cell(ce, 'ltp', 2):>9} "
                f"{cell(ce, 'oi'):>12} "
                f"{cell(ce, 'oi_change'):>11} "
                f"{cell(ce, 'spread_pct', 2):>8} "
                f"{cell(pe, 'ltp', 2):>9} "
                f"{cell(pe, 'oi'):>12} "
                f"{cell(pe, 'oi_change'):>11} "
                f"{cell(pe, 'spread_pct', 2):>8}"
            )

        print("\n" + "-" * 110)
        print("AGGREGATE ANALYTICS")
        print("-" * 110)

        if analytics_valid:
            print(f"Total Call OI:             {call_oi:,.0f}")
            print(f"Total Put OI:              {put_oi:,.0f}")

            if pcr is not None:
                print(f"PCR (Put OI / Call OI):    {pcr:.4f}")
            else:
                print("PCR: unavailable")

            if call_oi_change is not None:
                print(
                    f"Call OI change since capture: "
                    f"{call_oi_change:,.0f}"
                )
                print(
                    f"Put OI change since capture:  "
                    f"{put_oi_change:,.0f}"
                )
            else:
                print("Aggregate OI change:       unavailable (baseline missing)")

            if call_volume_change is not None:
                print(
                    f"Call volume change:        "
                    f"{call_volume_change:,.0f}"
                )
                print(
                    f"Put volume change:         "
                    f"{put_volume_change:,.0f}"
                )
            else:
                print("Aggregate volume change:  unavailable (baseline missing)")

        else:
            print(
                "PCR:                       SUPPRESSED"
            )
            print(
                "Aggregate OI:              SUPPRESSED"
            )
            print(
                "Reason: chain incomplete, unsynchronized, "
                "or OI unavailable."
            )

        print("\nDATA QUALITY")
        print("-" * 110)

        if complete:
            print("All 11 call and 11 put contracts have fresh ticks.")
        else:
            print(
                f"WARNING: Only {len(fresh)} of "
                f"{expected_count} contracts are fresh."
            )

        if missing:
            print("Missing contracts:")
            for symbol in missing:
                print(f"  - {symbol}")

        if stale:
            print("Stale contracts:")
            for symbol, age in stale:
                print(f"  - {symbol}: {age:.1f} seconds old")

        if complete and chain_spread is not None:
            if synchronized:
                print(
                    f"Synchronization: PASS "
                    f"(spread {chain_spread:.2f}s)"
                )
            else:
                print(
                    f"Synchronization: FAIL "
                    f"(spread {chain_spread:.2f}s; "
                    f"maximum {MAX_CHAIN_SPREAD_SECONDS:.2f}s)"
                )

        if not all_oi_available:
            print("Some contracts have no OI value.")

        print(
            "OI change baseline: first observation captured "
            "by this collector today; not official exchange daily change."
        )

        print(
            "Volume change baseline: first observation captured "
            "by this collector today."
        )

        print(
            "Spread %: calculated from the top bid and ask "
            "in the captured market depth."
        )

        print(
            "IV is not supplied by Kite ticks; it is not estimated here."
        )

        print("Read-only analytics. No trading signals or orders generated.")
        print("=" * 110)

    finally:
        conn.close()


if __name__ == "__main__":
    main()
