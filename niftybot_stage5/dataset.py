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
    for source in sources:
        for frame in load_jsonl(source):
            stamp = frame.snapshot.as_of
            if previous is not None and stamp <= previous:
                raise ValueError("input files must be supplied in strictly chronological order")
            previous = stamp
            first = first or stamp
            last = stamp
            if not sessions or sessions[-1] != frame.snapshot.session_date:
                sessions.append(frame.snapshot.session_date)
            rows += 1
            connected += int(frame.feed_connected)
            disconnected += int(not frame.feed_connected)
            quotes = frame.snapshot.option_quotes
            quote_total += len(quotes)
            if quotes:
                with_quotes += 1
                two_sided += int(all(q.bid is not None and q.ask is not None for q in quotes))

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
    }
