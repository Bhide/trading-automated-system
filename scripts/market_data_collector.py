
import os
import csv
import json
import time
import queue
import sqlite3
import logging
import threading

from pathlib import Path
from datetime import date, datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from niftybot_stage4.market_state import MarketState
from niftybot_stage4.database import PaperDatabase
from niftybot_stage4.subscriptions import retain_held_option
from niftybot_stage4.live_candles import LiveCandleBuilder
from niftybot_stage4.historical_data import fetch_completed_candles
from niftybot_stage4.collector_adapter import build_market_snapshot
from niftybot_stage4.paper_engine import PaperEngine, PaperConfig
from niftybot_stage4.paper_runtime import PaperRuntime
from niftybot_stage4.runtime_worker import FeedHealth, PaperRuntimeWorker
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
PAPER_DB_FILE = BASE_DIR / "data" / "paper_trading.sqlite3"
PAPER_INITIAL_CAPITAL = 10_000.0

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

    # Select nearest unexpired NIFTY futures contract.
    futures = [
        x for x in instruments
        if x.get("name") == "NIFTY"
        and x.get("segment") == "NFO-FUT"
        and x.get("instrument_type") == "FUT"
        and x.get("expiry")
        and date.fromisoformat(x["expiry"]) >= today
    ]

    if not futures:
        raise RuntimeError("No upcoming NIFTY futures found")

    future = min(
        futures,
        key=lambda x: date.fromisoformat(x["expiry"])
    )

    # Select nearest unexpired NIFTY options expiry.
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

    spot = kite.ltp(
        ["NSE:NIFTY 50"]
    )["NSE:NIFTY 50"]["last_price"]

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

    return spot, future, atm, expiry, selected, expiry_options, kite


def contracts_for_atm(expiry_options, atm):
    """Select CE and PE contracts within the configured ATM range."""
    strikes = {
        atm + i * STRIKE_STEP
        for i in range(-STRIKE_RANGE, STRIKE_RANGE + 1)
    }

    selected = [
        x for x in expiry_options
        if float(x["strike"]) in strikes
    ]

    if not selected:
        raise RuntimeError(
            f"No option contracts found around ATM {atm}"
        )

    selected.sort(
        key=lambda x: (
            float(x["strike"]),
            x["instrument_type"]
        )
    )

    return selected

def instrument_details(instrument):
    return {
        "exchange": instrument["exchange"],
        "tradingsymbol": instrument["tradingsymbol"],
        "name": instrument.get("name"),
        "segment": instrument.get("segment"),
        "instrument_type": instrument["instrument_type"],
        "expiry": (
            date.fromisoformat(instrument["expiry"])
            if instrument.get("expiry")
            else None
        ),
        "strike": (
            float(instrument["strike"])
            if instrument.get("strike")
            else None
        ),
        "lot_size": int(instrument["lot_size"]),
        "tick_size": float(instrument["tick_size"])
    }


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

    paper_db = PaperDatabase(
        PAPER_DB_FILE,
        initial_capital=PAPER_INITIAL_CAPITAL
    )

    paper_account = paper_db.get_account()

    logger.info(
        "Paper account ready | Initial capital: ₹%.2f | "
        "Available cash: ₹%.2f | Realised P&L: ₹%.2f",
        paper_account["initial_capital"],
        paper_account["cash_balance"],
        paper_account["realised_pnl"]
    )

    spot, future, atm, expiry, contracts, expiry_options, kite = select_instruments()

    token_map = {
        int(x["instrument_token"]): instrument_details(x)
        for x in contracts
    }       

    future_token = int(future["instrument_token"])

    token_map[future_token] = instrument_details(future)

    token_map[SPOT_TOKEN] = {
        "exchange": "NSE",
        "tradingsymbol": "NIFTY 50"
    }

    option_tokens = {
        int(x["instrument_token"]) for x in contracts
    }
    FUTURE_TOKEN = future_token

    all_tokens = [
        SPOT_TOKEN,
        FUTURE_TOKEN
    ] + sorted(option_tokens)

    subscription_state = {
        "atm": atm,
        "option_tokens": set(option_tokens),
        "last_refresh": 0.0
    }

    token_map_lock = threading.RLock()
    market_state = MarketState()

        # -----------------------------------------------------
    # HISTORICAL CANDLE WARM-UP
    # -----------------------------------------------------

    candle_builder = LiveCandleBuilder()
    candle_history_lock = threading.RLock()

    warmup_as_of = datetime.now(ZoneInfo("Asia/Kolkata"))

    warmup_from = (
        warmup_as_of - timedelta(days=10)
    ).replace(
        hour=9,
        minute=15,
        second=0,
        microsecond=0
    )

    candle_history = fetch_completed_candles(
        kite=kite,
        instrument_token=SPOT_TOKEN,
        from_datetime=warmup_from,
        to_datetime=warmup_as_of,
        as_of=warmup_as_of
    )

    logger.info(
        "Historical candle warm-up completed: %s candles",
        len(candle_history)
    )

    if not candle_history:
        raise RuntimeError(
            "Historical candle warm-up returned no completed candles"
        )

    logger.info(
        "Historical candle range: %s to %s",
        candle_history[0].timestamp,
        candle_history[-1].timestamp
    )

    logger.info("NIFTY spot: %s", spot)
    logger.info(
    "NIFTY future: %s | Expiry: %s | Token: %s",
    future["tradingsymbol"],
    future["expiry"],
    FUTURE_TOKEN
)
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

    subscription_health = {
        "healthy": True,
        "reason": None
    }

    subscription_health_lock = threading.RLock()
    feed_health = FeedHealth()

    def mark_subscription_unhealthy(reason):
        with subscription_health_lock:
            subscription_health["healthy"] = False
            subscription_health["reason"] = str(reason)

        logger.critical(
            "SUBSCRIPTION HEALTH FAILURE: %s",
            reason
        )
        feed_health.set_subscription_health(False, str(reason))

        log_event(
            "SUBSCRIPTION_UNHEALTHY",
            str(reason)
        )

    def refresh_option_subscriptions(ws, spot_price):
        try:
            spot_price = float(spot_price)
            if spot_price <= 0:
                return

            new_atm = int(
                (spot_price / STRIKE_STEP) + 0.5
            ) * STRIKE_STEP

            old_atm = subscription_state["atm"]

            # Wait for a movement of at least two strikes.
            if abs(new_atm - old_atm) < (2 * STRIKE_STEP):
                return

            now_mono = time.monotonic()

            if now_mono - subscription_state["last_refresh"] < 3:
                return

            new_contracts = contracts_for_atm(
                expiry_options,
                new_atm
            )

            new_map = {
                int(x["instrument_token"]): instrument_details(x)
                for x in new_contracts
            }

            held_position = paper_db.get_open_position()
            held_metadata = None

            if held_position is not None:
                try:
                    held_token = int(
                        held_position["instrument_token"]
                    )

                    held_metadata = new_map.get(held_token)

                    if held_metadata is None:
                        with token_map_lock:
                            held_metadata = token_map.get(held_token)

                    if held_metadata is None:
                        held_contract = next(
                            (
                                x for x in expiry_options
                                if int(x["instrument_token"]) == held_token
                            ),
                            None
                        )

                        if held_contract is not None:
                            held_metadata = instrument_details(
                                held_contract
                            )

                    new_map = retain_held_option(
                        new_map,
                        held_position,
                        held_metadata
                    )

                except (ValueError, KeyError, TypeError):
                    logger.exception(
                        "Cannot safely retain held option. "
                        "Aborting ATM refresh."
                    )
                    log_event(
                        "HELD_OPTION_RETENTION_ERROR",
                        "ATM refresh aborted"
                    )
                    return

            old_tokens = set(subscription_state["option_tokens"])
            new_tokens = set(new_map)

            additions = new_tokens - old_tokens
            removals = old_tokens - new_tokens

            # Register additions before subscribing, so incoming
            # ticks can be recognized by the tick callback.
            with token_map_lock:
                token_map.update(new_map)

            try:
                if additions:
                    ws.subscribe(sorted(additions))
                    ws.set_mode(ws.MODE_FULL, sorted(additions))

                if removals:
                    ws.unsubscribe(sorted(removals))

            except Exception:
                # Try to undo any additions made before the failure.
                rollback_ok = True

                if additions:
                    try:
                        ws.unsubscribe(sorted(additions))
                    except Exception:
                        rollback_ok = False
                        logger.exception(
                            "Could not roll back added subscriptions"
                        )

                if rollback_ok:
                    with token_map_lock:
                        for token in additions:
                            token_map.pop(token, None)
                else:
                    logger.error(
                        "Keeping added tokens in token_map because "
                        "subscription rollback failed"
                    )
                    log_event(
                        "RESUBSCRIBE_ROLLBACK_ERROR",
                        f"ATM {old_atm} -> {new_atm}"
                    )

                logger.exception("Dynamic subscription refresh failed")
                mark_subscription_unhealthy("dynamic option subscription refresh failed")
                log_event(
                    "RESUBSCRIBE_ERROR",
                    f"ATM {old_atm} -> {new_atm}"
                )
                return

            with token_map_lock:
                for token in removals:
                    token_map.pop(token, None)

            with token_map_lock:
                subscription_state["option_tokens"] = new_tokens
                subscription_state["atm"] = new_atm
                subscription_state["last_refresh"] = now_mono
                subscription_health["healthy"] = True
                subscription_health["reason"] = None
            feed_health.set_subscription_health(True)

            logger.info(
                "Dynamic ATM refresh: %s -> %s | Added: %s | "
                "Removed: %s | Active options: %s",
                old_atm,
                new_atm,
                len(additions),
                len(removals),
                len(new_tokens)
            )

            log_event(
                "RESUBSCRIBED",
                f"ATM {old_atm} -> {new_atm}; "
                f"added={len(additions)}; "
                f"removed={len(removals)}; "
                f"active_options={len(new_tokens)}"
            )

        except Exception:
            logger.exception("ATM tracking error")
            mark_subscription_unhealthy("ATM subscription tracking failed")
            log_event("ATM_TRACKING_ERROR", "See collector log")

    # -----------------------------------------------------
    # WEBSOCKET CALLBACKS
    # -----------------------------------------------------

    def on_connect(ws, response):
        logger.info("WebSocket connected")
        feed_health.disconnected("subscription setup in progress")
        try:
            with token_map_lock:
                active_option_tokens = sorted(subscription_state["option_tokens"])
            ws.subscribe([SPOT_TOKEN, FUTURE_TOKEN] + active_option_tokens)
            ws.set_mode(ws.MODE_QUOTE, [SPOT_TOKEN, FUTURE_TOKEN])
            ws.set_mode(ws.MODE_FULL, active_option_tokens)
        except Exception as exc:
            mark_subscription_unhealthy(f"initial subscription/mode setup failed: {exc}")
            logger.exception("Initial websocket subscription setup failed")
            return

        with subscription_health_lock:
            subscription_health["healthy"] = True
            subscription_health["reason"] = None
        feed_health.set_subscription_health(True)
        feed_health.connected(True)

        log_event(
            "CONNECTED",
            f"Subscribed to {2 + len(active_option_tokens)} instruments"
        )

    def on_ticks(ws, ticks):

        now = datetime.now(timezone.utc).isoformat()

        last_tick_received["time"] = time.monotonic()
        feed_health.tick(last_tick_received["time"])

        for tick in ticks:

            token = tick.get("instrument_token")

            if token == SPOT_TOKEN:
                refresh_option_subscriptions(
                    ws,
                    tick.get("last_price")
                )

            with token_map_lock:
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
            market_state.update(token, item)

            # Build completed one-minute candles from NIFTY spot ticks.
            if token == SPOT_TOKEN:
                spot_price = tick.get("last_price")

                if spot_price is not None:
                    try:
                        received_at_ist = datetime.now(
                            ZoneInfo("Asia/Kolkata")
                        )

                        completed_candle = candle_builder.update(
                            float(spot_price),
                            received_at_ist
                        )

                        if completed_candle is not None:
                            with candle_history_lock:
                                if (
                                    not candle_history
                                    or completed_candle.timestamp
                                    > candle_history[-1].timestamp
                                ):
                                    candle_history.append(
                                        completed_candle
                                    )

                                    logger.debug(
                                        "Completed NIFTY candle: %s",
                                        completed_candle.timestamp
                                    )

                    except Exception:
                        logger.exception(
                            "Failed to build live NIFTY candle"
                        )

            enqueue(item)

    def on_error(ws, code, reason):

        logger.error("WebSocket error %s: %s", code, reason)
        feed_health.disconnected(f"websocket error {code}: {reason}")
        log_event("ERROR", f"{code}: {reason}")

    def on_close(ws, code, reason):

        logger.warning(
            "WebSocket closed: %s %s",
            code,
            reason
        )
        feed_health.disconnected(f"websocket closed {code}: {reason}")

        log_event("CLOSED", f"{code}: {reason}")

    def on_reconnect(ws, attempts):

        logger.warning("Reconnect attempt: %s", attempts)
        feed_health.disconnected(f"reconnect attempt {attempts}")

        log_event("RECONNECT", attempts)

    def on_noreconnect(ws):

        logger.error("Maximum reconnect attempts exhausted")
        feed_health.disconnected("maximum reconnect attempts exhausted")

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

    # The worker copies all collector-owned state before building a snapshot,
    # then releases those locks before entering PaperRuntime/database code.
    runtime = PaperRuntime(paper_db, PaperEngine(paper_db, PaperConfig(
        initial_capital=PAPER_INITIAL_CAPITAL
    )))

    def make_runtime_snapshot():
        with token_map_lock:
            metadata_copy = {int(k): dict(v) for k, v in token_map.items()}
            active_copy = set(subscription_state["option_tokens"])
        with candle_history_lock:
            candles_copy = list(candle_history)
        ticks_copy = market_state.snapshot()
        return build_market_snapshot(
            market_ticks=ticks_copy,
            token_map=metadata_copy,
            active_option_tokens=active_copy,
            candles=candles_copy,
            spot_token=SPOT_TOKEN,
            future_token=FUTURE_TOKEN,
            now=datetime.now(ZoneInfo("Asia/Kolkata")),
        )

    def report_runtime_result(result):
        logger.info("Paper runtime cycle: %s | %s", result.status, result.message)

    runtime_worker = PaperRuntimeWorker(
        runtime, make_runtime_snapshot, feed_health,
        poll_interval=1.0,
        on_result=report_runtime_result,
        logger=logger,
    )

    # -----------------------------------------------------
    # START STREAMING
    # -----------------------------------------------------

    logger.info("Starting NIFTY market-data collector")
    logger.info("Database: %s", DB_FILE)
    logger.info("Press CTRL+C to stop")

    try:
        runtime_worker.start()
        ticker.connect()

    except KeyboardInterrupt:

        logger.info("Shutdown requested")

    finally:

        feed_health.disconnected("collector shutdown")
        if not runtime_worker.stop(timeout=10):
            logger.error("Paper runtime worker did not stop within 10 seconds")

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

