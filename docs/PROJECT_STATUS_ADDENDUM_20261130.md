# Project status addendum — 2026-11-30

## Stage 4.5 runtime orchestration core

Added a standalone paper-only `PaperRuntime` to coordinate Stage 3 decisions with the
Stage 4 paper engine. It is snapshot-driven and intentionally has no Kite client or live
order interface.

Coverage includes: fresh approved entry, SQLite-backed risk state, feed-disconnect entry
block, exact symbol/token matching, stop-loss monitoring using bid, stale/missing quote
rejection, end-of-day square-off, prior-session unresolved-position detection, and stable
one-minute signal IDs.

The accompanying test suite is isolated with fake database/engine implementations so it
does not mutate the user's paper database or contact Zerodha.

## Not yet complete

The local `scripts/market_data_collector.py` hook is not integrated. Stage 3's existing
`stage2_adapter.py` expects `niftybot_stage2.scanner.Scanner`, while the project uses a
root-level script-based collector. The actual collector class/functions/state schema must
be inspected before adding a source adapter or changing the WebSocket callbacks.

## Next validation

1. Add the two new files to the local project.
2. Run `python -m pytest -q tests/test_paper_runtime.py`.
3. Run the complete `python -m pytest -q` suite.
4. Inspect and reconcile the real collector interfaces with the expected runtime call.
5. Only then wire a worker to produce `MarketSnapshot` objects and enable paper cycles.

All order placement remains disabled. No live funds or orders are used.
