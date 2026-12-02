from datetime import date

import pytest

from niftybot_stage4.database import PaperDatabase


def test_initial_account_is_created(tmp_path):
    db = PaperDatabase(tmp_path / "paper.db")

    account = db.get_account()

    assert account["initial_capital"] == 10_000
    assert account["cash_balance"] == 10_000
    assert account["realised_pnl"] == 0


def test_account_survives_database_reopen(tmp_path):
    path = tmp_path / "paper.db"

    PaperDatabase(path, initial_capital=10_000)
    reopened = PaperDatabase(path, initial_capital=20_000)

    assert reopened.get_account()["initial_capital"] == 10_000
    assert reopened.get_account()["cash_balance"] == 10_000


def test_daily_stats_default_to_zero(tmp_path):
    db = PaperDatabase(tmp_path / "paper.db")

    stats = db.get_daily_stats(date(2026, 11, 27))

    assert stats["entries"] == 0
    assert stats["realised_pnl"] == 0


def test_audit_event_is_persisted(tmp_path):
    db = PaperDatabase(tmp_path / "paper.db")

    db.record_event(
        "TEST",
        "Database test event",
        {"symbol": "NIFTY"},
    )

    events = db.list_events()

    assert len(events) == 1
    assert events[0]["event_type"] == "TEST"
    assert events[0]["message"] == "Database test event"
    assert '"symbol": "NIFTY"' in events[0]["details_json"]


def test_invalid_capital_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        PaperDatabase(tmp_path / "paper.db", initial_capital=0)


def test_event_limit_must_be_positive(tmp_path):
    db = PaperDatabase(tmp_path / "paper.db")

    with pytest.raises(ValueError):
        db.list_events(limit=0)
