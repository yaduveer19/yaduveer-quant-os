# BACKTESTING SPEC

Status: Phase 0 specification. Implementation: Phase 15 (with research harness in Phase 10).
Golden rule: **a backtest is never described as a live result.** Every strategy passes
a ladder of validations, each more realistic than the last.

## 1. Validation ladder

| Level | Name | What it uses | Purpose |
|---|---|---|---|
| 0 | Idealized research simulation | Candles or trades, zero/simple costs, instant fills, no latency | Fast screening only; never used for decisions |
| 1 | Realistic execution simulation | Tick/trade data, spread + maker/taker fees + slippage + funding, latency model, partial fills | Candidate selection |
| 2 | Historical event replay | Recorded L2/L3 events replayed through the same pipeline as live, queue-position aware fills | Main evidence for promotion |
| 3 | Paper trading | Live data, simulated orders and fills with the production pipeline | Live-condition check |
| 4 | Shadow mode | Live pipeline generates orders without sending; compared with market | Pre-live check |
| 5 | Small-size live validation | Real orders under a strict cap, explicit human approval | Phase 19 only |

Same strategy must be compared across levels 1-3; differences are reported, not hidden.

## 2. Bias and leakage controls (mandatory checks)

| Risk | Control |
|---|---|
| Look-ahead bias | Features computed only from events with `receive_ts_ms <= decision_ts`; the replay clock enforces this |
| Repainting / future data | No indicator may use a bar that is still forming unless clearly marked and simulated as such |
| Target leakage | Labels use only future information after the feature cutoff; purged split with embargo |
| Survivorship bias | Instruments list is point-in-time from L0 metadata history (delistings included) |
| Data snooping | Hypothesis registered before testing; limited trials; out-of-sample set touched once per model version |
| Test-set tuning | Test set used for final evaluation only; tuning on validation folds |
| Train/test contamination | Purge overlapping label horizons, embargo gap between train and test |
| Timestamp misuse | Exchange time for event order in research mode; receive time for live-like mode; both recorded |
| Backfill overwrite | Any late-arriving corrected data creates a new dataset version; old results keep their version |
| Selection on win rate | Promotion uses net expectancy, drawdown, tail loss, calibration, robustness (see section 5) |

## 3. Cost and execution realism

Every simulation includes, when applicable:
- Maker and taker fees per venue (live fee schedule, including tier changes).
- Bid-ask spread at decision time.
- Slippage: walk-the-book estimate (QF-067) plus queue position for limit orders.
- Latency: feed latency and order latency distributions measured from Phase 4/5
  benchmarks or configured replay delays.
- Partial fills and unfilled orders; cancel/replace delays.
- Funding payments for perps over holding time (QF-041).
- Borrowing/borrow costs where applicable; currency conversion costs; withdrawal fees
  in the challenge ledger where relevant.
- Exchange downtime, maintenance windows and rejected orders (rate limits, price bands).

Fill model options (selectable, recorded with the result):
1. `idealized` - immediate fill at touch (screening only).
2. `realistic` - queue-aware limit fills, market orders walk the book with latency.
3. `replay_measured` - uses recorded book + assumed queue position given latency model.

Queue position: limit order fills only after cumulative traded volume at its price
exceeds the estimated queue ahead, computed from book size at placement time and
cancellations observed. If data cannot support queue estimation, report "optimistic fill
assumption" explicitly.

## 4. Replay engine requirements

- Deterministic: same event file + config + seed => bit-identical result hash.
- Replays raw or normalized events; supports tick/trade replay, L2 book replay, and L3
  replay only when real L3 data exists.
- Uses the same book/feature/agent/risk code as live.
- Records processing latency and compares it with the live latency budget.
- Supports configurable clock: `receive` (live-like) or `exchange` (research order).
- Outputs a run manifest: dataset version/hash, code commit, config hash, seed, cost model.

## 5. Metrics and promotion rules

Reported per strategy (out-of-sample only for promotion):
- Net expectancy per trade (QF-060), win rate, average win/loss, actual RR.
- Total return, CAGR (if applicable), equity curve, max drawdown (QF-063), drawdown duration.
- Sharpe, Sortino, Calmar; return distribution, skew, tail loss (VaR/ES or EVT).
- Profit factor, trade count, turnover, exposure time, cost drag (fees/slippage/funding).
- Calibration: Brier score, reliability curve, confidence vs realized win rate.
- Monte Carlo (QF-064): final equity percentiles, probability of target, probability of ruin, MDD distribution.
- Robustness: parameter sensitivity, walk-forward fold consistency, performance by regime/session/venue.

Proposed promotion thresholds (to be finalized with Phase 10 data): positive net
expectancy after costs with confidence interval excluding zero; walk-forward consistent;
out-of-sample drawdown within risk limits; no single-trade dominance; calibration
adequate; behavior explainable. Win rate alone never promotes a strategy.

## 6. Walk-forward protocol

- Rolling or expanding windows: train -> validation (tuning) -> test (untouched) -> advance.
- Purge label horizon and embargo between folds.
- Re-fit model hyperparameters per fold; feature definitions frozen within a fold.
- Report each fold and the pooled out-of-sample result; flag high variance across folds.
- No repeated test-set evaluation for the same model family without a documented new hypothesis.

## 7. Tool evaluation (candidates, not adopted yet)

| Tool | License (2026-12-21) | Proposed role | Cautions |
|---|---|---|---|
| HftBacktest | MIT | Tick/L2 replay, latency and queue-position simulation, cross-check of our replay engine | Verify Rust/Python API and Windows build; last push 2025-12-23 |
| NautilusTrader | LGPL-3.0 | Event-driven engine comparison; possible backtest/exec reference | LGPL obligations; heavier memory; evaluate against our modular core |
| CCXT | MIT | REST/WS normalization reference; supplementary data | Not for latency-critical path |
| Own replay engine (Rust) | project code | Primary replay using the same pipeline as live | Must be benchmarked against HftBacktest |

Rule: do not run three engines in production. Choose one primary execution core and
one independent replay/backtest component after benchmarks in Phase 15.

## 8. Reports (Backtest Center, Phase 19 screen)

Each run produces a report with: run manifest, cost assumptions, equity curve and
drawdown chart, trade list with fees/funding, metrics table, walk-forward folds,
Monte Carlo distribution, latency comparison, data quality summary, known limitations.

## 9. Backtest vs live discrepancy

After paper/shadow/live, produce a discrepancy report comparing: fill rates, slippage,
latency, signal frequency, win rate, expectancy, drawdown, cost drag. Any gap above
threshold opens an investigation and blocks size increases.

## 10. Data for backtests

- Tick/trade history from exchange archives and live capture (Phase 5).
- L2 history where official archives or recorded capture exist; otherwise state the
  limitation clearly and cap realism claims.
- Store dataset versions with checksums and metadata (symbols, period, source, gaps).

## Phase 4 research backtesting upgrade
See `python/yq/research/backtest.py`, `python/yq/research/validation.py`,
`docs/RESEARCH_BACKTESTING_SPEC.md`, and `docs/STATISTICAL_VALIDATION_SPEC.md`:
- Adds spread, square-root impact, funding payments, partial fill fraction, latency penalty,
  time-based exit, liquidation check, stop-gap slippage multiplier, gross vs net separation,
  bootstrap CIs, purged/embargoed walk-forward, look-ahead/overlap checks, DSR, and simplified CSCV PBO.
