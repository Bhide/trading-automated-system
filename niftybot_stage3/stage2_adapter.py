from __future__ import annotations

from datetime import datetime

from .models import MarketSnapshot, NewsRisk, OptionQuote


def snapshot_from_stage2(scanner, news_risk: NewsRisk = "unknown",
                         as_of: datetime | None = None) -> MarketSnapshot:
    """Adapt a prepared/running Stage 2 Scanner instance into a Stage 3 snapshot.

    The Stage 2 scanner must have completed ``prepare()`` and received WebSocket ticks.
    This adapter reads its in-memory market state; it performs no API request and does not
    alter the scanner. It intentionally derives indicator values using Stage 2's functions
    so the Stage 3 rules consume the same candle series displayed by Stage 2.
    """
    from niftybot_stage2.scanner import (
        IST, atr, ema, implied_vol, now_ist, opening_range, rsi, vwap,
    )

    stamp = as_of or now_ist()
    spot, future, expiry, atm, option_rows, indices, rows = scanner.universe
    spot_state = scanner._state(spot)
    future_state = scanner._state(future)
    spot_price = spot_state.get("last_price")
    future_price = future_state.get("last_price")
    spot_age = scanner._age(spot)
    future_age = scanner._age(future)

    spot_bars = scanner.bars[int(spot["instrument_token"])]
    future_bars = scanner.bars[int(future["instrument_token"])]
    today_future_bars = [bar for bar in future_bars if bar["ts"].date() == stamp.date()]
    closes = [bar["close"] for bar in spot_bars]
    ema9 = ema(closes, 9)
    ema21 = ema(closes, 21)
    rsi14 = rsi(closes, 14)
    atr14 = atr(
        [bar["high"] for bar in spot_bars],
        [bar["low"] for bar in spot_bars],
        closes,
        14,
    )
    future_vwap = vwap(today_future_bars)
    opening = opening_range(spot_bars, stamp.date())

    option_quotes = []
    call_oi = put_oi = 0
    session_date_text = stamp.date().isoformat()
    for row in option_rows:
        state = scanner._state(row)
        oi = state.get("oi")
        volume = state.get("volume")
        token = int(row["instrument_token"])
        baseline = scanner.store.baseline(session_date_text, token, oi)
        oi_change = int(oi) - baseline if oi is not None and baseline is not None else None
        if oi is not None:
            if row["instrument_type"] == "CE":
                call_oi += int(oi)
            else:
                put_oi += int(oi)
        bid, ask = state.get("bid"), state.get("ask")
        premium = ((float(bid) + float(ask)) / 2.0
                   if bid is not None and ask is not None and float(ask) >= float(bid)
                   else state.get("last_price"))
        iv = None
        if premium and spot_price:
            iv = implied_vol(
                float(premium), float(spot_price), float(row["strike"]),
                row["expiry"], stamp, scanner.cfg.rate,
                row["instrument_type"],
            )
        option_quotes.append(OptionQuote(
            instrument_token=token,
            symbol=str(row["tradingsymbol"]),
            strike=float(row["strike"]),
            option_type=row["instrument_type"],
            expiry=row["expiry"],
            last_price=float(state["last_price"]) if state.get("last_price") is not None else None,
            bid=float(bid) if bid is not None else None,
            ask=float(ask) if ask is not None else None,
            volume=int(volume) if volume is not None else None,
            oi=int(oi) if oi is not None else None,
            oi_change=oi_change,
            estimated_iv=iv,
            lot_size=int(row["lot_size"]),
            tick_size=float(row["tick_size"]),
            age_seconds=scanner._age(row),
        ))

    local_pcr = (put_oi / call_oi) if call_oi > 0 else None
    return MarketSnapshot(
        as_of=stamp,
        session_date=stamp.date(),
        spot_price=float(spot_price) if spot_price is not None else None,
        spot_age_seconds=spot_age,
        future_price=float(future_price) if future_price is not None else None,
        future_age_seconds=future_age,
        future_vwap=future_vwap,
        ema9=ema9,
        ema21=ema21,
        rsi14=rsi14,
        atr14=atr14,
        opening_range_high=opening[0] if opening else None,
        opening_range_low=opening[1] if opening else None,
        local_pcr=local_pcr,
        option_quotes=tuple(option_quotes),
        news_risk=news_risk,
    )
