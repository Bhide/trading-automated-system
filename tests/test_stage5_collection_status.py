import json

from niftybot_stage5.collection_status import stage5_collection_status


def _record(*, connected=True, as_of="2026-12-02T11:30:00+05:30", quotes=2):
    return {
        "schema_version": 1,
        "feed_connected": connected,
        "snapshot": {
            "as_of": as_of,
            "option_quotes": [{"bid": 10, "ask": 10.05} for _ in range(quotes)],
        },
    }


def test_dashboard_status_finds_active_latest_collection(tmp_path):
    data_dir = tmp_path / "data"
    folder = data_dir / "stage5_collection_test"
    folder.mkdir(parents=True)
    path = folder / "snapshots.jsonl"
    path.write_text(json.dumps(_record()) + "\n", encoding="utf-8")
    now = path.stat().st_mtime + 2

    result = stage5_collection_status(data_dir, now=now)

    assert result["state"] == "RECORDING"
    assert result["file"] == "stage5_collection_test/snapshots.jsonl"
    assert result["feed_connected"] is True
    assert result["option_quote_count"] == 2
    assert result["latest_snapshot_as_of"] == "2026-12-02T11:30:00+05:30"


def test_dashboard_status_distinguishes_feed_disconnect_and_stale_file(tmp_path):
    data_dir = tmp_path / "data"
    folder = data_dir / "stage5_collection_test"
    folder.mkdir(parents=True)
    path = folder / "snapshots.jsonl"
    path.write_text(json.dumps(_record(connected=False)) + "\n", encoding="utf-8")
    recent_now = path.stat().st_mtime + 2
    assert stage5_collection_status(data_dir, now=recent_now)["state"] == "FEED DISCONNECTED"
    stale = stage5_collection_status(data_dir, now=recent_now + 30)
    assert stale["state"] == "STALE"
    assert stale["feed_connected"] is False


def test_dashboard_status_uses_configured_file_and_handles_partial_tail(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = tmp_path / "outside" / "capture.jsonl"
    path.parent.mkdir()
    path.write_text(json.dumps(_record(quotes=1)) + "\n{" , encoding="utf-8")
    now = path.stat().st_mtime + 1

    result = stage5_collection_status(data_dir, path, now=now)

    assert result["state"] == "RECORDING"
    assert result["file"] == "capture.jsonl"
    assert result["option_quote_count"] == 1


def test_dashboard_status_handles_missing_collection(tmp_path):
    result = stage5_collection_status(tmp_path / "data")
    assert result["state"] == "NOT_FOUND"
    assert result["file"] is None
