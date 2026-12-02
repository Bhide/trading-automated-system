# Data and audit fields

- `market_ticks.exchange_timestamp`: source/exchange timestamp in the received packet.
- `market_ticks.received_at`: local receive time; compare both to detect lag.
- `instrument_token`: session-specific derivative token; resolve from current instrument master.
- `oi`: current open interest. Store observations to compute change in OI.
- `candles.candle_timestamp`: exchange-local candle start time in ISO form.
- `paper_trades.planned_risk`: `(entry premium - planned stop premium) * quantity`.
- `paper_trades.premium_debit`: `entry premium * quantity`, before charges.
- `paper_trades.net_pnl`: after modeled fees, taxes and slippage (later stage).

Persist source and local receive timestamps. Do not silently reinterpret naive timestamps.
