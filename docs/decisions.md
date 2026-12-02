# Project decisions (preserve between stages)

- Product: NIFTY long-option buying only, CE/PE.
- Host: user's local Mac; no VPS initially.
- Broker/data: Zerodha Kite Connect, subject to subscription and API permissions.
- Paper capital: ₹10,000.
- Priority: capital preservation; growth is secondary.
- Frequency: selective, high-conviction only; zero trades is valid.
- Maximum planned stop risk/trade: ₹250.
- Maximum daily realised loss: ₹500.
- Maximum entries/day: 2; maximum simultaneous positions: 1.
- No averaging down; no overnight positions; no expiry-day entries initially.
- Lock out after 2 consecutive losses.
- Initial signal score proposal: +6 CE / −6 PE; unvalidated, not a proven edge.
- News/sentiment: risk filter/confirmation only, never sole trigger.
- Real-money execution: disabled; no live order code until Stage 7 review.
- If lot-size / stop-risk / cash-affordability checks fail, skip the trade.
