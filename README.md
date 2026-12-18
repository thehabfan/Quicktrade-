# QuickTrade V3

Paper trading only. Virtual CAD 1,000 account; NO real brokerage orders.

## Market-data mode (default /)

Read-only Alpaca IEX US equity bid/ask quotes. AAPL, MSFT and SPY are supported. IEX covers a single US venue rather than the consolidated market. Canadian listings RY.TO, TD.TO and SHOP.TO appear disabled pending an authorized Canadian feed. Missing, malformed, stale, excessively wide (over 0.3%), or outside regular-session quotes block paper orders. The app never switches to synthetic prices in the market-data account. No weekend orders; stale or missing quotes normally block holiday and early-close orders, but this is not a full exchange calendar. There is no execution API. Market-mode paper fills estimate buying at ask and selling at bid, with modeled slippage and fees. Fractional paper shares to 0.001; 25% per-entry allocation limit, at most three held tickers. Fixed illustrative USD/CAD rate, not a live FX feed. No guarantee of actual execution or profitability.

## Setup

1. Obtain an Alpaca paper/data account and paper API credentials; use only the licensed data feed you are authorized to access.
2. In Render's Environment settings for the existing QuickTrade service, enter **APCA_API_KEY_ID**, **APCA_API_SECRET_KEY**, and **QUICKTRADE_ACCESS_CODE** (a strong private passphrase of at least 12 characters). Do not put these values in source code, GitHub, chat, or logs. The app's default market mode is blocked until all are configured. Prefer a stable strong **SECRET_KEY** so signed account cookies survive server restarts. Access code protects data from unauthenticated public visitors; never share the code or credentials.
3. Save/deploy and open the app. Enter the private access code. During regular market hours refresh quotes; the actual data provider needs to be separately verified.
4. Automatic paper mode advances every 20 seconds while the page is open. A 15-second shared data cache limits requests. Free Render hosting may sleep and is not an unattended trading service.

## Synthetic sandbox (/synthetic)

The V2 synthetic mode stays available, including Canadian and US symbols with made-up prices, original whole-share sizing and five-second browser-driven ticks. Uses a separate signed cookie from the market account. A redeploy can reset the previous session if SECRET_KEY was not persisted. Use one simulation tab per account.

## Capital/risk controls

The 10% realized and equity milestone / 5% allocation increase rule requires 20 closed trades. The unused milestone gain is reserved. 5% drawdown reduces allocation 5%; 10% drawdown pauses new entries pending manual review. Daily 2% equity loss pauses new entries until the next Toronto calendar day. Estimated per-entry stop loss including modeled costs is capped at 0.5% of allocation or equity, whichever is lower. Stale or unavailable market quotes block both buys and sells; mark-to-liquidation valuation uses last-known bids, so stop levels cannot guarantee actual loss caps.

## Run

Python 3.10+; standard-library app plus existing Gunicorn deployment dependency. `python app.py` starts the local development server (port 10000 by default). Render command `gunicorn app:app`. Health endpoint `/healthz`. Run `python -m unittest -v` for the engineering tests. All tests use mocks for the market-data endpoint and no financial transactions. No credentials or live data were used in local validation. The current strategy is experimental and not historically validated. Historical replay and live FX data are future enhancements.
