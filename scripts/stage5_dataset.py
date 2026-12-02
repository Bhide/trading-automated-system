"""Merge stopped Stage 5 JSONL runs into a new validated dataset."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from niftybot_stage5.dataset import merge_snapshot_files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path,
                        help="new output JSONL path; existing files are never overwritten")
    parser.add_argument("inputs", nargs="+", type=Path,
                        help="stopped source JSONL files in chronological order")
    args = parser.parse_args(argv)
    try:
        report = merge_snapshot_files(args.inputs, args.output)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Dataset merge failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
