# Architecture and source constraints

## Runtime topology

```text
Kite manual login (daily) -> local access token -> REST bootstrap/instrument master
 -> Kite WebSocket -> tick validation / 5-minute candle builder
 -> VWAP, EMA, RSI, ATR, opening range, option-chain and IV features
 -> rule-based CE/PE candidate evaluator -> risk gate
 -> PAPER execution only -> SQLite audit + Telegram + dashboard
```

The repository now includes the read-only feed, Stage 3 evaluator, Stage 4 paper engine,
Stage 4.5 runtime integration, an offline Stage 5 backtester, and a local dashboard status
view. See `PROJECT_STATUS.md` for current implementation progress and limitations.

## Data-source mapping

| Data | Primary source | Design notes |
|---|---|---|
| NIFTY 50 spot | Kite NSE index instrument | Resolve token from current instrument master; do not hard-code it |
| NIFTY futures | Kite NFO-FUT | Select active expiry dynamically; roll using current instrument master |
| NIFTY options | Kite NFO-OPT | Filter expiry/strike/type locally and construct chain from quotes |
| LTP, volume, OI, depth | Kite WebSocket / quote snapshots | Persist exchange timestamp and local receive timestamp |
| 5-minute OHLCV | Build from validated stream; historical candles for bootstrap | Never treat an incomplete candle as closed |
| Change in OI | Difference between stored snapshots for the same contract | Standard quote returns current OI, not a ready-made same-session change series |
| PCR | Aggregate put OI / call OI for one defined expiry and strike universe | Do not mix expiries or silently change the strike universe |
| IV / Greeks | Calculate from option price, underlying, expiry and rate assumptions | Standard quote fields do not provide ready-made IV/Greeks; log model assumptions/version |
| VWAP | Calculate from intraday price-volume data | Keep index, futures and option VWAP definitions separate |
| EMA, RSI, ATR, opening range | Calculate from completed candles | Version formulas and warm-up requirements |
| GIFT NIFTY, overseas futures, DXY, yields, crude | Separately validated source/provider | Not supplied as one complete macro feed by Kite; document delay/licence |
| Domestic/global news | RSS / official release calendar | Risk filter/confirmation only; never a sole signal trigger |

## Kite constraints used for design

1. Instrument master is a daily-generated CSV dump, not a live quote feed. Cache it once per
   day. Use `(exchange, tradingsymbol)` as the durable key because derivative tokens can
   change or be reused around expiry.
2. Kite's documented WebSocket supports up to 3,000 instruments per connection and up to
   3 connections per API key. We should use one connection and a compact near-ATM universe.
3. Full quote REST snapshots support up to 500 instruments per request. Use them for
   bootstrap/reconciliation, not fast repeated polling.
4. Historical candles include minute, 3-minute, 5-minute and larger intervals. Cache
   derivatives' contract metadata while contracts are live if they are needed in later
   historical research.
5. OI is available in quote data. Compute change-in-OI from timestamped local snapshots or
   historical OI candles; do not label raw OI as change-in-OI.
6. IV/Greeks must be model-derived. Record underlying input, rate assumption, time-to-expiry
   convention and model version.
7. Use the official manual login flow. Request tokens are single-use/short-lived; access
   tokens expire by the next day. Do not automate passwords, OTP or TOTP.
8. Use WebSocket streaming for live ticks. Implement REST throttling, bounded retries and
   backoff based on current endpoint rules; never rely on unrestricted polling.
9. Do not redistribute Kite market data. This is a private personal research/trading tool.

## Safety boundaries

- Stages 1–6 remain paper-only; this repository has no live order-placement client.
- No API order call is permitted during development.
- Live execution is a separate Stage 7 review gated by out-of-sample and paper evidence,
  plus current broker, exchange and SEBI requirements.
