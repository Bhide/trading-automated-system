# Source references checked on 24 November 2026

These are the primary sources used to set Stage 1 integration constraints. Broker pricing,
API limits and regulation can change; re-check them before connecting the scanner or moving
beyond paper trading.

1. **Kite Connect — WebSocket streaming**  
   https://kite.trade/docs/connect/v3/websocket/  
   Current documentation describes live quote streaming and the documented limits of 3,000
   instruments per WebSocket connection and up to 3 connections per API key.

2. **Kite Connect — Market quotes and instruments**  
   https://kite.trade/docs/connect/v3/market-quotes/  
   Documents the daily instrument dump, instrument columns (including expiry, strike,
   instrument type and lot size), quote snapshots, OI, volume and market depth. The full
   quote endpoint is documented for up to 500 instruments per request.

3. **Kite Connect — Historical candle data**  
   https://kite.trade/docs/connect/v3/historical/  
   Documents minute/3-minute/5-minute and other candle intervals, optional OI data, and the
   handling of expiring derivative instrument tokens.

4. **Kite Connect — User authentication**  
   https://kite.trade/docs/connect/v3/user/  
   Documents the manual login → request token → checksum/token exchange flow and access-token
   validity. The implementation intentionally leaves browser login and OTP manual.

5. **Zerodha Kite Connect developer forum — API subscription fee for active users**  
   https://kite.trade/forum/discussion/16294/free-api-subscription-for-active-users  
   The 7 October 2026 post says the ₹500 subscription can be offset by ₹500 developer credits
   for the following month when brokerage generated in the calendar month is at least ₹2,000;
   otherwise regular subscription charges apply. Do not generate trades or brokerage to chase
   this credit. Confirm app-specific pricing in the developer console before subscribing.

6. **SEBI circular SEBI/HO/MIRSD/MIRSD-PoD/P/CIR/2025/132**  
   https://www.sebi.gov.in/sebi_data/attachdocs/sep-2025/1759232056254.pdf  
   The circular sets implementation milestones for broker retail-algo API systems and states
   that the framework and implementation standards apply to all stock brokers from
   1 April 2026. Stage 7 must re-check the then-current SEBI, exchange and Zerodha requirements;
   this project does not interpret the circular as permission to submit automated orders.
