# NIFTY Options Bot — Stage 3: rule-based signal and risk engine

Stage 3 adds a **pure, deterministic evaluation engine**. It consumes a market snapshot
assembled from Stage 2 and current session/risk state, then returns either `NO_SIGNAL`,
`BLOCKED`, or `PAPER_READY_NOT_EXECUTED`. It does not send orders, simulate fills, or mutate
SQLite state. There is no Kite client dependency in Stage 3.

## Install

Merge the `niftybot_stage3` folder into the root of the existing project:

`/Users/admin/Documents/Kite Zerodha automation/nifty_options_bot_stage1 2`

Do not overwrite `.env`, `.secrets`, Stage 1, or Stage 2 files.

From Terminal:

```bash
cd "/Users/admin/Documents/Kite Zerodha automation/nifty_options_bot_stage1 2"
source .venv/bin/activate
python -m pytest -q tests
python -m niftybot_stage3
```

`python -m niftybot_stage3` runs a fully synthetic demonstration snapshot for 26 Nov 2026.
It does not connect to Zerodha and does not represent a current market quote.

## Initial strategy rules (research baseline, not proven)

- Entries only 09:30–14:45 IST; no same-day-expiry contracts.
- CALL trend: spot > EMA9 > EMA21. PUT trend: spot < EMA9 < EMA21.
- Four confirmations: aligned EMA trend (mandatory), futures on the corresponding side of
  futures VWAP, RSI in the directional zone, and a spot break beyond the 09:15–09:30 range.
- Three of four confirmations required. During elevated news risk all four are required.
  Severe news risk blocks new candidates. Unknown news state adds a warning only. News does
  not create a direction or score points.
- PCR extremes are surfaced as warnings only. OI change, IV, and PCR are recorded/contextual;
  they are not interpreted as direct bullish/bearish signals without validated rules.
- Select a fresh, liquid, two-sided option within one configured strike step of spot.
  The engine prefers the closest strike, then narrower spread, then higher OI.
- Initial liquidity gates: at least 5 lots' traded volume and 20 lots' open interest;
  maximum spread 5% of midpoint. These are tunable research parameters, not validated levels.

## Risk framework enforced by this stage

| Control | Default |
|---|---:|
| Paper capital | ₹10,000 |
| Max estimated risk per trade | ₹250 |
| Max daily realised loss | ₹500 |
| Entries per day | 2 |
| Concurrent positions | 1 |
| Contract quantity | One complete exchange lot only |
| Averaging/add-on | Disabled |
| Expiry-day entries | Disabled |
| Overnight entries | No; entry cutoff 14:45; Stage 4 will define forced square-off |
| Stop reference | 25% below ask, snapped down to contract tick size |

Risk and affordability use the *current instrument master's* `lot_size` and `tick_size`.
A one-lot premium debit plus buffer must fit available paper capital. Estimated stop-loss risk
plus a configurable **1% provisional round-trip cost/slippage buffer** must fit ₹250 and must
not push the day's worst-case result below -₹500. There is no fractional-lot fallback.

The 1% buffer is only a conservative placeholder, not a current statutory charge calculation.
Stage 5 must replace it with verified brokerage, exchange transaction charges, GST, STT,
SEBI charges, stamp duty and realistic spread/slippage assumptions before backtest conclusions.

## Integration with the Stage 2 scanner

A read-only adapter is included at `niftybot_stage3.stage2_adapter.snapshot_from_stage2`.
After a Stage 2 `Scanner` has completed `prepare()` and begun receiving ticks, it can assemble
one snapshot without making another API request:

```python
from datetime import date
from niftybot_stage3.engine import evaluate
from niftybot_stage3.models import RiskState
from niftybot_stage3.stage2_adapter import snapshot_from_stage2

# `scanner` is the prepared/running niftybot_stage2.scanner.Scanner instance.
market = snapshot_from_stage2(scanner, news_risk="unknown")
state = RiskState(session_date=market.session_date, available_capital=10_000)
decision = evaluate(market, state)
print(decision.to_dict())
```

This is a diagnostic example only. Stage 4 will replace the temporary in-memory risk state
with persistent SQLite state and deterministic paper fills. Never connect this decision result
to an order endpoint.

Stage 2 already resolves current instrument-master rows and stores quote data. The adapter
builds a `MarketSnapshot` using fresh spot/futures/option values and warm indicators.
For every selected option, populate `OptionQuote` with:

- `instrument_token`, `tradingsymbol`, `strike`, `instrument_type`, `expiry`
- `last_price`, best `bid`, best `ask`, `volume_traded`, `oi`
- `oi_change` (label it as change since the Stage 2 daily baseline)
- `estimated_iv`, instrument-master `lot_size`, `tick_size`, and WebSocket age seconds

For the risk state, load the session's realised paper P&L, number of entries, open positions,
available paper capital and active symbols from persistent storage. Stage 4 will implement that
persistence and the simulator. Until then, do not wire a `PAPER_READY_NOT_EXECUTED` result to
any order endpoint.

## Tests and limitations

The tests cover fresh/stale data, expiry-day exclusion, news-risk gating, trade-count/position
limits, daily-loss guard, per-trade risk, one-lot quantity and entry cutoff. The demo uses
fictional data. This stage has not been tested against the user's live Kite market stream, and
no profitability claim is made.

Next stage: Stage 4 paper-trading simulator with deterministic bid/ask fills, explicit fees and
slippage, stop/target and forced square-off handling, persistent daily risk state and trade audit.
