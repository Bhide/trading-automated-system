
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from kiteconnect import KiteConnect

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
from niftybot_stage4.candles import calculate_indicators
from niftybot_stage4.historical_data import fetch_completed_candles


BASE_DIR = Path(__file__).resolve().parent.parent
IST = timezone(timedelta(hours=5, minutes=30))
SPOT_TOKEN = 256265


def main() -> None:
    load_dotenv(BASE_DIR / ".env")

    api_key = os.getenv("KITE_API_KEY")
    token_file = BASE_DIR / ".secrets" / "access_token.json"

    if not api_key:
        raise SystemExit("KITE_API_KEY is missing from .env")

    if not token_file.exists():
        raise SystemExit("Access-token file is missing")

    token_data = json.loads(token_file.read_text())
    access_token = token_data.get("access_token")

    if not access_token:
        raise SystemExit("Access token is missing from token file")

    kite = KiteConnect(api_key=api_key)
    kite.set_access_token(access_token)

    as_of = datetime.now(IST)
    from_datetime = as_of - timedelta(days=5)

    print("Fetching NIFTY 50 historical candles...")

    candles = fetch_completed_candles(
        kite=kite,
        instrument_token=SPOT_TOKEN,
        from_datetime=from_datetime,
        to_datetime=as_of,
        as_of=as_of,
    )

    if not candles:
        raise SystemExit("No completed candles returned")

    indicators = calculate_indicators(candles, as_of.date())

    print("\nHistorical warm-up results")
    print("--------------------------")
    print(f"Completed candles: {len(candles)}")
    print(f"First candle:     {candles[0].timestamp}")
    print(f"Last candle:      {candles[-1].timestamp}")
    print(f"Warm-up time:     {as_of}")

    print("\nIndicators")
    print("----------")
    print(f"EMA 9:  {indicators.ema9}")
    print(f"EMA 21: {indicators.ema21}")
    print(f"RSI 14: {indicators.rsi14}")
    print(f"ATR 14: {indicators.atr14}")

    print("\nToday's opening range")
    print("---------------------")
    print(f"High: {indicators.opening_range_high}")
    print(f"Low:  {indicators.opening_range_low}")

    print("\nHistorical warm-up completed successfully.")


if __name__ == "__main__":
    main()
