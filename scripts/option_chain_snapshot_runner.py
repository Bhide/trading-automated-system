import argparse
import subprocess
import sys
import time
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT_SCRIPT = PROJECT_ROOT / "scripts" / "option_chain_snapshot.py"


def main():
    parser = argparse.ArgumentParser(
        description="Automatically capture NIFTY option-chain snapshots."
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=10,
        help="Seconds between snapshot starts (default: 10)."
    )
    args = parser.parse_args()

    if args.interval < 3:
        parser.error("Interval must be at least 3 seconds.")

    if not SNAPSHOT_SCRIPT.exists():
        raise FileNotFoundError(
            f"Snapshot script not found: {SNAPSHOT_SCRIPT}"
        )

    print("=" * 65)
    print("NIFTY AUTOMATIC SNAPSHOT RUNNER")
    print("=" * 65)
    print(f"Snapshot script: {SNAPSHOT_SCRIPT}")
    print(f"Capture interval: {args.interval} seconds")
    print("Mode: PAPER ANALYTICS — NO LIVE ORDERS")
    print("Press Ctrl+C to stop.")
    print("=" * 65)

    run_number = 0

    try:
        while True:
            run_number += 1
            start_time = time.monotonic()

            print(f"\nStarting snapshot #{run_number}", flush=True)

            result = subprocess.run(
                [sys.executable, str(SNAPSHOT_SCRIPT)],
                cwd=PROJECT_ROOT,
                check=False
            )

            elapsed = time.monotonic() - start_time

            if result.returncode == 0:
                print(
                    f"\nSnapshot #{run_number} completed "
                    f"in {elapsed:.2f} seconds.",
                    flush=True
                )
            else:
                print(
                    f"\nSnapshot #{run_number} failed "
                    f"with exit code {result.returncode}.",
                    flush=True
                )

            wait_time = max(0, args.interval - elapsed)

            if wait_time > 0:
                print(
                    f"Next snapshot in {wait_time:.1f} seconds...",
                    flush=True
                )
                time.sleep(wait_time)
            else:
                print(
                    "Snapshot took longer than the interval. "
                    "Starting the next one now.",
                    flush=True
                )

    except KeyboardInterrupt:
        print("\nSnapshot runner stopped by user.")


if __name__ == "__main__":
    main()
