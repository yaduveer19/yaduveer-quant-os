# PORTFOLIO RISK & CAPITAL CHALLENGE SPEC (Phase 4)

Module: `python/yq/research/portfolio.py` (`portfolio_v4.0`) + `python/yq/risk.py`.

## Portfolio analytics (`analyze_portfolio`)
- Gross/net notional exposure & leverage
- Herfindahl-Hirschman concentration (`HHI`)
- Concurrent stop-risk dollars and `%` of equity
- Estimated daily perpetual funding cost (`3` intervals/day)
- Pairwise return correlation matrix & approximate portfolio volatility
- Shock stress scenarios (`-2%`, `-5%`, `-10%` default)
- `inverse_volatility_weights`: simple risk-based allocation summing to `1.0`
- `fractional_kelly_research`: theoretical Kelly estimate capped at `2%` (never default aggressive sizing)

## Strengthened deterministic Risk Engine (`python/yq/risk.py`)
Added backward-compatible Phase 4 gates (all fail-closed, independent of agents/LLMs):
- `LIVE_AUTHORIZED_FORBIDDEN` (`LIVE_AUTHORIZED` hard-blocked)
- `MANUAL_TRADING_LOCK` (distinct from kill switch)
- `EXCHANGE_UNAVAILABLE`
- `ORDER_BOOK_INVALID`
- `INVALID_DRAWDOWN`
- `SLIPPAGE_TOO_HIGH` (`max_slippage_bps`)
- `FUNDING_RATE_EXTREME` (`max_funding_rate_bps`)
- `MAX_ACCOUNT_LEVERAGE` (`max_account_leverage`)
- `MAX_CORRELATED_EXPOSURE` (`max_correlated_exposure_pct`)

## Capital Challenge Mathematical Simulator (`simulate_challenge`)
- Evaluates arbitrary start/target capital (default INR 1,000 / 90 = `$11.111111` → `$1,000,000`
  in `100` trades = `90,000x` = `12.0837%` net per trade).
- Accounts for fees, slippage, funding, leverage cost drag, drawdown halts, and losing streaks.
- Labelled **`THEORETICAL SIMULATION - NOT A PROMISE OR FORECAST`**.
- Never escalates leverage or position size to chase a target.
