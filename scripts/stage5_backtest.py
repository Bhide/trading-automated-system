"""Run an offline chronological Stage 5 train/test split from snapshot JSONL."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from niftybot_stage5.backtest import load_jsonl, run_out_of_sample


def _date(value: str):
    from datetime import date
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("split date must use YYYY-MM-DD") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path, help="version-1 historical snapshot JSONL")
    parser.add_argument("--split-date", required=True, type=_date,
                        help="first out-of-sample session date (YYYY-MM-DD)")
    args = parser.parse_args(argv)
    try:
        with args.dataset.open("rb") as source:
            dataset_sha256 = hashlib.file_digest(source, "sha256").hexdigest()
        dataset_bytes = args.dataset.stat().st_size
        report = run_out_of_sample(load_jsonl(args.dataset), args.split_date)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Backtest could not run: {exc}", file=sys.stderr)
        return 2
    output = {
        "dataset": {
            "name": args.dataset.name,
            "bytes": dataset_bytes,
            "sha256": dataset_sha256,
        },
        "evaluation": report.to_dict(),
    }
    print(json.dumps(output, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
