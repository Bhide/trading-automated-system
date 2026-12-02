import sqlite3
from niftybot.db import Database


def test_database_initialises_and_logs(tmp_path):
    db_path = tmp_path / "state" / "bot.sqlite3"
    db = Database(db_path)
    db.log_event("TEST", "database test event", payload={"safe": True})
    with sqlite3.connect(db_path) as conn:
        row = conn.execute("SELECT event_type, message FROM events ORDER BY id DESC LIMIT 1").fetchone()
    assert row == ("TEST", "database test event")
