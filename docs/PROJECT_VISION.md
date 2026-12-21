# PROJECT VISION

Checked: 2026-12-21. Status: Phase 0 baseline document.

## 1. Mission

Build a measurable, auditable, low-latency quantitative trading platform for
cryptocurrency markets that runs as a lightweight Windows desktop application.
The platform must:

1. Ingest real-time market data from multiple exchanges through native WebSockets.
2. Reconstruct order books and compute order-flow, liquidity, volatility, derivatives
   and options metrics with documented formulas.
3. Let a swarm of deterministic specialist modules produce evidence-backed signals.
4. Pass every trade idea through an independent, deterministic risk engine.
5. Validate every strategy honestly with backtests, event replay, paper trading and
   small-size live checks before capital is put at risk.
6. Keep a human in control of live trading at all times.

## 2. What this project is not

- It is not a toy bot with one indicator and a market-order loop.
- It is not an LLM that reads ticks and decides trades. LLMs do research, coding,
  explanation and slow review. They are never in the tick-to-order path.
- It is not a promise of profit. No win rate, return, or completion date is guaranteed.
- It does not bypass exchange authentication, rate limits, paywalls, access controls
  or terms of service.
- It does not label aggregated L2 data as L3, or model-assumed dealer positioning as
  observed fact.

## 3. The 100-trade compounding challenge — honest math

Inputs (stated assumption): start INR 1,000; goal USD 1,000,000; FX = 90 INR/USD.

| Quantity | Value |
|---|---|
| Start capital in USD | 1,000 / 90 = 11.1111 USD |
| Required multiple | 1,000,000 / 11.1111 = **90,000x** |
| Trades allowed | 100 |
| Required net geometric growth per trade | 90,000^(1/100) - 1 = **12.0837%** |
| Gross growth needed per trade if round-trip cost is 10 bps | **12.1959%** |
| Required gross growth if round-trip cost is 20 bps | 12.3081% (see formula below) |

Formula: `g_net = 90000^(1/100) - 1`; `g_gross = (1 + g_net) / (1 - c) - 1`, where `c` is
round-trip cost as a fraction (fees + slippage + funding impact).

### 3.1 What each win rate needs (assuming average loss of 2% and average net win W)

Computed by `scripts/phase0_formula_check.py` on 2026-12-21. The relation is
`p * ln(1 + W) + (1 - p) * ln(0.98) = ln(1.120837)`.

| Win rate | Required net average win per trade |
|---|---|
| 65% | 20.49% |
| 70% | 18.72% |
| 75% | 17.21% |
| 80% | 15.91% |
| 85% | 14.77% |
| 90% | 13.77% |
| 95% | 12.88% |

### 3.2 What normal risk settings produce (risk 1% of equity per trade)

Each cell shows expected log-growth per trade and the number of trades needed to
reach 90,000x at that growth rate. `RR` is reward-to-risk (win size : loss size).

| Win rate | RR 1:1 | RR 1:2 | RR 1:3 | RR 1:4 |
|---|---|---|---|---|
| 65% | 0.30%/t, 3867t | 0.94%/t, 1220t | 1.57%/t, 727t | 2.20%/t, 519t |
| 70% | 0.40%/t, 2888t | 1.08%/t, 1052t | 1.77%/t, 645t | 2.44%/t, 467t |
| 75% | 0.50%/t, 2304t | 1.23%/t, 924t | 1.97%/t, 580t | 2.69%/t, 424t |
| 80% | 0.60%/t, 1917t | 1.38%/t, 825t | 2.16%/t, 527t | 2.94%/t, 388t |
| 85% | 0.70%/t, 1641t | 1.53%/t, 744t | 2.36%/t, 483t | 3.18%/t, 358t |
| 90% | 0.80%/t, 1435t | 1.68%/t, 678t | 2.56%/t, 446t | 3.43%/t, 333t |
| 95% | 0.90%/t, 1275t | 1.83%/t, 623t | 2.76%/t, 414t | 3.68%/t, 310t |

Monte Carlo check (5,000 runs, 75% win rate, +12.09% wins, -2% losses, fixed seed 42):
0 of 5,000 runs reached 90,000x in 100 trades.

**Conclusion:** to finish in 100 trades, a strategy needs far more than an 80-95%
win rate. It needs very large wins, very small losses, or very high compounding per
trade, and must survive fees, slippage, funding and liquidation risk at that size.
The platform therefore treats 100 trades / 5-10 days as an *experiment tracker*, not as
a design constraint. The system must never tighten stops, widen leverage, or force
trades to chase the deadline.

### 3.3 Challenge tracker requirements (Phase 16)

The tracker must show, separately: simulated equity, paper equity, exchange account
equity, and withdrawable balance. It must support scenario analysis for win rates
65-95% and RR 1:1 to 1:4, trade-order Monte Carlo, drawdown, risk of ruin, fees,
funding, slippage, leverage, margin and liquidation distance.

## 4. Product concept — 12 engines

| # | Engine | Core job |
|---|---|---|
| 1 | Market Data Engine | Live feeds from all supported exchanges; reconnect; staleness control |
| 2 | Order Book Engine | L1, L2 and (only where officially offered) L3 reconstruction and validation |
| 3 | Order Flow Engine | Footprint, delta, CVD, absorption, trade classification |
| 4 | Liquidity Engine | Depth, walls, sweeps, replenishment, heatmaps, liquidation events |
| 5 | Market Structure Engine | Price structure, swing levels, regime features |
| 6 | Quant Engine | Statistics, probability, feature engineering, signal scoring |
| 7 | Strategy Engine | Strategy families, evaluation, selection by regime |
| 8 | AI Brain | Specialist agents (deterministic modules; LLM only for slow research) |
| 9 | Portfolio Engine | Capital allocation, exposure, correlation limits |
| 10 | Risk Engine | Position sizing, SL/TP checks, leverage limits, kill switch |
| 11 | Execution Engine | Order routing, acknowledgements, fills, reconciliation |
| 12 | Arena Engine | Strategy and agent competitions on identical data and costs |

### 4.1 Strategy laboratory (Phase 12)

Order-flow scalping, absorption, liquidity sweep, momentum, mean reversion, volatility
breakout, funding/OI, cross-exchange basis, market making (research only at first),
and ML strategies. Every strategy is scored on net expectancy, drawdown, tail loss,
calibration and robustness - never on win rate alone.

### 4.2 Trading Arena

Agents and strategies compete on the same market data, costs and risk limits. Ranking
uses paper/live results, not backtests alone. Challenges (10-day growth, 100-trade,
lowest drawdown, risk-adjusted return) must clearly label simulated vs paper vs real
money. High-leverage challenges require a liquidation simulation first.

### 4.3 AI Brain and LLM boundary

Concepts: Master Quant AI, Market Analyst, Order Flow AI, Liquidity AI, Quant Research
AI, Strategy AI, Execution AI, Risk AI, Performance AI.

Rule: high-speed numeric work runs in Rust/Python deterministic modules. LLMs receive
structured summaries and important events for research, review and explanation. The
Risk Engine has the final veto and no LLM can override it.

## 5. Realistic performance envelope

On this class of machine (Ryzen 3 7320U, 8 GB class RAM, home internet, Windows 11),
the system can aim for retail-accessible low-latency scalping (millisecond-scale local
processing, WebSocket feeds, fast local decisions). It cannot compete with co-located
HFT firms. Any "HFT" capability claim must come from measured latency benchmarks
(feed latency, processing latency, order round-trip) recorded on this hardware.

## 6. Guiding principles

1. Measure first, optimize second.
2. A formula without units, source fields, edge cases and tests is not done.
3. Missing data is never invented; a gap in an order book invalidates the book until resync.
4. Backtest results are never called live results.
5. Risk rules are deterministic and cannot be disabled by any agent.
6. Every decision leaves an audit trail: signal, inputs, model/data versions, risk verdict.
7. The system must be useful with zero live trading (research, replay, paper).
8. Live trading is opt-in, credentials are least-privilege, and an emergency stop is always available.
