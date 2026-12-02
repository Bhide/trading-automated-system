# NIFTY Options Bot — Project Status

Last updated: 26 November 2026

## Environment and safety decisions

- Developer environment: macOS, Python 3.11.3, project currently located at:
  `/Users/admin/Documents/Kite Zerodha automation/nifty_options_bot_stage1 2`
- Broker/data provider: Zerodha Kite Connect.
- Execution mode: **read-only market data + paper trading only**.
- Real-money order placement is not implemented or permitted in these stages.
- Never put API key, API secret, request token, or access token in chat, source control,
  screenshots, logs, or this status file.
- NIFTY option lot size and tick size must come from the current Kite instrument master;
  do not hardcode an assumed lot size.

## Stage history

| Stage | Work | Status |
|---|---|---|
| 1 | Architecture, Python setup, `.env`, SQLite base, token helper, paper-only guard | Completed; user previously reported startup and 12 tests passing |
| 2 | Read-only NIFTY spot/future/option scanner, WebSocket ticks, OI/PCR/IV, indicators, SQLite | Package delivered as `nifty_options_bot_stage2_readonly_scanner.zip`; local Kite profile/WebSocket test still needs user-side verification |
| 3 | Rule-based signal and risk engine, Stage 2 adapter, unit tests | Package delivered as `nifty_options_bot_stage3_signal_risk.zip`; 12 local build-environment tests pass; demo uses synthetic data |
| 4 | Paper fills, exits, costs/slippage, persistent daily risk state, trade journal | Not started |
| 5 | Historical backtest, out-of-sample validation, realistic cost model | Not started |
| 6 | Telegram alerts and dashboard | Not started |
| 7 | Separate live-execution/regulatory review only after adequate paper evidence | Not started; not enabled by default |

## Risk limits — fixed starting baseline

- Paper capital: ₹10,000
- Maximum estimated risk per trade: ₹250
- Maximum daily realised loss: ₹500
- Maximum entries per day: 2
- Maximum simultaneous positions: 1
- One complete exchange lot per entry; no fractional lot sizing
- No averaging down or adding to an open position
- No expiry-day entries initially
- No overnight positions; Stage 4 must implement and test a forced square-off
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

## Immediate validation sequence

1. Install Stage 2 overlay and run `python -m niftybot_stage2 --test-connection`.
2. Run `python -m niftybot_stage2` during market hours; verify spot/future WebSocket ticks,
   expiry/ATM resolution, option quote depth and SQLite writes. No order is sent.
3. Merge Stage 3 overlay; run `python -m pytest -q tests` and `python -m niftybot_stage3`.
4. Only after Stage 2 data is verified should Stage 4 wire signal evaluations into the
   persistent paper simulator.

## Known limitations

- Stage 2 OI change is measured from the first observed session baseline, not guaranteed to be
  previous-day exchange OI change.
- Stage 2 PCR is limited to the selected ATM-centred strikes, not the complete chain.
- Stage 2 IV is a Black–Scholes estimate, not exchange-published IV.
- Global markets/news are not yet connected; news risk defaults to `unknown`.
- Stage 3 has not been evaluated against real market data and no profitability claim is made.
