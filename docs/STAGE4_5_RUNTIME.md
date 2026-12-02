# Stage 4.5 — Collector to paper runtime

## Data and execution flow

The integration uses the existing `scripts/market_data_collector.py` KiteTicker
connection. The tick callback updates in-memory market state, completes spot candles,
and enqueues market rows for the existing writer. It does not evaluate signals or call
the paper database.

`niftybot_stage4/collector_adapter.py` copies validated collector state into Stage 3
`MarketSnapshot` and `OptionQuote` values. Active option subscriptions, timezone-aware
receipt times, two-sided ordered depth, matching metadata, completed candles, and the
existing indicator calculations are required. Missing measurements remain `None`.
News risk remains `unknown`; futures `average_traded_price` is used only as a documented
proxy for `future_vwap`.

`niftybot_stage4/collector_callbacks.py` owns the testable WebSocket connection callbacks
and explicit connection transitions. `niftybot_stage4/runtime_worker.py` polls outside
the callback, handles bounded shutdown/error limits, and checks feed/subscription health.
ATM refresh requests are queued from spot ticks and processed by the worker; the paper
database read used to retain an open option contract therefore stays outside `on_ticks`.
The worker copies subscription metadata, latest ticks, and candle history under the
collector snapshot lock, then releases locks before calling `PaperRuntime` or SQLite.

`niftybot_stage4/paper_runtime.py` evaluates Stage 3 decisions and delegates simulated
entries/exits to `PaperEngine` and `PaperDatabase`. An unhealthy/disconnected feed blocks
new entries. Existing positions are not synthetically closed on disconnect. The engine
keeps its existing capital, per-trade risk, daily loss, entry count, position count,
whole-lot, expiry-day, and square-off checks.

## Safe verification

Local tests require no credentials or network:

```bash
source .venv/bin/activate
python -m pytest -q
```

`scripts/stage45_paper_smoke.py` runs a synthetic adapter → worker → runtime → paper engine
cycle in a temporary database. It makes no network calls and reads no credentials.

`scripts/stage45_kite_smoke.py --duration 30` is a separate, explicitly authorized
read-only Kite smoke. It authenticates using the existing local token, collects market
data for a bounded period, and redirects both collector databases into a temporary
directory that is removed when the process exits. Do not run it without authorization
for the external read-only test. It does not place or modify orders.

The normal collector defaults remain `data/nifty_bot.sqlite3` and
`data/paper_trading.sqlite3`; do not run the collector without the temporary database
runner during tests or smoke checks. Do not inspect or change existing project databases.

## Latest live smoke result

On 2 December 2026, a 30-second authorized smoke received 1,305 ticks, completed one
WebSocket subscription setup, and generated 29 runtime audit events. New entries were
blocked because one-lot premium debit exceeded the ₹10,000 paper capital. No simulated
position was opened. The runner stopped the feed and writer cleanly, then removed both
temporary databases. This short run confirms feed-to-runtime integration only; it does
not establish strategy profitability, long-term stability, or real-market execution
correctness.

## Safety properties

- No `kite.place_order`, `kite.modify_order`, `kite.cancel_order`, or equivalent live
  order API is used by this integration.
- Missing or invalid option depth is not replaced with LTP.
- Disconnection never creates a synthetic exit price.
- Runtime and database operations stay outside the Kite tick callback.
- An unresolved open position continues to block new entries under the existing recovery
  policy.
