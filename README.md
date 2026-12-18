# QuickTrade V2

Synthetic paper-trading simulator for Canadian and US symbols, accounted in CAD. No real orders, brokerage account, or live prices.

## Capital controls
- Starts with virtual CAD $1,000. Each further 10% milestone on allocated trading capital, confirmed by realized net P/L and marked-to-liquidation equity, increases allocation by 5%; the unused milestone gains are reserved in cash. Requires 20 newly closed trades per increase. First two thresholds: $1,100 and $1,205.
- At 5% drawdown from the risk peak, reduce allocation by 5% once per peak. At 10%, block new buys until manual review with no positions open (and no daily halt). The lifetime peak remains recorded.
- A 2% daily equity loss blocks new buys until the next Toronto calendar day. Sells remain available during both pauses.
- Whole-share sizing: modeled risk at the stop including costs <=0.5% of the smaller of allocation and equity; maximum 25% allocation per entry and three open positions. Stop losses and sizing cannot guarantee realized loss caps. Target and stop settings apply to new positions.
- Fixed illustrative FX, $0.25/order fee, 0.1% slippage per order. The synthetic strategy is not backtested against real market data. No claim of profitability.

## Run and deploy
`python app.py` runs the development server locally at port 10000. The app is a standard WSGI callable. Render uses the existing free web service, main branch, build `pip install -r requirements.txt`, start `gunicorn app:app`. The health endpoint is `/healthz`.

`python -m unittest -v test_app.py` runs eight deterministic risk and WSGI tests.

Automatic simulation advances every five seconds **only while the page is open**. A signed browser cookie stores this session, not a durable database. A stable server-side `SECRET_KEY` helps keep sessions through server restarts; otherwise they can reset. V2 starts a new paper account. Free hosting can sleep. Use a single browser tab for simulation.
