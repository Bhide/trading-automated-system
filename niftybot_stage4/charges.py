from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import math


@dataclass(frozen=True)
class OptionChargeRates:
    brokerage_per_order: Decimal = Decimal("20")
    stt_sell_rate: Decimal = Decimal("0.0015")
    exchange_rate: Decimal = Decimal("0.0003553")
    sebi_rate: Decimal = Decimal("0.000001")
    gst_rate: Decimal = Decimal("0.18")
    stamp_buy_rate: Decimal = Decimal("0.00003")


def _decimal(value: int | float | Decimal) -> Decimal:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Charge inputs must be finite")
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("Charge inputs must be finite")
    return result


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _rupee(value: Decimal) -> Decimal:
    return value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def calculate_option_round_trip_charges(
    entry_price: int | float | Decimal,
    exit_price: int | float | Decimal,
    quantity: int,
    rates: OptionChargeRates = OptionChargeRates(),
) -> dict[str, float]:
    """
    Estimate NSE index-option charges for one completed buy/sell trade.

    Prices are option premiums per unit. Quantity is the total number
    of option units, not the number of lots.

    STT applies to sell-side premium turnover. Stamp duty applies to
    buy-side premium turnover. GST applies to brokerage, exchange and
    SEBI charges.

    Rates are configurable assumptions and should be checked against
    the broker's current tariff and contract note.
    """
    buy_price = _decimal(entry_price)
    sell_price = _decimal(exit_price)

    if not buy_price.is_finite() or buy_price <= 0:
        raise ValueError("Entry price must be finite and positive")
    if not sell_price.is_finite() or sell_price <= 0:
        raise ValueError("Exit price must be finite and positive")
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ValueError("Quantity must be a positive integer")

    if rates.brokerage_per_order < 0:
        raise ValueError("Brokerage cannot be negative")

    buy_turnover = buy_price * quantity
    sell_turnover = sell_price * quantity
    total_turnover = buy_turnover + sell_turnover

    brokerage = rates.brokerage_per_order * 2
    stt = _rupee(sell_turnover * rates.stt_sell_rate)
    exchange = _money(total_turnover * rates.exchange_rate)
    sebi = _money(total_turnover * rates.sebi_rate)
    gst = _money((brokerage + exchange + sebi) * rates.gst_rate)
    stamp_duty = _money(buy_turnover * rates.stamp_buy_rate)

    total = brokerage + stt + exchange + sebi + gst + stamp_duty

    return {
        "buy_turnover": float(_money(buy_turnover)),
        "sell_turnover": float(_money(sell_turnover)),
        "total_turnover": float(_money(total_turnover)),
        "brokerage": float(_money(brokerage)),
        "stt": float(stt),
        "exchange_charges": float(exchange),
        "sebi_charges": float(sebi),
        "gst": float(gst),
        "stamp_duty": float(stamp_duty),
        "total_charges": float(_money(total)),
    }

def calculate_option_order_charges(
    price: int | float | Decimal,
    quantity: int,
    side: str,
    rates: OptionChargeRates = OptionChargeRates(),
) -> dict[str, float]:
    """
    Calculate estimated charges for one option BUY or SELL order.

    BUY: brokerage, exchange, SEBI, GST and stamp duty.
    SELL: brokerage, STT, exchange, SEBI and GST.
    """
    order_price = _decimal(price)

    if order_price <= 0:
        raise ValueError("Order price must be positive and finite")

    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ValueError("Quantity must be a positive integer")

    side = side.upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("Side must be BUY or SELL")

    if rates.brokerage_per_order < 0:
        raise ValueError("Brokerage cannot be negative")

    turnover = order_price * quantity
    brokerage = _money(rates.brokerage_per_order)
    exchange = _money(turnover * rates.exchange_rate)
    sebi = _money(turnover * rates.sebi_rate)

    stt = (
        _rupee(turnover * rates.stt_sell_rate)
        if side == "SELL"
        else Decimal("0")
    )

    stamp_duty = (
        _money(turnover * rates.stamp_buy_rate)
        if side == "BUY"
        else Decimal("0")
    )

    gst = _money(
        (brokerage + exchange + sebi) * rates.gst_rate
    )

    total = _money(
        brokerage + stt + exchange + sebi + gst + stamp_duty
    )

    return {
        "turnover": float(_money(turnover)),
        "brokerage": float(brokerage),
        "stt": float(stt),
        "exchange_charges": float(exchange),
        "sebi_charges": float(sebi),
        "gst": float(gst),
        "stamp_duty": float(stamp_duty),
        "total_charges": float(total),
    }

