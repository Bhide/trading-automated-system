
import os
import csv
import json
import time
import queue
import sqlite3
import logging
import threading

from pathlib import Path
from datetime import date, datetime, timezone
from dotenv import load_dotenv
from kiteconnect import KiteConnect, KiteTicker

# =========================================================
# CONFIGURATION
# =========================================================

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")

API_KEY = os.getenv("KITE_API_KEY")
TOKEN_FILE = BASE_DIR / ".secrets" / "access_token.json"
MASTER_FILE = BASE_DIR / "data" / "nfo_instruments.csv"
DB_FILE = BASE_DIR / "data" / "nifty_bot.sqlite3"

SPOT_TOKEN = 256265
STRIKE_STEP = 50
STRIKE_RANGE = 7

QUEUE_SIZE = 20000
BATCH_SIZE = 100
FLUSH_INTERVAL = 1.0

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("market_collector")

# =========================================================
# VALIDATE CONFIGURATION
# =========================================================

if not API_KEY:
    raise SystemExit("ERROR: KITE_API_KEY missing from .env")

if not TOKEN_FILE.exists():
    raise SystemExit("ERROR: Access token file missing")

if not MASTER_FILE.exists():
    raise SystemExit("ERROR: NFO instrument master missing")

token_data = json.loads(TOKEN_FILE.read_text())
ACCESS_TOKEN = token_data.get("access_token")

if not ACCESS_TOKEN:
    raise SystemExit("ERROR: Access token missing")

DB_FILE.parent.mkdir(parents=True, exist_ok=True)

# =========================================================
# SQLITE DATABASE INITIALISATION
# =========================================================

def initialise_database():

    conn = sqlite3.connect(DB_FILE, timeout=30)

    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")

    conn.executescript("""
        CREATE TABLE IF NOT EXISTS market_ticks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            received_at TEXT NOT NULL,
            exchange_timestamp TEXT,
            last_trade_time TEXT,

            instrument_token INTEGER NOT NULL,
            exchange TEXT NOT NULL,
            tradingsymbol TEXT NOT NULL,

            mode TEXT,
            last_price REAL,
            last_traded_quantity INTEGER,
            average_traded_price REAL,
            volume_traded INTEGER,

            total_buy_quantity INTEGER,
            total_sell_quantity INTEGER,

            open_interest INTEGER,
            oi_day_high INTEGER,
            oi_day_low INTEGER,

            ohlc_json TEXT,
            depth_json TEXT,
            raw_json TEXT
        );

        CREATE INDEX IF NOT EXISTS
            idx_market_ticks_token_time
        ON market_ticks(instrument_token, received_at);

        CREATE INDEX IF NOT EXISTS
            idx_market_ticks_symbol_time
        ON market_ticks(tradingsymbol, received_at);

        CREATE TABLE IF NOT EXISTS feed_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_time TEXT NOT NULL,
            event_type TEXT NOT NULL,
            details TEXT
        );
    """)

    conn.commit()
    conn.close()

    logger.info("SQLite database initialised: %s", DB_FILE)


# =========================================================
# INSTRUMENT SELECTION
# =========================================================

def select_instruments():

    with MASTER_FILE.open("r", newline="") as f:
        instruments = list(csv.DictReader(f))

    today = date.today()

    options = [
        x for x in instruments
        if x.get("name") == "NIFTY"
        and x.get("segment") == "NFO-OPT"
        and x.get("instrument_type") in ("CE", "PE")
        and x.get("expiry")
        and date.fromisoformat(x["expiry"]) >= today
    ]

    if not options:
        raise RuntimeError("No upcoming NIFTY options found")

    expiry = min(
        date.fromisoformat(x["expiry"])
        for x in options
    )

    expiry_options = [
        x for x in options
        if date.fromisoformat(x["expiry"]) == expiry
    ]

    kite = KiteConnect(api_key=API_KEY)
    kite.set_access_token(ACCESS_TOKEN)

    spot = kite.ltp(["NSE:NIFTY 50"])["NSE:NIFTY 50"]["last_price"]

    atm = int((spot / STRIKE_STEP) + 0.5) * STRIKE_STEP

    strikes = {
        atm + i * STRIKE_STEP
        for i in range(-STRIKE_RANGE, STRIKE_RANGE + 1)
    }

    selected = [
        x for x in expiry_options
        if float(x["strike"]) in strikes
    ]

    if not selected:
        raise RuntimeError("No matching option contracts found")

    selected.sort(
        key=lambda x: (
            float(x["strike"]),
            x["instrument_type"]
        )
    )

    return spot, atm, expiry, selected


# =========================================================
# TICK QUEUE
# =========================================================

tick_queue = queue.Queue(maxsize=QUEUE_SIZE)

stop_writer = threading.Event()
writer_stats = {
    "saved": 0,
    "dropped": 0,
    "failed": 0
}

def enqueue(item):

    try:
        tick_queue.put_nowait(item)
    except queue.Full:
        writer_stats["dropped"] += 1


# =========================================================
# SERIALISATION
# =========================================================

def json_default(value):

    if isinstance(value, datetime):
        return value.isoformat()

    return str(value)


def timestamp_value(value):

    if isinstance(value, datetime):
        return value.isoformat()

    if value is None:
        return None

    return str(value)


# =========================================================
# DATABASE WRITER THREAD
# =========================================================

def database_writer():

    conn = sqlite3.connect(DB_FILE, timeout=30)

    conn.execute("PRAGMA busy_timeout=30000")

    pending = []
    last_flush = time.monotonic()

    def flush():

        nonlocal pending, last_flush

        if not pending:
            return

        try:

            with conn:

                for item in pending:

                    if item["kind"] == "event":

                        conn.execute("""
                            INSERT INTO feed_events
                            (event_time, event_type, details)
                            VALUES (?, ?, ?)
                        """, (
                            item["event_time"],
                            item["event_type"],
                            item["details"]
                        ))

                    else:

                        conn.execute("""
                            INSERT INTO market_ticks (
                                received_at,
                                exchange_timestamp,
                                last_trade_time,
                                instrument_token,
                                exchange,
                                tradingsymbol,
                                mode,
                                last_price,
                                last_traded_quantity,
                                average_traded_price,
                                volume_traded,
                                total_buy_quantity,
                                total_sell_quantity,
                                open_interest,
                                oi_day_high,
                                oi_day_low,
                                ohlc_json,
                                depth_json,
                                raw_json
                            )
                            VALUES (
                                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                                ?, ?, ?, ?, ?, ?, ?, ?, ?
                            )
                        """, (
                            item["received_at"],
                            item["exchange_timestamp"],
                            item["last_trade_time"],
                            item["instrument_token"],
                            item["exchange"],
                            item["tradingsymbol"],
                            item["mode"],
                            item["last_price"],
                            item["last_traded_quantity"],
                            item["average_traded_price"],
                            item["volume_traded"],
                            item["total_buy_quantity"],
                            item["total_sell_quantity"],
                            item["open_interest"],
                            item["oi_day_high"],
                            item["oi_day_low"],
                            item["ohlc_json"],
                            item["depth_json"],
                            item["raw_json"]
                        ))

            writer_stats["saved"] += sum(
                1 for x in pending if x["kind"] == "tick"
            )

            for _ in pending:
                tick_queue.task_done()

            pending = []
            last_flush = time.monotonic()

        except Exception:

            writer_stats["failed"] += len(pending)
            logger.exception("SQLite batch write failed")

            # Do not silently retry an indefinitely failing batch.
            for _ in pending:
                tick_queue.task_done()

            pending = []
            last_flush = time.monotonic()

    try:

        while not stop_writer.is_set() or not tick_queue.empty():

            try:
                item = tick_queue.get(timeout=0.2)
                pending.append(item)

            except queue.Empty:
                pass

            if (
                len(pending) >= BATCH_SIZE
                or (
                    pending
                    and time.monotonic() - last_flush >= FLUSH_INTERVAL
                )
            ):
                flush()

        flush()

    finally:
        conn.close()
        logger.info("SQLite writer stopped")


# =========================================================
# FEED EVENT LOGGING
# =========================================================

def log_event(event_type, details=""):

    enqueue({
        "kind": "event",
        "event_time": datetime.now(timezone.utc).isoformat(),
        "event_type": event_type,
        "details": str(details)
    })


# =========================================================
# MAIN PROGRAM
# =========================================================

def main():

    initialise_database()

    spot, atm, expiry, contracts = select_instruments()

    token_map = {
        int(x["instrument_token"]): {
            "exchange": x["exchange"],
            "tradingsymbol": x["tradingsymbol"]
        }
        for x in contracts
    }

    token_map[SPOT_TOKEN] = {
        "exchange": "NSE",
        "tradingsymbol": "NIFTY 50"
    }

    option_tokens = list(token_map.keys())
    all_tokens = option_tokens

    logger.info("NIFTY spot: %s", spot)
    logger.info("ATM strike: %s", atm)
    logger.info("Expiry: %s", expiry)
    logger.info("Option contracts: %s", len(contracts))
    logger.info("Total subscriptions: %s", len(all_tokens))

    # Start independent database writer
    writer_thread = threading.Thread(
        target=database_writer,
        name="sqlite-writer",
        daemon=False
    )

    writer_thread.start()

    ticker = KiteTicker(API_KEY, ACCESS_TOKEN)

    last_tick_received = {
        "time": None
    }

    # -----------------------------------------------------
    # WEBSOCKET CALLBACKS
    # -----------------------------------------------------

    def on_connect(ws, response):

        logger.info("WebSocket connected")

        ws.subscribe(all_tokens)

        ws.set_mode(
            ws.MODE_QUOTE,
            [SPOT_TOKEN]
        )

        ws.set_mode(
            ws.MODE_FULL,
            [int(x["instrument_token"]) for x in contracts]
        )

        log_event(
            "CONNECTED",
            f"Subscribed to {len(all_tokens)} instruments"
        )

    def on_ticks(ws, ticks):

        now = datetime.now(timezone.utc).isoformat()

        last_tick_received["time"] = time.monotonic()

        for tick in ticks:

            token = tick.get("instrument_token")
            instrument = token_map.get(token)

            if not instrument:
                continue

            item = {
                "kind": "tick",

                "received_at": now,

                "exchange_timestamp": timestamp_value(
                    tick.get("exchange_timestamp")
                ),

                "last_trade_time": timestamp_value(
                    tick.get("last_trade_time")
                ),

                "instrument_token": token,

                "exchange": instrument["exchange"],

                "tradingsymbol": instrument["tradingsymbol"],

                "mode": tick.get("mode"),

                "last_price": tick.get("last_price"),

                "last_traded_quantity": tick.get(
                    "last_traded_quantity"
                ),

                "average_traded_price": tick.get(
                    "average_traded_price"
                ),

                "volume_traded": tick.get("volume_traded"),

                "total_buy_quantity": tick.get(
                    "total_buy_quantity"
                ),

                "total_sell_quantity": tick.get(
                    "total_sell_quantity"
                ),

                "open_interest": tick.get("oi"),

                "oi_day_high": tick.get("oi_day_high"),

                "oi_day_low": tick.get("oi_day_low"),

                "ohlc_json": json.dumps(
                    tick.get("ohlc"),
                    default=json_default
                ),

                "depth_json": json.dumps(
                    tick.get("depth"),
                    default=json_default
                ),

                "raw_json": json.dumps(
                    tick,
                    default=json_default
                )
            }

            enqueue(item)

    def on_error(ws, code, reason):

        logger.error("WebSocket error %s: %s", code, reason)
        log_event("ERROR", f"{code}: {reason}")

    def on_close(ws, code, reason):

        logger.warning(
            "WebSocket closed: %s %s",
            code,
            reason
        )

        log_event("CLOSED", f"{code}: {reason}")

    def on_reconnect(ws, attempts):

        logger.warning("Reconnect attempt: %s", attempts)

        log_event("RECONNECT", attempts)

    def on_noreconnect(ws):

        logger.error("Maximum reconnect attempts exhausted")

        log_event("NO_RECONNECT", "Maximum retries exhausted")

    # -----------------------------------------------------
    # REGISTER CALLBACKS
    # -----------------------------------------------------

    ticker.on_connect = on_connect
    ticker.on_ticks = on_ticks
    ticker.on_error = on_error
    ticker.on_close = on_close
    ticker.on_reconnect = on_reconnect
    ticker.on_noreconnect = on_noreconnect

    # -----------------------------------------------------
    # START STREAMING
    # -----------------------------------------------------

    logger.info("Starting NIFTY market-data collector")
    logger.info("Database: %s", DB_FILE)
    logger.info("Press CTRL+C to stop")

    try:

        ticker.connect()

    except KeyboardInterrupt:

        logger.info("Shutdown requested")

    finally:

        try:
            ticker.close()
        except Exception:
            logger.exception("Error closing WebSocket")

        log_event(
            "STOPPED",
            "Collector stopped by user"
        )

        stop_writer.set()

        writer_thread.join(timeout=60)

        if writer_thread.is_alive():
            logger.error("Database writer did not stop within 60 seconds")
        else:
            logger.info("Database writer shutdown complete")

        logger.info("Ticks saved: %s", writer_stats["saved"])
        logger.info("Ticks dropped: %s", writer_stats["dropped"])
        logger.info("Ticks failed: %s", writer_stats["failed"])


if __name__ == "__main__":
    main()

