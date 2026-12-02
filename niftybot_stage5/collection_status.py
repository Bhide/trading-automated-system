"""Small, read-only dashboard view of the Stage 5 JSONL snapshot recorder."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
_MAX_TAIL_BYTES = 1024 * 1024


def _latest_complete_record(path: Path) -> dict | None:
    try:
        size = path.stat().st_size
        if size == 0:
            return None
        with path.open("rb") as handle:
            handle.seek(max(0, size - _MAX_TAIL_BYTES))
            tail = handle.read()
        # The recorder flushes complete rows, but ignore any partial last row
        # if the dashboard reads at exactly the same instant as a write.
        if not tail.endswith(b"\n"):
            if b"\n" not in tail:
                return None
            tail = tail[:tail.rfind(b"\n") + 1]
        for line in reversed(tail.splitlines()):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if (isinstance(value, dict)
                    and value.get("schema_version") == 1
                    and type(value.get("feed_connected")) is bool
                    and isinstance(value.get("snapshot"), dict)):
                return value
    except OSError:
        return None
    return None


def stage5_collection_status(
    data_dir: str | Path,
    configured_path: str | Path | None = None,
    *,
    now: float | None = None,
    stale_after_seconds: float = 15.0,
) -> dict:
    """Report the newest JSONL file without opening or changing any database."""
    if stale_after_seconds <= 0:
        raise ValueError("stale_after_seconds must be positive")
    root = Path(data_dir).expanduser()
    if configured_path:
        candidates = [Path(configured_path).expanduser()]
    else:
        candidates = list(root.glob("stage5_collection_*/*.jsonl"))
    existing = []
    for candidate in candidates:
        try:
            if candidate.is_file():
                existing.append((candidate.stat().st_mtime, candidate))
        except OSError:
            continue
    if not existing:
        return {
            "state": "NOT_FOUND",
            "file": None,
            "size_bytes": 0,
            "last_write_age_seconds": None,
            "updated_at": None,
            "feed_connected": None,
            "latest_snapshot_as_of": None,
            "option_quote_count": None,
        }

    modified, path = max(existing, key=lambda item: item[0])
    current = time.time() if now is None else now
    age = max(0.0, current - modified)
    record = _latest_complete_record(path)
    snapshot = record.get("snapshot", {}) if record else {}
    quotes = snapshot.get("option_quotes") if isinstance(snapshot, dict) else None
    feed_connected = record.get("feed_connected") if record else None
    try:
        stat = path.stat()
    except OSError:
        return {
            "state": "NOT_FOUND",
            "file": None,
            "size_bytes": 0,
            "last_write_age_seconds": None,
            "updated_at": None,
            "feed_connected": None,
            "latest_snapshot_as_of": None,
            "option_quote_count": None,
        }
    if age > stale_after_seconds:
        state = "STALE"
    elif record is None:
        state = "NO VALID SNAPSHOT"
    elif feed_connected:
        state = "RECORDING"
    else:
        state = "FEED DISCONNECTED"
    try:
        shown_path = str(path.relative_to(root))
    except ValueError:
        shown_path = path.name
    return {
        "state": state,
        "file": shown_path,
        "size_bytes": stat.st_size,
        "last_write_age_seconds": round(age, 1),
        "updated_at": datetime.fromtimestamp(modified, timezone.utc).astimezone(IST).isoformat(timespec="seconds"),
        "feed_connected": feed_connected,
        "latest_snapshot_as_of": snapshot.get("as_of") if isinstance(snapshot, dict) else None,
        "option_quote_count": len(quotes) if isinstance(quotes, list) else None,
    }
