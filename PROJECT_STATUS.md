# NIFTY Options Bot — Project Status

Last updated: 2 December 2026

## Environment and safety decisions

- Developer environment: macOS, Python 3.11.3, project currently located at:
  `/Users/admin/Documents/Kite Zerodha automation/nifty_options_bot_stage1 2`
- Broker/data provider: Zerodha Kite Connect.
- Long-term objective: an algorithmic trading system with broker order execution, reached
  only after the required data, paper-evidence, operational, and regulatory gates.
- Execution mode: **read-only market data + paper trading only**.
- Real-money order placement is not implemented or permitted in these stages.
- Never put API key, API secret, request token, or access token in chat, source control,
  screenshots, logs, or this status file.
- NIFTY option lot size and tick size must come from the current Kite instrument master;
  do not hardcode an assumed lot size.

## Stage history

| Stage | Work | Status |
|---|---|---|
| 1 | Architecture, Python setup, `.env`, SQLite base, token helper, paper-only guard | Complete |
| 2 | Read-only NIFTY spot/future/options collector, WebSocket ticks, candles and market-data SQLite | Implemented; verified in a short authorized read-only feed smoke |
| 3 | Rule-based signal and risk engine | Implemented; evaluated live snapshots during the smoke, with no actionable entry in that interval |
| 4 | Paper fills, exits, costs/slippage, persistent daily risk state, trade journal | Implemented and covered by unit/integration tests |
| 4.5 | Collector adapter, explicit feed health, worker lifecycle and PaperRuntime integration | Complete; latest full suite has 192 passing tests and a 30-second authorized feed/runtime smoke completed |
| 5 | Historical backtest and out-of-sample evaluation | Backtester, recorder, market-close stop, run-file logging and quality-reporting merge CLI implemented; multi-session data collection remains; no performance result yet |
| 6 | Telegram alerts and dashboard | Read-only Stage 5 collection card and external-recorder detection added; Telegram alerts and broader dashboard work remain |
| 7 | Separate live-execution/regulatory review only after adequate paper evidence | Not started; live execution is not implemented or enabled |

## Risk limits — fixed starting baseline

- Paper capital: ₹10,000
- Maximum estimated risk per trade: ₹250
- Maximum daily realised loss: ₹500
- Maximum entries per day: 2
- Maximum simultaneous positions: 1
- One complete exchange lot per entry; no fractional lot sizing
- No averaging down or adding to an open position
- No expiry-day entries initially
- No overnight positions; runtime blocks unresolved prior-session positions and uses the existing paper square-off behavior
- Stale spot, futures or option quotes must fail closed

## Stage 3 research baseline (not validated)

- Entry window: 09:30–14:45 IST
- CALL: spot > EMA9 > EMA21, plus futures above futures VWAP, RSI in (50,70],
  and/or opening-range high break; three of four confirmations required, EMA trend mandatory
- PUT: inverse trend/VWAP/RSI/opening-range conditions
- Elevated news risk requires all four technical confirmations; severe news risk blocks;
  unknown news state adds a warning and does not generate direction
- PCR extremes are warnings only; OI change, IV and PCR are context pending validation
- Option freshness: max 10 seconds; spread max 5%; liquidity defaults 5 lots volume and
  20 lots OI; one strike step around spot
- Indicative stop: 25% below ask, rounded down to exchange tick size
- Provisional cost/slippage buffer: 1% of premium notional; must be replaced in Stage 5 with
  verified current charges and empirical slippage

## Latest verification

- Latest full suite: `.venv/bin/python -m pytest -q` — **192 passed**.
- Stage 5 collection was stopped cleanly at 15:28 IST on 2 December 2026. Four stopped runs were consolidated into `data/stage5_collection_20261202/snapshots_20261202_merged.jsonl`: 13,621 snapshots across one session (12,111 connected, 1,510 disconnected), 13,616 snapshots with two-sided option quotes; 122,048,603 bytes; SHA-256 `3566321abccacc0df80fac73c32775948bf3159bef0add5a3b5dcaa5b7d27c46`. Audit found 7 timestamp gaps over 2 seconds (largest 817.72 seconds), a longest disconnected interval of 2,864.9 seconds, and 705 connected option quotes older than 10 seconds. Source runs and isolated databases are preserved; this session is not a suitable standalone OOS dataset.
- Authorized read-only Kite smoke: 30 seconds; 1,305 market ticks, one successful subscription setup, and 29 paper-runtime audit events.
- During that interval, Stage 3/runtime blocked entries because estimated one-lot premium debit was about ₹12.9k–₹13.1k against ₹10,000 paper capital. No simulated position was opened.
- Both smoke databases were temporary and removed after shutdown. The collector and real project databases were not used outside those temporary paths.
- No live-order calls were made. This smoke verifies a short data/runtime path only; it does not validate strategy profitability, long-run reliability, or real-market fills.

## Next stage

Stage 5 is underway: collect versioned forward snapshots over additional sessions, then consolidate and quality-check the data before a strict date-based out-of-sample split. The 2 December run has stopped. For each later session, use fresh JSONL and isolated database paths as shown in `docs/STAGE5_BACKTEST.md`; do not reuse the production databases.

## Known limitations

- Stage 2 OI change is measured from the first observed session baseline, not guaranteed to be
  previous-day exchange OI change.
- Stage 2 PCR is limited to the selected ATM-centred strikes, not the complete chain.
- Stage 2 IV is a Black–Scholes estimate, not exchange-published IV.
- Global markets/news are not yet connected; news risk defaults to `unknown`.
- The short live smoke did not produce an actionable/affordable paper entry. No profitability claim is made, and the strategy remains unvalidated.
