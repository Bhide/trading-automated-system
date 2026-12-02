from __future__ import annotations

import logging
import os

from niftybot.config import BotConfig
from niftybot.db import Database


def main() -> int:
    config = BotConfig.from_env()
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, level_name, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    db = Database(config.database_path)
    db.log_event(
        "BOOT", "Stage 1 foundation started; paper-only mode",
        payload={"mode": config.trading_mode, "capital": str(config.paper_capital),
                 "max_risk_per_trade": str(config.max_risk_per_trade),
                 "max_daily_loss": str(config.max_daily_loss)},
    )
    print("NIFTY bot Stage 1 initialised.")
    print("Mode: PAPER ONLY — no Kite quote request and no order placement.")
    print(f"SQLite database: {config.database_path}")
    print(f"Risk limits: capital ₹{config.paper_capital}, risk/trade ₹{config.max_risk_per_trade}, daily loss ₹{config.max_daily_loss}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
