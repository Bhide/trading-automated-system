# Build progress

**Last updated:** 24 November 2026

## Stage 1 — foundation: complete

- Established the local Mac / Python architecture and staged module boundaries.
- Added paper-only environment configuration and hard rejection of non-paper mode.
- Added SQLite event, tick, candle, paper-trade and bot-state schema.
- Added timezone-aware stale-tick validation and one-lot premium/risk affordability checks.
- Added a manual Kite request-token exchange helper with local owner-only token-file permissions where supported.
- Added source/API constraints and primary-reference register.
- Verification: Python syntax compile passed; 12 unit tests passed; app smoke-test initialised a temporary SQLite database; ZIP integrity check passed.

## Not yet implemented

No live market stream, instrument discovery, candle builder, option-chain calculation, signals, paper fills, news, Telegram or dashboard yet. These are subsequent stages, not implied by the Stage 1 smoke test.

## Next: Stage 2 — live scanner (read-only)

1. Download and cache the Kite instrument master once per trading day.
2. Resolve NIFTY spot, active NIFTY future, nearest valid expiry and a bounded near-ATM option universe dynamically.
3. Connect one Kite WebSocket in read-only mode; implement reconnect/backoff and stale-feed watchdog.
4. Build and persist 5-minute candles from completed ticks; bootstrap with historical candles.
5. Capture LTP, volume, OI and depth. Compute change-in-OI and PCR from explicitly defined snapshots/universe.
6. Add IV/Greeks only after validating a documented pricing model and assumptions.
7. Keep external global-market/news signals optional and timestamped; news remains a risk filter only.
8. Test disconnected, stale, partial and missing-quote cases. No order-placement calls.
