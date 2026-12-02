import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import option_chain_snapshot as snapshot


def make_chain(strike_count=2):
    now = datetime.now(timezone.utc)
    chain = []

    for index in range(strike_count):
        for option_type in ("CE", "PE"):
            chain.append({
                "symbol": f"TEST{index}{option_type}",
                "strike": 25000 + index * 50,
                "type": option_type,
                "status": "FRESH",
                "received": now + timedelta(milliseconds=index * 100),
                "oi": 1000,
            })

    return chain


def test_complete_synchronized_chain_is_valid():
    chain = make_chain()

    result = snapshot.validate_chain_quality(
        chain, {25000, 25050}, [], []
    )

    assert result["complete"] is True
    assert result["synchronized"] is True
    assert result["all_oi_available"] is True
    assert result["analytics_valid"] is True


def test_missing_contract_makes_chain_incomplete():
    chain = make_chain()
    chain.pop()

    result = snapshot.validate_chain_quality(
        chain, {25000, 25050}, ["TEST1PE"], []
    )

    assert result["complete"] is False
    assert result["synchronized"] is False
    assert result["analytics_valid"] is False


def test_stale_contract_makes_chain_incomplete():
    chain = make_chain()
    chain[-1]["status"] = "STALE"

    result = snapshot.validate_chain_quality(
        chain, {25000, 25050}, [], [("TEST1PE", 15)]
    )

    assert result["complete"] is False
    assert result["synchronized"] is False
    assert result["analytics_valid"] is False


def test_exact_three_second_spread_is_accepted():
    chain = make_chain()
    first_time = chain[0]["received"]

    for item in chain:
        item["received"] = first_time

    chain[-1]["received"] = first_time + timedelta(seconds=3)

    result = snapshot.validate_chain_quality(
        chain, {25000, 25050}, [], []
    )

    assert result["chain_spread"] == 3
    assert result["synchronized"] is True
    assert result["analytics_valid"] is True


def test_spread_above_three_seconds_is_rejected():
    chain = make_chain()
    first_time = chain[0]["received"]

    for item in chain:
        item["received"] = first_time

    chain[-1]["received"] = first_time + timedelta(seconds=3, milliseconds=1)

    result = snapshot.validate_chain_quality(
        chain, {25000, 25050}, [], []
    )

    assert result["complete"] is True
    assert result["synchronized"] is False
    assert result["analytics_valid"] is False


def test_missing_oi_rejects_analytics():
    chain = make_chain()
    chain[-1]["oi"] = None

    result = snapshot.validate_chain_quality(
        chain, {25000, 25050}, [], []
    )

    assert result["complete"] is True
    assert result["synchronized"] is True
    assert result["all_oi_available"] is False
    assert result["analytics_valid"] is False


def test_empty_chain_is_not_valid():
    result = snapshot.validate_chain_quality(
        [], {25000, 25050}, ["missing"], []
    )

    assert result["complete"] is False
    assert result["chain_spread"] is None
    assert result["synchronized"] is False
    assert result["analytics_valid"] is False


def test_quality_message_complete_snapshot():
    assert snapshot.quality_message_for_snapshot(
        True, True, True
    ) == "Complete, synchronized and OI validated"


def test_quality_message_incomplete_contract_data():
    assert snapshot.quality_message_for_snapshot(
        False, False, False
    ) == "Incomplete contract data"


def test_quality_message_synchronization_failure():
    assert snapshot.quality_message_for_snapshot(
        True, False, False
    ) == "Chain synchronization failed"


def test_quality_message_oi_unavailable():
    assert snapshot.quality_message_for_snapshot(
        True, True, False
    ) == "OI data unavailable"
