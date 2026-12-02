# Project Progress Report — 2 December 2026

## Executive summary

The long-term goal is an actual algorithmic trading system with broker order execution.
The project is currently in its read-only market-data and paper-trading phase: its Stage
1–4.5 foundation carries market data through the collector, signal engine, and paper
runtime, and Stage 5's recorder, dataset validation, merge tooling, and offline backtester
are implemented. Live order execution is not implemented or ready. The main current gap
is **evidence**: there is only one collected session, and that session has substantial
feed interruptions. No historical performance conclusion can be drawn yet.

The latest recorded full test run was **192 passed**. A short, authorized read-only market
smoke exercised the integration; it did not open a simulated trade because the estimated
one-lot debit exceeded the ₹10,000 paper capital. No live-order execution is implemented
or enabled.

## Milestone status

| Area | Status | What this means |
|---|---|---|
| Stages 1–4.5 | Complete | Paper-only configuration, collector, signal/risk engine, simulated execution, feed health, and runtime integration are implemented. |
| Stage 5 tooling | Implemented | Snapshot recorder, quality-aware merge, and isolated chronological backtester are available. |
| Stage 5 data | Incomplete | One session is recorded; outages and limited session count make it insufficient for evaluation. |
| Stage 6 dashboard | Partial | Read-only collection status and log display support exist; Telegram and broader dashboard work remain. |
| Stage 7 | Not started | A separate evidence-gated live-execution design, broker integration, operational controls, and regulatory review are required to reach the long-term goal. Live execution is not implemented or ready. |

These milestones differ in size, so a single percentage would be misleading. The core
paper runtime is built; multi-session data collection and strategy evaluation are the
largest remaining work.

## Current collected data

The preserved merged file is
`data/stage5_collection_20261202/snapshots_20261202_merged.jsonl`.

- **13,621 snapshots** from one trading session; merged file size **122,048,603 bytes**.
- **12,111 connected** and **1,510 disconnected** snapshots (about 11.1% disconnected).
- **13,616** snapshots contained option quotes with two-sided bid and ask.
- Quality audit: 7 timestamp gaps exceeded 2 seconds; the largest was **817.72 seconds**.
- Longest recorded disconnected interval: **2,864.9 seconds** (about 47 minutes 45 seconds).
- **705** connected option quote observations were older than the 10-second freshness limit.
- Original run files and isolated databases are preserved. The merged file duplicates the
  source JSONL bytes on disk; the logical dataset is still 122,048,603 bytes.

This dataset is useful for validating the collection and quality-reporting pipeline. It
is **not** sufficient as a standalone out-of-sample evaluation set.

## Work still required

### 1. Build a usable historical dataset

Choose between continuing forward collection and importing licensed historical data.
Ten additional sessions would make eleven in total, enough for an initial pipeline and
small holdout exercise, but still limited. The working research target is **20–30 clean
sessions**, with **5–10 later sessions held out**. These are planning targets, not a
statistical guarantee; data quality and market-condition variety matter more than raw
session count.

NSE's historical order/trade files appear technically capable of supporting quote
reconstruction, but an importer has not been built. The next safe step for that route is
to obtain an authorized one-day sample containing F&O order and trade events plus index
data, validate its layout and rights, then prototype the order-book replay. NSE documents
fixed-width timestamped order/trade records and separate index data in its [official
specification](https://nsearchives.nseindia.com/web/mediaattachment/2026-05/NSE_Hist_Order_Trade_Data_1.18_20260518122214.pdf).

### 2. Audit each new session

Use fresh, isolated database and JSONL paths for every session. After stopping collection,
review connected time, timestamp gaps, quote freshness, spot/futures coverage, and option
quote coverage before adding that session to a merged dataset. Keep each source file
unchanged and record its hash.

### 3. Run a date-based evaluation

Only after there are multiple adequately covered sessions, select a chronological split
with later sessions reserved for out-of-sample evaluation. Keep the strategy fixed for the
first run. Interpret charges and slippage cautiously: the current historical fee settings
are model assumptions, not reconstructed contract-note costs. Report unresolved positions
and no-trade sessions as they occur.

### 4. Complete remaining product work

Stage 6 still needs a decision on Telegram alerts and any broader dashboard scope. Keep
those tasks separate from evidence collection so they do not delay getting a clean dataset.

### 5. Reach the actual end goal

After adequate data and paper evidence, define and complete a separate live-execution
stage: broker order integration, order/position reconciliation, duplicate-order protection,
failure recovery, operator controls, monitoring, and applicable legal/regulatory review.
This work has not started and must not be treated as available or ready in the current
system.

## Known limitations

- Strategy profitability and robustness have not been established.
- The live feed smoke was brief and made no paper entry; it does not establish long-run
  reliability or real-market fill behavior.
- News risk remains `unknown`; historical news is not included.
- Some strategy inputs and thresholds remain provisional, and historical charges/slippage
  need period-appropriate validation.
- Existing production databases have not been used for collection or backtesting.

## Immediate next step

For the historical-data route, acquire one authorized NSE sample day and place the files
in a separate review directory. Inspect the sample and confirm completeness before writing
an importer or purchasing a larger date range. For the forward-data route, continue on a
later trading session using the isolated per-session setup in
[`STAGE5_BACKTEST.md`](STAGE5_BACKTEST.md).
