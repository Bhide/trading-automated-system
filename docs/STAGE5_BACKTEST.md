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

## Collecting snapshots going forward

The collector has an opt-in Stage 5 recorder on the runtime worker. Set
`NIFTYBOT_STAGE5_SNAPSHOT_FILE` to a new JSONL output path before starting the collector.
The recorder creates the file exclusively and refuses to overwrite an existing file;
use a distinct file for each collection run. It records the same validated Stage 3
snapshot passed to `PaperRuntime`, plus that cycle's feed-health boolean, then flushes
each row. Recording is disabled when the variable is unset. A clock correction that
makes timestamps duplicate or move backward fails the worker closed rather than
silently writing an invalid chronological dataset.

For persistent run logs, set `NIFTYBOT_COLLECTOR_LOG_FILE` to a new file in the same
collection directory. The collector writes detailed logs there with exclusive-create
semantics and rate-limits repeated runtime-cycle messages to status changes and a
60-second heartbeat. Set the same variable when starting the dashboard to show the
collector log panel for that run.

Collection still requires the separately authorized collector startup and its existing
market-data and paper database initialization. Do not use the production database paths
for a collection run without first choosing isolated paths and authorizing that run.
Forward-collected snapshots are suitable only from the point collection starts; they do
not reconstruct earlier market conditions. Preserve each output unchanged and record
its collection dates and SHA-256 before evaluating it.

For each new trading session, use a new date directory and all-new file paths. For example,
from the project root in zsh (replace the date with the session date):

```zsh
RUN_DIR="data/stage5_collection_YYYYMMDD"
mkdir -p "$RUN_DIR"
export NIFTYBOT_MARKET_DB_FILE="$RUN_DIR/market_data.sqlite3"
export NIFTYBOT_PAPER_DB_FILE="$RUN_DIR/paper_trading.sqlite3"
export NIFTYBOT_STAGE5_SNAPSHOT_FILE="$RUN_DIR/snapshots_YYYYMMDD.jsonl"
export NIFTYBOT_COLLECTOR_LOG_FILE="$RUN_DIR/collector_YYYYMMDD.log"
.venv/bin/python scripts/market_data_collector.py
```

The collector stops at 15:45 IST by default. Stop it after market close if needed, then
confirm the process has exited before merging. Keep the per-session source files and
databases intact. The current 2 December 2026 file is one session with long feed outages;
collect additional sessions before choosing a train/test split. A merge report should be
reviewed for coverage and gaps before any backtest is run.

The local dashboard includes a read-only Stage 5 collection card. It discovers the
newest JSONL file under `data/stage5_collection_*` (or uses
`NIFTYBOT_STAGE5_SNAPSHOT_FILE` when configured for the dashboard process) and shows
write freshness, feed state, latest snapshot time, option quote count, and file size.
The card reads only the JSONL tail. The dashboard can display the separate collector log
file when `NIFTYBOT_COLLECTOR_LOG_FILE` is set. Its existing status endpoint also reads
the configured market-data database, so set `NIFTYBOT_MARKET_DB_FILE` to the isolated
collection database when viewing an active Stage 5 run.

The collector now schedules a graceful WebSocket shutdown at **15:45 IST** by default,
the current normal NSE equity-derivatives market close. Set
`NIFTYBOT_MARKET_CLOSE_TIME=HH:MM` before startup to override the time for a special
session. The timer closes the feed and then uses the normal worker/database shutdown
path, flushing the snapshot recorder. NSE specifies 15:30 IST for expiring index
derivatives contracts on expiry day; the default timer follows the normal session close.
Check the [current NSE schedule](https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf)
before using an override.

## Consolidate stopped collection runs

After all input files have stopped changing, combine runs in chronological order with:

```bash
python scripts/stage5_dataset.py \
  --output data/stage5_collection_YYYYMMDD/snapshots_merged.jsonl \
  data/stage5_collection_YYYYMMDD/snapshots_run1.jsonl \
  data/stage5_collection_YYYYMMDD/snapshots_run2.jsonl
```

The command refuses inputs modified in the last 30 seconds, validates every row and
strict timestamp ordering across files, verifies the sources did not change during the
merge, and publishes a new output without overwriting an existing file. It reports the
session dates, feed and quote coverage, timestamp gaps, disconnected intervals, stale
quote counts, byte size, and SHA-256. Keep the source files unchanged. A valid merged
file is still not enough for an out-of-sample test until it contains multiple sessions.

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
