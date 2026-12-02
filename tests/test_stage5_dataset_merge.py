from datetime import date, datetime, timedelta
import json
import os
from zoneinfo import ZoneInfo

import pytest

from niftybot_stage3.models import MarketSnapshot, OptionQuote
from niftybot_stage5.backtest import BacktestFrame, load_jsonl, write_jsonl
from niftybot_stage5.dataset import merge_snapshot_files


IST = ZoneInfo("Asia/Kolkata")
DAY = date(2026, 12, 1)


def frame(minute, *, connected=True):
    quote = OptionQuote(7, "NIFTYCE", 25000, "CE", DAY + timedelta(days=7),
                        10, 9.95, 10, 4000, 25000, None, None, 65, .05, .5)
    snapshot = MarketSnapshot(
        datetime(2026, 12, 1, 10, minute, tzinfo=IST), DAY,
        25010, .5, 25020, .5, 25015, 25005, 24995, 55, 30,
        25000, 24950, 1.1, (quote,), "unknown",
    )
    return BacktestFrame(snapshot, connected)


def _age_file(path, seconds=60):
    stamp = path.stat().st_mtime - seconds
    os.utime(path, (stamp, stamp))


def test_merge_creates_new_ordered_file_and_integrity_report(tmp_path):
    first, second = tmp_path / "run1.jsonl", tmp_path / "run2.jsonl"
    write_jsonl([frame(0), frame(1, connected=False)], first)
    write_jsonl([frame(2)], second)
    _age_file(first)
    _age_file(second)
    output = tmp_path / "merged.jsonl"

    report = merge_snapshot_files([first, second], output)

    assert len(list(load_jsonl(output))) == 3
    assert report["snapshots"] == 3
    assert report["feed_connected"] == 2
    assert report["feed_disconnected"] == 1
    assert report["snapshots_with_two_sided_quotes"] == 3
    assert report["sha256"]
    assert report["bytes"] == output.stat().st_size
    assert report["quality"]["timestamp_gaps_over_2_seconds"] == 2
    assert report["quality"]["longest_feed_disconnected_seconds"] == 60
    assert report["quality"]["connected_snapshots_with_full_indicators"] == 2
    assert report["quality"]["connected_option_quotes_age_over_10_seconds"] == 0


def test_merge_rejects_out_of_order_inputs_without_publishing(tmp_path):
    first, second = tmp_path / "later.jsonl", tmp_path / "earlier.jsonl"
    write_jsonl([frame(2)], first)
    write_jsonl([frame(1)], second)
    _age_file(first)
    _age_file(second)
    output = tmp_path / "merged.jsonl"

    with pytest.raises(ValueError, match="strictly chronological"):
        merge_snapshot_files([first, second], output)
    assert not output.exists()


def test_merge_refuses_active_inputs_and_existing_output(tmp_path):
    source = tmp_path / "run.jsonl"
    write_jsonl([frame(0)], source)
    output = tmp_path / "merged.jsonl"
    with pytest.raises(ValueError, match="appears active"):
        merge_snapshot_files([source], output)
    assert not output.exists()

    _age_file(source)
    output.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        merge_snapshot_files([source], output)
    assert output.read_text(encoding="utf-8") == "keep"


def test_merge_refuses_duplicate_timestamps(tmp_path):
    first, second = tmp_path / "run1.jsonl", tmp_path / "run2.jsonl"
    write_jsonl([frame(0)], first)
    write_jsonl([frame(0)], second)
    _age_file(first)
    _age_file(second)

    with pytest.raises(ValueError, match="strictly chronological"):
        merge_snapshot_files([first, second], tmp_path / "merged.jsonl")
