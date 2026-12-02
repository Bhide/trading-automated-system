from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from niftybot_stage4.market_session import (
    DEFAULT_MARKET_CLOSE,
    parse_market_close,
    seconds_until_market_close,
)


IST = ZoneInfo("Asia/Kolkata")


def test_default_equity_derivatives_close_is_1545_ist():
    assert DEFAULT_MARKET_CLOSE.strftime("%H:%M") == "15:45"
    now = datetime(2026, 12, 2, 15, 44, 30, tzinfo=IST)
    assert seconds_until_market_close(now) == 30


def test_market_close_delay_handles_utc_and_after_close():
    now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    assert seconds_until_market_close(now) == 15 * 60
    after_close = datetime(2026, 12, 2, 15, 46, tzinfo=IST)
    assert seconds_until_market_close(after_close) == 0


def test_market_close_override_is_validated():
    assert parse_market_close("15:30").strftime("%H:%M") == "15:30"
    assert parse_market_close(None) == DEFAULT_MARKET_CLOSE
    with pytest.raises(ValueError, match="HH:MM"):
        parse_market_close("3:45 pm")


def test_market_close_delay_requires_aware_time():
    with pytest.raises(ValueError, match="timezone-aware"):
        seconds_until_market_close(datetime(2026, 12, 2, 12, 0))
