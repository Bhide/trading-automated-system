# Stage 4.5 — Paper runtime orchestration core

## Scope

`niftybot_stage4/paper_runtime.py` adds a paper-only coordinator between an already-built
Stage 3 `MarketSnapshot`, the Stage 3 `evaluate()` function, and the existing Stage 4
`PaperEngine` / `PaperDatabase` public methods.

It does **not** connect to Kite, parse WebSocket packets, or call any live-order method.
The existing Stage 2 collector remains the only market-data connection.

## Copy into the project

From the extracted patch root, copy:

- `niftybot_stage4/paper_runtime.py` into the project's `niftybot_stage4/`
- `tests/test_paper_runtime.py` into the project's `tests/`

Do not replace existing files. This patch adds new files only.

## Expected existing interfaces

The runtime uses these public methods:

- `PaperDatabase.get_account()` with `cash_balance`
- `PaperDatabase.get_daily_stats(session_date)` with `entries` and `realised_pnl`
- `PaperDatabase.get_open_position()` returning `symbol`, `instrument_token`, `stop_price`, and `session_date`
- `PaperDatabase.record_event(event_type, message, details)`
- `PaperEngine.open_position(decision, quote, session_date, as_of, signal_id)`
- `PaperEngine.close_position(quote, as_of, reason)`

These signatures were taken from the earlier Stage 4 source snapshot available in the project handover. Confirm them against the current local implementation before merging if Stage 4 has since changed.

## Create the runtime

```python
from niftybot_stage4.paper_engine import PaperConfig, PaperEngine
from niftybot_stage4.database import PaperDatabase
from niftybot_stage4.paper_runtime import PaperRuntime, PaperRuntimeConfig

paper_db = PaperDatabase("data/paper_trading.sqlite3", initial_capital=10_000)
paper_engine = PaperEngine(paper_db, PaperConfig())
runtime = PaperRuntime(paper_db, paper_engine, PaperRuntimeConfig())
```

Use your existing paper database path if one is already in use. Do not point this at
`data/nifty_bot.sqlite3`, which is the market-data database.

## Call from a worker, not from `on_ticks`

The existing collector should continue to own the KiteTicker connection. Once it has a
fresh, complete `MarketSnapshot` from its in-memory state/candle builder, call:

```python
result = runtime.process_snapshot(
    snapshot,
    feed_connected=collector_connection_is_healthy,
)
```

Do not call this once for every individual raw tick inside `on_ticks`. Keep the callback
short: update the collector's in-memory state / queue, then let a separate worker build
snapshots and call the runtime. Avoid starting a second KiteTicker connection.

The exact collector hook is intentionally not included in this patch because the current
local `scripts/market_data_collector.py` was not available in the handover files. The
Stage 3 `stage2_adapter.py` currently expects a `niftybot_stage2.scanner.Scanner` object;
that is not the same interface as the root-level collector script and must not be wired
without inspecting the real script first.

## Runtime behaviours

- Reads paper-account cash, daily entries/P&L, and open position from SQLite each cycle.
- Evaluates new entries only when the feed is marked connected.
- Uses the exact contract symbol **and** instrument token when matching quotes.
- Monitors a fresh option bid against the persisted stop price.
- Uses the existing PaperEngine close method for simulated STOP_LOSS and EOD_SQUARE_OFF exits.
- Uses a deterministic signal ID for each contract/direction/minute to suppress tick spam.
- Blocks on stale/missing/crossed quotes, database uncertainty, feed disconnection, invalid
  timestamps, or an unresolved position from a prior session.
- Never substitutes LTP for a missing bid/ask and never invents an exit fill.
- Does not permit a next-session quote to close a prior-session position automatically.

A simulated stop is **not** an exchange-hosted protective order. If the feed or process is
down, this runtime cannot guarantee an exit. A position that remains open or cannot be
verified is surfaced as unresolved and blocks further entries.

## Test

From the project root, after copying the files:

```bash
source .venv/bin/activate
python -m pytest -q tests/test_paper_runtime.py
python -m pytest -q
```

No API token or live Kite connection is required for these tests.

## Kite feed constraints to preserve during integration

As checked against the current official Kite Connect documentation on 30 November 2026:

- Keep the existing KiteTicker connection; one API key supports up to three WebSocket connections, and one connection can subscribe to up to 3,000 instruments.
- Use `MODE_FULL` for option contracts when the runtime needs market depth. Full packets carry five bid and five offer levels and the additional quote fields, including open interest. `MODE_QUOTE` is a shorter quote packet and does not provide full market depth.
- Keep raw `on_ticks` work short. Update in-memory state / enqueue normalized ticks, and do SQLite aggregation plus snapshot construction in a separate worker.
- Refresh and persist the instrument master daily. Store `exchange + tradingsymbol` as the durable contract identity; do not rely on `instrument_token` alone across expiries because tokens can be reused for expired derivatives.

Official references: https://kite.trade/docs/connect/v3/websocket/ and https://kite.trade/docs/connect/v3/market-quotes/
