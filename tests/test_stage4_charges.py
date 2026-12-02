import pytest

from niftybot_stage4.charges import (
    OptionChargeRates,
    calculate_option_round_trip_charges,
)


def test_nifty_option_round_trip_charges():
    charges = calculate_option_round_trip_charges(
        entry_price=10.05,
        exit_price=9.85,
        quantity=65,
    )

    assert charges["buy_turnover"] == pytest.approx(653.25)
    assert charges["sell_turnover"] == pytest.approx(640.25)
    assert charges["brokerage"] == pytest.approx(40.00)
    assert charges["stt"] == pytest.approx(1.00)
    assert charges["exchange_charges"] == pytest.approx(0.46)
    assert charges["sebi_charges"] == pytest.approx(0.00)
    assert charges["gst"] == pytest.approx(7.28)
    assert charges["stamp_duty"] == pytest.approx(0.02)
    assert charges["total_charges"] == pytest.approx(48.76)


def test_stt_rounds_to_nearest_rupee():
    charges = calculate_option_round_trip_charges(
        entry_price=100,
        exit_price=100,
        quantity=65,
    )

    assert charges["stt"] == pytest.approx(10)


def test_custom_brokerage_is_supported():
    rates = OptionChargeRates(
        brokerage_per_order=__import__("decimal").Decimal("10")
    )

    charges = calculate_option_round_trip_charges(
        entry_price=100,
        exit_price=105,
        quantity=65,
        rates=rates,
    )

    assert charges["brokerage"] == pytest.approx(20)


@pytest.mark.parametrize(
    "entry, exit_price, quantity",
    [
        (0, 100, 65),
        (100, 0, 65),
        (-1, 100, 65),
        (100, 105, 0),
        (100, 105, -65),
        (100, 105, 65.5),
        (float("nan"), 100, 65),
        (100, float("inf"), 65),
    ],
)
def test_invalid_charge_inputs_are_rejected(entry, exit_price, quantity):
    with pytest.raises(ValueError):
        calculate_option_round_trip_charges(
            entry_price=entry,
            exit_price=exit_price,
            quantity=quantity,
        )
