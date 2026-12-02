# Stage 5 — Offline backtesting

## Current scope

Stage 5 starts with a chronological evaluator for supplied Stage 3
`MarketSnapshot` records. It runs the existing `PaperRuntime`, `PaperEngine`, and charge
calculation in a fresh temporary SQLite database for each evaluation. There is no path
parameter for an existing paper account and there is no Kite client or network access in
the Stage 5 package.

The initial evaluation uses the existing strategy and risk defaults unchanged: ₹10,000
capital, ₹250 estimated risk per trade, ₹500 daily loss, two entries per day, one open
position, one whole lot, no expiry-day entries, the existing 09:30–14:45 entry window,
and the existing 15:20 paper square-off. Historical fills use the paper engine's current
bid/ask, one-tick slippage, brokerage, statutory charges, risk checks, and signal
deduplication. The current paper model applies one tick of slippage on each side and the
existing `OptionChargeRates` defaults. Those fee rates are model assumptions, not
reconstructed historical broker contract notes; verify and version them for the
historical period before interpreting any reported performance.

## Input data

Input is version-1 JSON Lines. Each line contains:

- `schema_version`: `1`
- `feed_connected`: boolean captured for that snapshot
- `snapshot`: Stage 3 market fields, aware IST `as_of`, `session_date`, and an array of
  `OptionQuote` fields, including actual two-sided bid/ask, quote age, contract identity,
  volume, OI, lot size, and tick size

The snapshot object uses the exact `MarketSnapshot` field names: `as_of`, `session_date`,
`spot_price`, `spot_age_seconds`, `future_price`, `future_age_seconds`, `future_vwap`,
`ema9`, `ema21`, `rsi14`, `atr14`, `opening_range_high`, `opening_range_low`, `local_pcr`,
`option_quotes`, and `news_risk`. Each option quote uses the `OptionQuote` names:
`instrument_token`, `symbol`, `strike`, `option_type`, `expiry`, `last_price`, `bid`,
`ask`, `volume`, `oi`, `oi_change`, `estimated_iv`, `lot_size`, `tick_size`, and
`age_seconds`. Dates use `YYYY-MM-DD`; `as_of` must be an ISO 8601 timezone-aware IST
timestamp. Optional values that were unavailable must be JSON `null`, not omitted data
filled with estimates. Rows must be strictly chronological across sessions.

Use only historical snapshots with timestamped contemporaneous quotes. Indicators must
be calculated using data available at or before that snapshot's `as_of`; do not include
unfinished or future candles. Preserve missing values as `null`. Keep `news_risk` as
`unknown` unless a historically timestamped source is part of the dataset. The loader
rejects malformed times, unsupported schema versions, non-boolean connection state, and
non-chronological or duplicate snapshot timestamps.

The existing option-chain snapshot tables do not contain all fields needed for this
backtest, including executable two-sided depth and the complete Stage 3 indicator set.
No existing database has been read or adapted. The repository currently has no supplied
qualifying historical dataset, so only synthetic and temporary-database tests have run;
there is no historical performance result yet.

## Run an out-of-sample split

```bash
source .venv/bin/activate
python scripts/stage5_backtest.py /path/to/historical_snapshots.jsonl --split-date YYYY-MM-DD
```

The split date is the first out-of-sample session. Sessions before it are evaluated in
one isolated run; sessions on or after it are evaluated in a separate fresh run. The
strategy parameters are fixed and not fitted on either partition. The report includes
snapshot/status counts, closed trades, net P&L, win rate, profit factor, closed-trade
drawdown, cash, the active Stage 3 strategy config, paper execution/charge assumptions,
and any unresolved open position. The CLI also reports the input file's SHA-256 and byte
size so the result can be tied to a specific dataset. No mark-to-market exit is invented
at the end of the dataset; an open position is reported unresolved.

The output is a research report only. A temporal split does not guarantee freedom from
data leakage in an externally prepared dataset. This backtester does not demonstrate
profitability, live readiness, or correctness of real-market execution.
