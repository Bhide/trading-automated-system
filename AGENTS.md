# AGENTS.md --- NIFTY Options Bot

## Mission

Continue development of the existing local Python project:

`/Users/admin/Documents/Kite Zerodha automation/nifty_options_bot_stage1 2`

The current objective is to complete the Stage 4.5 paper-runtime
integration with the existing Stage 2 market-data collector, then verify
the integrated system safely.

Work directly in this repository. Inspect the actual source before
editing. Do not rely on assumptions from prior summaries when the
current source can be checked.

## Absolute safety rules

1.  **PAPER ONLY --- NO LIVE ORDERS.**
2.  Never call or add code paths that submit, modify, cancel, or
    otherwise place live Kite orders. Do not use `kite.place_order`,
    `kite.modify_order`, `kite.cancel_order`, or equivalent live-order
    APIs.
3.  The Kite integration is read-only market data only. All simulated
    trades must go through the existing Stage 4 `PaperEngine` and Stage
    4.5 `PaperRuntime`.
4.  Never enable live execution, add a live-trading switch, or suggest
    that live trading is ready.
5.  Never overwrite, delete, print, expose, or modify `.env`,
    `.secrets`, access tokens, API credentials, or other secrets.
6.  Never overwrite, delete, migrate, reset, or casually inspect/modify
    existing SQLite databases or backups. In particular, preserve:
    -   `data/nifty_bot.sqlite3`
    -   all existing database backups
    -   any existing paper database if one appears
7.  Do not run the market-data collector as part of implementation or
    testing. Its startup currently initializes
    `data/paper_trading.sqlite3`; do not trigger this implicitly.
8.  Do not change completed earlier stages unless a specific integration
    defect requires it. Keep changes narrow and explain each necessary
    change.
9.  Do not make network calls, authenticate to Kite, or access external
    services during tests unless the user explicitly authorizes a
    separate read-only test.
10. Never claim that a test proves profitability, live readiness, or
    correctness of real-market execution.

## Existing project facts

-   Python 3.11.3; pytest is used.
-   Project uses a virtual environment at `.venv`.
-   Run tests from the project root: `python -m pytest -q`
-   Last user-reported baseline: **153 tests passed**. Re-run the suite
    before changes and record the actual current result; do not assume
    the old baseline still holds.
-   Existing project packages:
    -   `niftybot_stage3/`
    -   `niftybot_stage4/`
    -   `src/niftybot/`
    -   `scripts/market_data_collector.py`
    -   `tests/`
-   Existing Stage 3 files:
    -   `niftybot_stage3/models.py`
    -   `niftybot_stage3/engine.py`
    -   `niftybot_stage3/stage2_adapter.py`
-   Existing Stage 4 files include:
    -   `niftybot_stage4/paper_engine.py`
    -   `niftybot_stage4/paper_runtime.py`
    -   `niftybot_stage4/database.py`
    -   `niftybot_stage4/market_state.py`
    -   `niftybot_stage4/candles.py`
    -   `niftybot_stage4/live_candles.py`
    -   `niftybot_stage4/historical_data.py`
    -   `niftybot_stage4/subscriptions.py`
    -   `niftybot_stage4/charges.py`

## Trading and risk constraints

Preserve these paper-trading limits unless the user explicitly changes
them:

-   Initial paper capital: ₹10,000.
-   Maximum estimated risk per trade: ₹250.
-   Maximum realised daily loss: ₹500.
-   Maximum 2 entries per day.
-   Maximum 1 open position.
-   One whole lot only initially; no fractional lots.
-   No averaging down or adding to an existing position.
-   No overnight positions.
-   Do not open new positions on expiry day.
-   Entry window and square-off rules must remain as implemented in the
    existing Stage 3/Stage 4 code; inspect source before changing them.
-   Simulate bid/ask fills, slippage, brokerage, statutory charges, and
    audit/recovery using the existing paper engine. Never invent fills
    from LTP when depth is unavailable.

Do not relax a risk check to make a test pass. If a rule is ambiguous,
fail closed and ask the user.

## Known architecture

Intended data flow:

KiteTicker read-only market data → existing
`scripts/market_data_collector.py` → `MarketState`, token metadata,
active subscription state, completed spot candles → a new narrow adapter
(planned: `niftybot_stage4/collector_adapter.py`) → Stage 3
`MarketSnapshot` and `OptionQuote` → Stage 3 pure `evaluate()` → Stage
4.5 `PaperRuntime` → Stage 4 `PaperEngine` and the separate paper
database.

Do not put signal evaluation, paper-engine calls, or database
transactions inside the KiteTicker `on_ticks` callback. Use a separate
controlled worker thread with clear shutdown handling.

Keep the existing `niftybot_stage3/stage2_adapter.py` unchanged unless
source inspection proves a change is essential. The actual collector is
a script, not necessarily the `Scanner` object expected by that adapter.

## Confirmed Stage 3 model and engine contracts

`niftybot_stage3/models.py` defines immutable dataclasses:

-   `OptionQuote`: `instrument_token`, `symbol`, `strike`,
    `option_type`, `expiry`, `last_price`, `bid`, `ask`, `volume`, `oi`,
    `oi_change`, `estimated_iv`, `lot_size`, `tick_size`, `age_seconds`.
-   `MarketSnapshot`: `as_of`, `session_date`, `spot_price`,
    `spot_age_seconds`, `future_price`, `future_age_seconds`,
    `future_vwap`, `ema9`, `ema21`, `rsi14`, `atr14`,
    `opening_range_high`, `opening_range_low`, `local_pcr`,
    `option_quotes`, `news_risk`.
-   `RiskState`: `session_date`, `realized_daily_pnl`, `entries_today`,
    `open_positions`, `available_capital`, `open_position_symbols`.
-   `EngineConfig` defaults include capital ₹10,000, max risk ₹250, max
    daily loss ₹500, 2 trades/day, 1 open position, max tick age 10
    seconds, max spread 5%, min volume 5 lots, min OI 20 lots, strike
    step ₹50, stop loss 25%, estimated round-trip cost buffer 1%, entry
    window 09:30--14:45 IST, minimum score 3/4, and full score when news
    risk is elevated.
-   `Decision` includes status, direction, score, selected contract
    fields, reference entry, indicative stop, estimated debit/loss,
    reasons, warnings.

`niftybot_stage3/engine.py` exposes pure
`evaluate(snapshot, state, cfg=EngineConfig())`. It does not place
orders or persist trades. It validates timestamp/session, entry window,
risk limits, market freshness, indicators, news risk, option liquidity,
one-lot affordability and max loss. It returns
`PAPER_READY_NOT_EXECUTED` only when all checks pass.

News risk values are `normal`, `elevated`, `severe`, `unknown`. Until a
trustworthy news-risk provider is deliberately designed and approved,
set `unknown`; do not falsely label the market `normal`. Unknown
currently produces a warning rather than an automatic block; preserve
that documented engine behavior unless the user changes the rule.

## Confirmed Stage 4 components

-   `MarketState` stores latest ticks by token with thread-safe
    update/get/snapshot operations and deep copies.
-   `LiveCandleBuilder` creates one-minute spot candles using local IST
    receipt time. It emits a completed candle only when a later-minute
    tick arrives; it does not fabricate missing candles.
-   `candles.py` defines `Candle`, `IndicatorSnapshot`, and
    `calculate_indicators(candles, session_date)`. Use completed
    historical-plus-live candles. Do not fabricate missing candles or
    indicators. Opening-range values remain unavailable until the
    required actual opening-range candles exist.
-   `historical_data.py` fetches completed one-minute candles from Kite
    historical data and validates IST timestamps.
-   `PaperDatabase` creates/initializes its database in its constructor.
    Do not instantiate it during unit tests or integration planning
    unless a test uses an isolated temporary path.
-   The existing collector's `main()` creates `PaperDatabase` at
    `data/paper_trading.sqlite3`; do not run `main()` as a test.
-   `PaperEngine` simulates entries and exits with bid/ask, slippage,
    and charges. It does not use Kite order APIs.
-   `PaperRuntime` coordinates snapshot evaluation, risk state,
    open-position management, freshness checks, and paper-engine calls.
    An open position is managed before considering a new entry. A
    disconnected feed must not cause a synthetic exit. Do not bypass its
    checks.

## Confirmed collector behavior and source details

The collector is `scripts/market_data_collector.py`.

-   It imports `MarketState`, `PaperDatabase`, `retain_held_option`,
    `LiveCandleBuilder`, and `fetch_completed_candles`.
-   `SPOT_TOKEN = 256265`.
-   It maintains `token_map`, `token_map_lock`, `subscription_state`,
    `market_state`, `candle_history`, and `candle_history_lock`.
-   `instrument_details(instrument)` returns: `exchange`,
    `tradingsymbol`, `name`, `segment`, `instrument_type`, `expiry`
    (date or None), `strike` (float or None), `lot_size`, `tick_size`.
    The token is the key in `token_map`; it is not included in this
    metadata dictionary.
-   `token_map` contains option and future metadata; the spot entry
    contains exchange `NSE` and tradingsymbol `NIFTY 50`.
-   `subscription_state["option_tokens"]` is the active option token
    set. Use this set to determine which option quotes are currently
    eligible; do not treat all old `MarketState` entries as active
    subscriptions.
-   The collector dynamically refreshes options around ATM. It registers
    new metadata before subscribing, rolls back additions on
    subscription failure, removes old metadata after successful
    unsubscribe, and retains an open paper position's option contract.
-   `on_ticks` stores tick data in `MarketState` and appends completed
    spot candles under `candle_history_lock`. Do not add signal
    processing or database transactions to this callback.
-   Each tick item contains: `kind`, `received_at` (UTC ISO string),
    `exchange_timestamp`, `last_trade_time`, `instrument_token`,
    `exchange`, `tradingsymbol`, `mode`, `last_price`,
    `last_traded_quantity`, `average_traded_price`, `volume_traded`,
    `total_buy_quantity`, `total_sell_quantity`, `open_interest`,
    `oi_day_high`, `oi_day_low`, `ohlc_json`, `depth_json`, `raw_json`.
-   `timestamp_value()` converts datetimes to ISO strings and returns
    `None` for missing timestamps. Parse strings defensively and require
    timezone-aware timestamps.
-   Option depth is serialized JSON. Extract the best bid from the first
    valid buy level and best ask from the first valid sell level only
    after validating the actual Kite depth shape. Missing/invalid
    two-sided depth means the option is ineligible. Never substitute
    LTP.
-   Futures `average_traded_price` may be used only as a clearly
    documented average-price proxy for `future_vwap`, if positive and
    valid. Do not call it a separately verified VWAP.
-   `oi_change` and `estimated_iv` are not currently in the stored tick
    structure; use `None`, do not fabricate.
-   Option `volume` maps to `volume_traded`; OI maps to `open_interest`.
-   Quote age should be based on `received_at` (local receipt time
    represented as UTC ISO), not blindly on exchange timestamps.
    Validate future timestamps and clock skew.
-   Spot/future freshness must be checked independently; no substitution
    of spot for future.
-   `subscription_health` is tracked by the collector and should be
    considered before allowing new entries.

## Feed connection health

The current collector callbacks log `on_connect`, `on_error`,
`on_close`, `on_reconnect`, and `on_noreconnect`, but no explicit
connection boolean has been confirmed.

Implement an explicit, thread-safe connection state: - Set connected
only after `on_connect` has successfully subscribed and set modes. -
Mark disconnected/unhealthy on close, reconnect attempt, exhausted
reconnect, and connection errors where appropriate. - If subscription or
mode setup fails, do not mark connected. - Also use `last_tick_received`
monotonic time for feed staleness. - Consider subscription health and
active token availability. - Fail closed for new entries if
disconnected, stale, or subscription state is unhealthy. - Do not
synthesize a price or exit on disconnect. Existing open positions remain
unresolved until valid quotes return or the user intervenes under the
established recovery policy.

## Worker and threading requirements

-   Use a separate runtime worker, not `on_ticks`, with a controlled
    polling interval and `threading.Event` for shutdown.
-   Avoid busy loops.
-   Snapshot reads must be coherent. Use existing locks consistently. If
    a coherent multi-token snapshot cannot be guaranteed, design a
    minimal locking/copy strategy and document it.
-   Do not hold collector locks while invoking `PaperRuntime` or
    database operations.
-   Do not mutate `MarketState` internal dictionaries directly.
-   Catch and log worker exceptions without silently continuing with
    corrupted state. Repeated failures should fail closed and be
    visible.
-   Ensure clean shutdown: signal worker, join with bounded timeout, log
    if still alive, then close resources in safe order.
-   Do not create multiple runtime workers on reconnect.
-   Avoid duplicate entries caused by rapid repeated processing of the
    same snapshot. Respect PaperRuntime/DB safeguards and use a
    controlled cycle.
-   Worker must not open new entries when feed health is false. Existing
    open-position management follows PaperRuntime's own explicit
    disconnect policy.

## Data adapter validation requirements

-   Build `MarketSnapshot` using actual active data and existing Stage 3
    types.
-   Use `calculate_indicators()` on a copied list of completed candles
    for the current session.
-   If no valid indicator snapshot exists, pass unavailable fields as
    `None`; let Stage 3 block/no-signal rather than inventing values.
-   Confirm indicator `as_of` and `MarketSnapshot.as_of` are aware IST
    datetimes. Do not silently convert naive or malformed timestamps.
-   `MarketSnapshot.as_of` should represent a current, valid market
    snapshot time; do not use an old last-candle timestamp as if it were
    the current tick time.
-   Parse tick receipt timestamps and calculate nonnegative ages.
-   Validate numeric fields for finite positive values where required.
-   Validate token/metadata consistency and active option subscriptions.
-   Decode depth JSON defensively. Validate price levels are positive
    and ordered/usable; reject malformed depth.
-   Option `expiry` must be a `date`, `option_type` must be `CE` or
    `PE`, and contract metadata must match the token.
-   PCR may be calculated only from valid active option OI grouped by
    strike/type, with a clearly defined strike window and safe
    zero-denominator behavior. If data is insufficient, use `None`.
-   Do not invent volume, OI, IV, OI change, VWAP, candle values, or
    news data.
-   Preserve the distinction between missing data and a real zero.

## Testing requirements

1.  Before editing, run and record:
    -   `python --version`
    -   `python -m pytest -q`
2.  Use the project's virtual environment where appropriate. Confirm the
    active interpreter is the intended `.venv` Python.
3.  Add focused unit tests for the adapter and worker using synthetic
    in-memory ticks and temporary paths only.
4.  Tests must not load `.env`, read `.secrets`, authenticate with Kite,
    connect to the network, start the real collector, or initialize a
    persistent project database.
5.  Use fake KiteTicker/WebSocket objects for callback tests.
6.  Use `tmp_path` for any database tests; never point tests at
    `data/nifty_bot.sqlite3` or `data/paper_trading.sqlite3`.
7.  Test at least:
    -   valid snapshot construction;
    -   missing/malformed depth;
    -   stale/future receipt timestamps;
    -   missing or stale spot/futures ticks;
    -   invalid or missing indicators/opening range;
    -   active subscription filtering;
    -   ATM refresh preserving held contract;
    -   disconnected feed and reconnect behavior;
    -   subscription-health failure;
    -   worker shutdown and exception handling;
    -   no duplicate paper entries;
    -   PaperRuntime integration with fake or temporary database/engine.
8.  Run targeted tests after each change, then the full suite:
    `python -m pytest -q`
9.  Report exact test counts and failures. Never report success if the
    command did not complete successfully.
10. Do not weaken or delete existing tests to obtain a green suite.

## Change-management workflow

1.  Inspect `git status` (if Git is initialized) and the project tree.
    Do not discard user changes.
2.  Read the actual relevant source files before editing.
3.  Create a backup or use a Git branch/commit before broad changes. Do
    not overwrite user files or uncommitted work.
4.  Make small, reviewable changes. Prefer a new adapter module and
    narrow collector integration over a wholesale collector rewrite.
5.  Do not reformat unrelated code.
6.  After changes, inspect the diff and check for accidental secrets or
    database changes. Never print secret contents.
7.  Run targeted tests and then all tests.
8.  Do not run the collector. Provide the user with exact manual steps
    for any separately authorized smoke test.
9.  Summarize changed files, design decisions, test results, known
    limitations, and any action requiring user approval.

## Current task sequence

1.  Reinspect the repository and confirm current baseline.
2.  Inspect `paper_runtime.py` constructor/configuration and
    `process_snapshot()` signatures, plus the collector's `main()`
    startup and writer-thread lifecycle.
3.  Implement and test `collector_adapter.py`.
4.  Implement the independent runtime worker and explicit feed-health
    state.
5.  Integrate worker lifecycle into collector startup/shutdown without
    changing its existing market-data callback behavior beyond minimal
    state updates.
6.  Add integration tests with fakes and temporary databases.
7.  Run full tests and review the final diff.
8.  Stop before running the collector or creating/initializing the real
    paper database. Ask the user before any such action.

## Communication style

-   Work autonomously on code inspection, implementation, and tests
    within the approved paper-only scope.
-   Do not ask the user to copy and paste routine source snippets or
    terminal outputs if the local repository is accessible.
-   If blocked, explain the exact missing permission, file, or decision;
    ask only the one necessary question.
-   Do not claim access to the user's Mac unless the selected
    tool/workflow actually provides it.
-   Do not make financial recommendations or claim the strategy is
    profitable.
