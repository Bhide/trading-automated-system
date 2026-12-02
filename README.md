# NIFTY Options Bot — Stage 1 Foundation

**Current mode: PAPER ONLY.** This stage creates the project foundation, configuration,
SQLite audit store, entry-risk checks and a manual Kite session-token helper. It does not
connect to the live market, generate signals, simulate fills, or place broker orders.

## Design objective

- Capital preservation first; growth is secondary.
- Selective entries only; there is no daily trade quota. Zero trades is valid.
- NIFTY long-option buying only (CE/PE); no short options.
- Live execution is not implemented in this project.

## Risk defaults

| Setting | Default |
|---|---:|
| Paper capital | ₹10,000 |
| Maximum planned stop risk/trade | ₹250 |
| Maximum daily realised loss | ₹500 |
| Maximum entries/day | 2 |
| Concurrent positions | 1 |
| Averaging down | Disabled |
| Overnight positions | Disabled |
| Expiry-day entries | Disabled |
| Consecutive-loss lockout | 2 |
| Initial signal score | +6 CE / −6 PE (provisional; not calibrated) |

A stop order is not a guaranteed loss cap. Gaps, fast markets, illiquidity and simulated
fill assumptions can make realised loss exceed planned stop risk. Later paper stages must
model this explicitly.

## macOS setup

Use Python 3.11 or later (Python 3.11.3 is supported).

```bash
cd nifty_options_bot_stage1
python3 --version
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
pip install -e .
cp .env.example .env
chmod 600 .env
```

Initial safe checks:

```bash
python -m niftybot.app
pytest -q
```

Expected app message: paper-only configuration accepted and local SQLite database
initialised. No broker request is made by this command.

## Kite authentication setup (when ready for Stage 2)

1. Create a Kite Connect app in the Zerodha developer console and set its redirect URL.
2. Put the API key and API secret in the local `.env` file.
3. Run `python scripts/generate_access_token.py`.
4. Open the displayed Kite login URL in your browser and complete the normal manual login.
5. Copy the `request_token` from the registered redirect URL into the terminal prompt.
6. The helper exchanges it and stores the access token in `.secrets/access_token.json`
   with owner-only file permissions where supported.

Kite access tokens are short-lived and expire by the next day. Obtain a fresh token by
manual login each trading day. The helper deliberately does not automate login, browser
credentials, OTP or TOTP. The token helper does not fetch quotes or place orders.
You can defer creating Kite credentials until Stage 2.

## Stage map

| Stage | Deliverable | Status |
|---|---|---|
| 1 | Architecture, dependencies, configuration, secrets handling, SQLite, risk primitives, setup/tests | Complete |
| 2 | Read-only Kite NIFTY collector, WebSocket, candles and option-chain snapshots | Implemented |
| 3 | Rule-based CE/PE signal engine and risk filters | Implemented |
| 4 | Paper fills, positions, exits, costs and daily risk locks | Implemented |
| 4.5 | Collector adapter, feed health, worker lifecycle and PaperRuntime integration | Complete |
| 5 | Offline paper-runtime backtester and date-based out-of-sample split | Framework implemented; forward snapshot collection underway |
| 6 | Telegram alerts and local dashboard | Stage 5 collection status panel implemented; Telegram pending |
| 7 | Reassess current Zerodha/SEBI/exchange requirements; live readiness design only after evidence | Not authorised |

## Safety boundary

- `TRADING_MODE` must be `paper`; any other value is rejected.
- No live order-placement module or order API call exists in this stage.
- Never enable real orders to test a signal.
- Do not increase lot size, stop distance or risk budget to force a trade.
- Later entries must pass lot-size, planned-risk, capital-affordability and stale-data checks.
- If one lot cannot satisfy the constraints, the correct result is **no trade**.

## Current exclusions / known limitations

No historical performance or out-of-sample result exists yet. Telegram alerts and live
execution are not implemented. The Stage 5 collector remains read-only and sends all
simulated trades through the paper runtime and engine.
