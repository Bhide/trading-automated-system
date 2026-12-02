
import os
import csv
import json
import logging
from pathlib import Path
from datetime import date
from dotenv import load_dotenv
from kiteconnect import KiteConnect, KiteTicker

# -------------------------------------------------
# CONFIGURATION
# -------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")

API_KEY = os.getenv("KITE_API_KEY")
TOKEN_FILE = BASE_DIR / ".secrets" / "access_token.json"
MASTER_FILE = BASE_DIR / "data" / "nfo_instruments.csv"

SPOT_TOKEN = 256265
STRIKE_STEP = 50
STRIKE_RANGE = 5

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

if not API_KEY:
    raise SystemExit("ERROR: KITE_API_KEY missing from .env")

if not TOKEN_FILE.exists():
    raise SystemExit("ERROR: Access token file not found")

if not MASTER_FILE.exists():
    raise SystemExit("ERROR: NFO instrument master missing")

token_data = json.loads(TOKEN_FILE.read_text())
ACCESS_TOKEN = token_data.get("access_token")

if not ACCESS_TOKEN:
    raise SystemExit("ERROR: Access token missing")


# -------------------------------------------------
# LOAD INSTRUMENT MASTER AND SELECT CONTRACTS
# -------------------------------------------------

def select_options():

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

    nearest_expiry = min(
        date.fromisoformat(x["expiry"])
        for x in options
    )

    expiry_options = [
        x for x in options
        if date.fromisoformat(x["expiry"]) == nearest_expiry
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

    return spot, atm, nearest_expiry, selected


# -------------------------------------------------
# INITIALISE WEBSOCKET
# -------------------------------------------------

spot, atm, expiry, contracts = select_options()

option_tokens = [
    int(x["instrument_token"])
    for x in contracts
]

option_names = {
    int(x["instrument_token"]): x["tradingsymbol"]
    for x in contracts
}

all_tokens = [SPOT_TOKEN] + option_tokens

print("\n======================================")
print("NIFTY WEBSOCKET MARKET DATA TEST")
print("======================================")
print("Spot:", spot)
print("ATM:", atm)
print("Expiry:", expiry)
print("Option contracts:", len(option_tokens))
print("Total subscribed instruments:", len(all_tokens))
print("Mode: PAPER / READ-ONLY")
print("======================================\n")

ticker = KiteTicker(API_KEY, ACCESS_TOKEN)

tick_count = 0


# -------------------------------------------------
# CONNECTION CALLBACK
# -------------------------------------------------

def on_connect(ws, response):

    logging.info("WebSocket connected successfully")

    # Subscribe to NIFTY spot and selected options
    ws.subscribe(all_tokens)

    # NIFTY index: quote mode
    ws.set_mode(ws.MODE_QUOTE, [SPOT_TOKEN])

    # Options: full mode, including market depth
    ws.set_mode(ws.MODE_FULL, option_tokens)

    logging.info("Subscribed to %s instruments", len(all_tokens))


# -------------------------------------------------
# TICK CALLBACK
# -------------------------------------------------

def on_ticks(ws, ticks):

    global tick_count

    for tick in ticks:

        tick_count += 1

        token = tick.get("instrument_token")

        if token == SPOT_TOKEN:
            name = "NIFTY 50"
        else:
            name = option_names.get(token, str(token))

        ltp = tick.get("last_price", 0)
        volume = tick.get("volume_traded", 0)
        oi = tick.get("oi", 0)

        depth = tick.get("depth") or {}

        bids = depth.get("buy") or []
        asks = depth.get("sell") or []

        bid = bids[0].get("price", 0) if bids else 0
        ask = asks[0].get("price", 0) if asks else 0

        exchange_time = tick.get("exchange_timestamp")

        print(
            f"{name:<22} "
            f"LTP={ltp:<10} "
            f"VOL={volume:<12} "
            f"OI={oi:<12} "
            f"BID={bid:<10} "
            f"ASK={ask:<10} "
            f"TIME={exchange_time}",
            flush=True
        )

    if tick_count % 50 == 0:
        logging.info("Total ticks received: %s", tick_count)


# -------------------------------------------------
# ERROR AND RECONNECTION CALLBACKS
# -------------------------------------------------

def on_error(ws, code, reason):
    logging.error("WebSocket error %s: %s", code, reason)


def on_close(ws, code, reason):
    logging.warning(
        "WebSocket closed. Code=%s Reason=%s",
        code,
        reason
    )


def on_reconnect(ws, attempts_count):
    logging.warning(
        "Reconnection attempt: %s",
        attempts_count
    )


def on_noreconnect(ws):
    logging.error("Maximum reconnection attempts exhausted")


# -------------------------------------------------
# REGISTER CALLBACKS
# -------------------------------------------------

ticker.on_connect = on_connect
ticker.on_ticks = on_ticks
ticker.on_error = on_error
ticker.on_close = on_close
ticker.on_reconnect = on_reconnect
ticker.on_noreconnect = on_noreconnect


# -------------------------------------------------
# START STREAMING
# -------------------------------------------------

try:

    print("Starting WebSocket connection...")
    print("Press CTRL+C to stop.\n")

    ticker.connect()

except KeyboardInterrupt:

    print("\nStopping WebSocket test...")

    ticker.close()

    print("WebSocket stopped safely.")

except Exception as e:

    logging.exception("WebSocket startup failed: %s", e)
    raise

