
import pytest

from niftybot_stage4.charges import calculate_option_order_charges


def test_buy_order_charges():
    charges = calculate_option_order_charges(
        price=10.05,
        quantity=65,
        side="BUY",
    )

    assert charges["turnover"] == 653.25
    assert charges["brokerage"] == 20.00
    assert charges["stt"] == 0.00
    assert charges["stamp_duty"] == 0.02
    assert charges["total_charges"] == 23.89


def test_sell_order_charges():
    charges = calculate_option_order_charges(
        price=9.85,
        quantity=65,
        side="SELL",
    )

    assert charges["turnover"] == 640.25
    assert charges["brokerage"] == 20.00
    assert charges["stt"] == 1.00
    assert charges["stamp_duty"] == 0.00
    assert charges["total_charges"] == 24.87


@pytest.mark.parametrize(
    "side",
    ["INVALID", "", "BUYSELL"],
)
def test_invalid_order_side(side):
    with pytest.raises(ValueError):
        calculate_option_order_charges(
            price=10.0,
            quantity=65,
            side=side,
        )


@pytest.mark.parametrize(
    "price,quantity",
    [
        (0, 65),
        (-1, 65),
        (10, 0),
        (10, -65),
        (10, 65.5),
        (10, True),
    ],
)
def test_invalid_order_inputs(price, quantity):
    with pytest.raises(ValueError):
        calculate_option_order_charges(
            price=price,
            quantity=quantity,
            side="BUY",
        )

