from __future__ import annotations

from typing import Any


def retain_held_option(
    new_map: dict[int, dict[str, Any]],
    held_position: dict[str, Any] | None,
    held_metadata: dict[str, Any] | None = None,
) -> dict[int, dict[str, Any]]:
    """
    Return the new ATM option map while retaining any open
    paper-position contract.

    Raises ValueError if an open position cannot be identified.
    """
    result = dict(new_map)

    if held_position is None:
        return result

    try:
        held_token = int(held_position["instrument_token"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("Open paper position has an invalid instrument token")

    if held_token <= 0:
        raise ValueError("Open paper position has an invalid instrument token")

    if held_token in result:
        return result

    if not isinstance(held_metadata, dict) or not held_metadata:
        raise ValueError(
            f"Metadata missing for held option token {held_token}"
        )

    result[held_token] = dict(held_metadata)

    return result