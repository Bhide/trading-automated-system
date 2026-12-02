import pytest

from niftybot_stage4.subscriptions import retain_held_option


def test_no_open_position_returns_new_map():
    new_map = {100: {"symbol": "NIFTYCE"}}

    result = retain_held_option(new_map, None)

    assert result == new_map


def test_held_option_already_in_new_map():
    new_map = {100: {"symbol": "NIFTYCE"}}
    position = {"instrument_token": 100}

    result = retain_held_option(new_map, position)

    assert result == new_map


def test_held_option_outside_atm_range_is_retained():
    new_map = {200: {"symbol": "NEWCE"}}
    position = {"instrument_token": 100}
    metadata = {"symbol": "HELDCE", "lot_size": 65}

    result = retain_held_option(
        new_map,
        position,
        metadata,
    )

    assert set(result) == {100, 200}
    assert result[100] == metadata


def test_missing_held_metadata_is_rejected():
    new_map = {200: {"symbol": "NEWCE"}}
    position = {"instrument_token": 100}

    with pytest.raises(ValueError, match="Metadata missing"):
        retain_held_option(new_map, position)


def test_invalid_held_token_is_rejected():
    new_map = {200: {"symbol": "NEWCE"}}
    position = {"instrument_token": 0}

    with pytest.raises(ValueError, match="invalid instrument token"):
        retain_held_option(new_map, position)


def test_original_map_is_not_modified():
    new_map = {200: {"symbol": "NEWCE"}}
    position = {"instrument_token": 100}
    metadata = {"symbol": "HELDCE"}

    retain_held_option(new_map, position, metadata)

    assert set(new_map) == {200}