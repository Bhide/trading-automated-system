import sqlite3
from pathlib import Path

DB_FILE = Path(__file__).resolve().parents[1] / "data" / "nifty_bot.sqlite3"

def main():
    conn = sqlite3.connect(DB_FILE, timeout=30)

    try:
        columns = {
            row[1]
            for row in conn.execute(
                "PRAGMA table_info(option_chain_snapshot_details)"
            )
        }

        if not columns:
            raise RuntimeError(
                "option_chain_snapshot_details table was not found"
            )

        additions = {
            "market_tick_id": "INTEGER",
            "tick_received_at": "TEXT",
        }

        with conn:
            for name, data_type in additions.items():
                if name not in columns:
                    conn.execute(
                        f"ALTER TABLE option_chain_snapshot_details "
                        f"ADD COLUMN {name} {data_type}"
                    )
                    print(f"ADDED: {name}")
                else:
                    print(f"EXISTS: {name}")

        print("MIGRATION SUCCESS")

    finally:
        conn.close()

if __name__ == "__main__":
    main()
