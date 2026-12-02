"""Offline merge and integrity report for Stage 5 snapshot JSONL files."""
from __future__ import annotations

from datetime import datetime
import hashlib
from itertools import chain
import os
from pathlib import Path
import time
import uuid
from typing import Iterable

from .backtest import BacktestFrame, load_jsonl, write_jsonl

STABLE_INPUT_SECONDS = 30.0


def _signature(path: Path) -> tuple[int, int, int, int]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def merge_snapshot_files(
    inputs: Iterable[str | Path],
    output: str | Path,
    *,
    now: float | None = None,
    stable_input_seconds: float = STABLE_INPUT_SECONDS,
) -> dict:
    """Validate ordered, stopped inputs and atomically create a new merged file."""
    sources = [Path(path).expanduser().resolve() for path in inputs]
    destination = Path(output).expanduser().absolute()
    if not sources:
        raise ValueError("at least one input JSONL file is required")
    if stable_input_seconds < 0:
        raise ValueError("stable_input_seconds cannot be negative")
    if len(set(sources)) != len(sources):
        raise ValueError("duplicate input paths are not allowed")
    if destination.resolve() in sources:
        raise ValueError("output path cannot also be an input")
    if destination.exists():
        raise FileExistsError(f"output already exists: {destination}")
    if not destination.parent.is_dir():
        raise FileNotFoundError(f"output directory does not exist: {destination.parent}")

    current = time.time() if now is None else now
    signatures = []
    for source in sources:
        if not source.is_file():
            raise FileNotFoundError(f"input file not found: {source}")
        signature = _signature(source)
        age = max(0.0, current - source.stat().st_mtime)
        if age < stable_input_seconds:
            raise ValueError(f"input appears active or recently changed: {source.name}")
        signatures.append(signature)

    rows = connected = disconnected = with_quotes = two_sided = 0
    quote_total = 0
    sessions = []
    first: datetime | None = None
    last: datetime | None = None
    previous: datetime | None = None
    timestamp_gap_count = 0
    max_gap = 0.0
    max_gap_start: datetime | None = None
    max_gap_end: datetime | None = None
    disconnected_start: datetime | None = None
    disconnected_intervals = 0
    max_disconnected_interval = 0.0
    total_disconnected_interval = 0.0
    connected_with_spot = connected_with_future = connected_with_indicators = 0
    connected_with_option_quotes = 0
    connected_quote_count = stale_connected_quotes = missing_connected_quote_age = 0
    for source in sources:
        for frame in load_jsonl(source):
            stamp = frame.snapshot.as_of
            if previous is not None and stamp <= previous:
                raise ValueError("input files must be supplied in strictly chronological order")
            if previous is not None:
                gap = (stamp - previous).total_seconds()
                if gap > 2.0:
                    timestamp_gap_count += 1
                if gap > max_gap:
                    max_gap = gap
                    max_gap_start, max_gap_end = previous, stamp
            previous = stamp
            first = first or stamp
            last = stamp
            if not sessions or sessions[-1] != frame.snapshot.session_date:
                sessions.append(frame.snapshot.session_date)
            rows += 1
            connected += int(frame.feed_connected)
            disconnected += int(not frame.feed_connected)
            if frame.feed_connected:
                if disconnected_start is not None:
                    duration = max(0.0, (stamp - disconnected_start).total_seconds())
                    disconnected_intervals += 1
                    total_disconnected_interval += duration
                    max_disconnected_interval = max(max_disconnected_interval, duration)
                    disconnected_start = None
                connected_with_spot += int(frame.snapshot.spot_price is not None)
                connected_with_future += int(frame.snapshot.future_price is not None)
                connected_with_indicators += int(all(
                    value is not None for value in (
                        frame.snapshot.ema9, frame.snapshot.ema21, frame.snapshot.rsi14,
                        frame.snapshot.atr14, frame.snapshot.opening_range_high,
                        frame.snapshot.opening_range_low,
                    )
                ))
            quotes = frame.snapshot.option_quotes
            quote_total += len(quotes)
            if frame.feed_connected:
                connected_with_option_quotes += int(bool(quotes))
                for quote in quotes:
                    connected_quote_count += 1
                    if quote.age_seconds is None:
                        missing_connected_quote_age += 1
                    elif quote.age_seconds > 10:
                        stale_connected_quotes += 1
            if quotes:
                with_quotes += 1
                two_sided += int(all(q.bid is not None and q.ask is not None for q in quotes))
            if not frame.feed_connected and disconnected_start is None:
                disconnected_start = stamp

    if disconnected_start is not None and last is not None:
        duration = max(0.0, (last - disconnected_start).total_seconds())
        disconnected_intervals += 1
        total_disconnected_interval += duration
        max_disconnected_interval = max(max_disconnected_interval, duration)

    if rows == 0:
        raise ValueError("input files contain no snapshots")
    if [_signature(source) for source in sources] != signatures:
        raise RuntimeError("an input changed during validation; retry after collection stops")

    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        write_jsonl(
            chain.from_iterable(load_jsonl(source) for source in sources),
            temporary,
        )
        if [_signature(source) for source in sources] != signatures:
            raise RuntimeError("an input changed during merge; no merged dataset was published")
        # A same-directory hard link publishes without replacing an existing file.
        os.link(temporary, destination)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass

    digest = hashlib.sha256()
    with destination.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {
        "output": destination.name,
        "bytes": destination.stat().st_size,
        "sha256": digest.hexdigest(),
        "source_files": [source.name for source in sources],
        "snapshots": rows,
        "sessions": [session.isoformat() for session in sessions],
        "first_as_of": first.isoformat() if first else None,
        "last_as_of": last.isoformat() if last else None,
        "feed_connected": connected,
        "feed_disconnected": disconnected,
        "snapshots_with_option_quotes": with_quotes,
        "snapshots_with_two_sided_quotes": two_sided,
        "option_quotes_total": quote_total,
        "quality": {
            "timestamp_gaps_over_2_seconds": timestamp_gap_count,
            "largest_timestamp_gap_seconds": round(max_gap, 3),
            "largest_gap_start": max_gap_start.isoformat() if max_gap_start else None,
            "largest_gap_end": max_gap_end.isoformat() if max_gap_end else None,
            "feed_disconnected_intervals": disconnected_intervals,
            "total_feed_disconnected_seconds": round(total_disconnected_interval, 3),
            "longest_feed_disconnected_seconds": round(max_disconnected_interval, 3),
            "connected_snapshots_with_spot": connected_with_spot,
            "connected_snapshots_with_future": connected_with_future,
            "connected_snapshots_with_full_indicators": connected_with_indicators,
            "connected_snapshots_with_option_quotes": connected_with_option_quotes,
            "connected_option_quotes": connected_quote_count,
            "connected_option_quotes_age_over_10_seconds": stale_connected_quotes,
            "connected_option_quotes_missing_age": missing_connected_quote_age,
        },
    }
