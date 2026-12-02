"""Run a bounded, read-only Kite collector smoke with temporary databases.

This uses the project's existing credentials only after explicit operator
invocation. It does not place or modify orders. All collector SQLite files are
created under a TemporaryDirectory and removed after the run.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading


PROJECT_ROOT = Path(__file__).resolve().parent.parent
COLLECTOR = PROJECT_ROOT / "scripts" / "market_data_collector.py"


def _count_rows(path: Path, table: str) -> int:
    if not path.is_file():
        return 0
    with sqlite3.connect(path) as conn:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=int, default=90,
                        help="maximum collector runtime in seconds (30–300; default: 90)")
    args = parser.parse_args(argv)
    if not 30 <= args.duration <= 300:
        parser.error("--duration must be between 30 and 300 seconds")
    with tempfile.TemporaryDirectory(prefix="niftybot-stage45-kite-") as temp_dir:
        temp_root = Path(temp_dir)
        market_db = temp_root / "market.sqlite3"
        paper_db = temp_root / "paper.sqlite3"
        child_env = os.environ.copy()
        child_env["NIFTYBOT_MARKET_DB_FILE"] = str(market_db)
        child_env["NIFTYBOT_PAPER_DB_FILE"] = str(paper_db)
        child_env["NIFTYBOT_SMOKE_SECONDS"] = str(args.duration)
        child_env["PYTHONPATH"] = os.pathsep.join(filter(None, (
            str(PROJECT_ROOT), child_env.get("PYTHONPATH", ""),
        )))
        timed_out = threading.Event()
        with subprocess.Popen(
            [sys.executable, str(COLLECTOR)],
            cwd=PROJECT_ROOT,
            env=child_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        ) as process:
            def stop_if_stuck():
                timed_out.set()
                process.kill()

            watchdog = threading.Timer(args.duration + 180, stop_if_stuck)
            watchdog.daemon = True
            watchdog.start()
            try:
                assert process.stdout is not None
                for line in process.stdout:
                    print(line, end="", flush=True)
                return_code = process.wait()
            finally:
                watchdog.cancel()
                watchdog.join(timeout=1)

        ticks = _count_rows(market_db, "market_ticks")
        connected = 0
        if market_db.is_file():
            with sqlite3.connect(market_db) as conn:
                connected = int(conn.execute(
                    "SELECT COUNT(*) FROM feed_events WHERE event_type='CONNECTED'"
                ).fetchone()[0])
        runtime_events = _count_rows(paper_db, "paper_events")
        paper_positions = _count_rows(paper_db, "paper_positions")
        paper_entries = 0
        if paper_db.is_file():
            with sqlite3.connect(paper_db) as conn:
                paper_entries = int(conn.execute(
                    "SELECT COALESCE(SUM(entries), 0) FROM paper_daily_stats"
                ).fetchone()[0])
        print(f"Collector process exit code: {return_code}")
        print(f"Read-only market ticks recorded: {ticks}")
        print(f"Successful WebSocket subscription events: {connected}")
        print(f"Paper runtime audit events: {runtime_events}")
        print(f"Simulated paper entries: {paper_entries}; positions recorded: {paper_positions}")
        print("Temporary market and paper databases will be removed.")
        if timed_out.is_set():
            print("Collector exceeded startup/runtime watchdog and was stopped.")
        if return_code != 0:
            print("Collector exited with an error; inspect the sanitized startup logs above.")
        if timed_out.is_set() or return_code != 0 or ticks == 0 or connected == 0 or runtime_events == 0:
            print("SMOKE INCOMPLETE: expected feed ticks, a connection event, and runtime activity.")
            return 1
        print("SMOKE COMPLETE: read-only feed and paper runtime activity were observed.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
