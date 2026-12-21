# RESEARCH BACKTESTING SPECIFICATION (Phase 4)

Module: `python/yq/research/backtest.py` (`research_bt_v4.0`).

## Execution & cost model
- Signals receive strictly `candles[:i]` (never bar `i`).
- Entry at bar `i` open plus adverse half-spread, slippage, latency drift, and square-root
  market impact (`impact_k_bps * sqrt(notional / bar_quote_vol)`).
- Fees charged both sides (`fees_bps_per_side`).
- Partial fills simulated via `partial_fill_ratio` in `(0, 1]`.
- Funding charged per bar proportional to `funding_rate_8h * (bar_mins / 480)`.
- Intrabar exit priority (conservative): `LIQUIDATION` → `STOP_GAP` → `STOP` → `TARGET_GAP` → `TARGET` → `TIME_EXIT` → `END_OF_DATA`.
- Stops incur `stop_slippage_mult` (default `1.5x`) adverse slippage; guaranteed stop fills are never assumed.
- `estimate_l2_execution` uses `walk_the_book` over visible aggregated L2 snapshots only.

## Output metrics (gross & net clearly separated)
`trades`, `wins`, `losses`, `statistically_inconclusive` (`trades < min_conclusive_trades=30`),
`gross_return_pct`, `total_net_return_pct`, `annualized_return_pct`, `win_rate`,
`profit_factor_gross`/`net`, `expectancy_gross_usd`/`net_usd`, `avg_win_usd`, `avg_loss_usd`,
`max_drawdown_pct`, `recovery_factor`, `sharpe`, `sortino`, `calmar`, `exposure_pct`,
`turnover_multiple`, `total_fees_usd`, `total_funding_usd`, `total_slippage_usd`,
`tail_var_p05_usd`, `tail_cvar_p05_usd`, `max_consecutive_losses`, `risk_of_ruin_10u`,
`pnl_bootstrap_ci`, and `monte_carlo_seq`.

## Limitations
- OHLC candles hide intrabar tick paths.
- No L3 queue position, order cancellations, or hidden liquidity simulation.
- Constant assumed funding rate unless bar-level historical funding is provided.
- Always labelled `HISTORICAL - NOT LIVE`.
