import logging

import pytest

from niftybot_stage4.run_logging import RateLimitedRuntimeLogger, RunLogSession


def test_run_log_session_writes_to_a_new_file_and_refuses_overwrite(tmp_path):
    path = tmp_path / "run.log"
    previous_level = logging.getLogger().level
    session = RunLogSession(path)
    try:
        logging.getLogger("test.run_log").warning("synthetic event")
    finally:
        session.close()
        logging.getLogger().setLevel(previous_level)
    assert "synthetic event" in path.read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        RunLogSession(path)


def test_runtime_logger_rate_limits_cycles_but_logs_changes_and_heartbeat():
    class FakeLogger:
        def __init__(self):
            self.events = []

        def info(self, template, status, message):
            self.events.append((status, message))

    now = [0.0]
    sink = FakeLogger()
    report = RateLimitedRuntimeLogger(
        sink, min_interval=5, heartbeat=60, monotonic=lambda: now[0]
    )
    result = lambda status, message="m": type(
        "Result", (), {"status": status, "message": message}
    )()

    report(result("NO_SIGNAL"))
    now[0] = 1
    report(result("NO_SIGNAL", "changed detail"))
    now[0] = 2
    report(result("BLOCKED"))
    now[0] = 5
    report(result("BLOCKED"))
    now[0] = 65
    report(result("BLOCKED", "heartbeat"))

    assert sink.events == [
        ("NO_SIGNAL", "m"),
        ("BLOCKED", "m"),
        ("BLOCKED", "heartbeat"),
    ]
