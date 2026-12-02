
import pytest

from niftybot_stage4.market_state import MarketState


def test_update_and_get_latest_tick():
    state = MarketState()

    tick = {"last_price": 25000.0, "volume": 1000}

    state.update(256265, tick)

    assert state.get(256265) == tick


def test_update_replaces_previous_tick():
    state = MarketState()

    state.update(256265, {"last_price": 25000.0})
    state.update(256265, {"last_price": 25010.0})

    assert state.get(256265) == {"last_price": 25010.0}
    assert len(state) == 1


def test_get_unknown_token_returns_none():
    state = MarketState()

    assert state.get(256265) is None


def test_snapshot_returns_all_ticks():
    state = MarketState()

    state.update(256265, {"last_price": 25000.0})
    state.update(15072002, {"last_price": 25050.0})

    snapshot = state.snapshot()

    assert len(snapshot) == 2
    assert snapshot[256265]["last_price"] == 25000.0
    assert snapshot[15072002]["last_price"] == 25050.0


def test_update_rejects_invalid_token():
    state = MarketState()

    with pytest.raises(ValueError):
        state.update(0, {"last_price": 25000.0})


def test_update_rejects_non_dictionary_tick():
    state = MarketState()

    with pytest.raises(ValueError):
        state.update(256265, "invalid")


def test_get_returns_independent_copy():
    state = MarketState()

    state.update(
        256265,
        {"depth": {"buy": [{"price": 25000.0}]}}
    )

    result = state.get(256265)
    result["depth"]["buy"][0]["price"] = 1.0

    assert state.get(256265)["depth"]["buy"][0]["price"] == 25000.0


def test_snapshot_returns_independent_copy():
    state = MarketState()

    state.update(256265, {"last_price": 25000.0})

    result = state.snapshot()
    result[256265]["last_price"] = 1.0

    assert state.get(256265)["last_price"] == 25000.0


def test_remove_token():
    state = MarketState()

    state.update(256265, {"last_price": 25000.0})
    state.remove(256265)

    assert state.get(256265) is None
    assert len(state) == 0


def test_clear_all_tokens():
    state = MarketState()

    state.update(256265, {"last_price": 25000.0})
    state.update(15072002, {"last_price": 25050.0})

    state.clear()

    assert len(state) == 0
    assert state.snapshot() == {}
