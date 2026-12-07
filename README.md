# DTD 4h paper bot

PAPER TRADING ONLY. No real money. Not financial advice.

This runs the Dusk Til Dawn "4h trend" paper bot on GitHub Actions. Every 4 hours it reads closed 4-hour candles for BTC, ETH, SOL, XRP and LINK from MEXC's public data, opens or closes paper trades by the rules in `trend4h_paper.py`, and commits the result here. Every commit is time-stamped by GitHub, so the record can be checked.

- `data/trend4h_paper_trades.csv`: every closed paper trade
- `data/trend4h_paper_state.json`: open positions
- `data/summary.txt`: latest totals

Settings: 4-hour candles, stop 3x ATR, target 6x ATR, break-even stop after half way to target, 0.16% round-trip fee, funding estimated, 582 USD paper notional per trade (30% of 1,940 USD paper capital), up to 5 positions open at once.

Results since 3 Nov 2026 are the ones we quote. Older rows are kept for transparency.
