# Phase 14.6 Report — Phase 14.5 Audit + Multi-Timeframe (15m/1h) Order-Flow Edge Redesign

Generated: 2026-12-24T08:37:36.310395+00:00
Status: **COMPLETE_HOLDOUT_CANDIDATES_NOT_VALIDATED**
Safety: `LIVE_AUTHORIZED = UNREACHABLE`; read-only public data and offline research only; zero live orders.

## Honest answer first

- **Verdict: `HOLDOUT_POSITIVE_CANDIDATES_NOT_VALIDATED`**; `validated_positive_edge = False`.
- On the untouched final 30% holdout (4.208 days per symbol), rows passing the numeric rule (positive net expectancy and Profit Factor > 1.2 at base costs) exist, but they are **candidates, not a validated edge**:
  - `of_cvd_price_divergence` (1h, maker/taker): 25 holdout trades, PF 2.97/2.72, expectancy $2.07/$1.88. **But walk-forward expectancy is negative** (58 WF trades, PF 0.74/0.68, exp -$0.54/-$0.67) and stable only at 4/6 symbols.
  - `of_oi_price_interaction` (15m, maker/taker): 33/34 holdout trades, PF 1.70/1.40, expectancy $1.16/$0.72; walk-forward is roughly flat (60 trades, PF 1.19/1.07, exp +$0.35/+$0.14). **Closest candidate, still small sample and WF PF < 1.2.**
  - `of_oi_price_interaction` (1h, maker): 16 holdout trades, PF 1.22, marginally positive.
  - Rows with 2-6 holdout trades (`of_volume_profile_auction` 1h, `of_vwap_mean_reversion` 1h maker) also pass numerically but are too small to matter.
- No passing row has positive walk-forward expectancy with PF > 1.2 at base costs. No row reaches Phase 14.3 promotion gates (100+ trades, DSR/PBO). 40 strategy/timeframe/execution rows were compared, so multiple-testing risk is real. Random entry on the 1h holdout averaged +1.09% net return (19 trades), showing how noisy a 4.2-day window is.
- **No strategy is promoted.** The Phase 14.5 v1 conclusion (`NO_VALIDATED_POSITIVE_EDGE` on 5m, 1,707 OOS trades, all net negative) remains intact.

## Part A — Phase 14.5 audit and fixes

Full details: `reports/phase14_6/PHASE14_5_AUDIT.md`.

| ID | Finding | Status |
|---|---|---|
| A1 | `Base Cost Avg %` was `—` because `vision_walkforward.py` read `cs.get("grid")` while `orderflow_cost_sensitivity()` returns `rows`. High-cost guard also wrong. | FIXED + regression tests |
| A2 | Baseline net return was null because code read `net_return_pct` instead of `total_net_return_pct`. | FIXED |
| A3 | Funding REST had no retry/resume; `BTCUSDT` failed with timeout in Phase 14.5. | FIXED (retries + verified-cache preservation) |
| A4 | v1 `basis_bps` used a funding-time `mark_price` up to 8h stale (median 76 bps, max 268 bps), triggering `DERIVATIVES_DRIVEN` on 73-80% of bars. | FIXED in v2 (basis = None if mark price older than 5 min) |
| A5/A6 | Silent funding fallback; funding docstring mismatch; full-archive memory load; older metrics CSV schema. | Documented |

Phase 14.3/14.4/14.5 reports were not modified (`git status` clean for those paths).

### Live 2-minute WS reconnect check (Part A2)

File: `reports/phase14_6/ws_reconnect_check_2m.json` (public read-only streams, Phase 14.5 hardened `BinancePublicStreamCollector`, 6 symbols, 5 stream types).

| Metric | Phase 14.6 (2m) | Phase 14.4 (5m reference) |
|---|---:|---:|
| Window | 122.143 s | 307.805 s |
| Events written | 153529 | 555,471 |
| Events/sec | 1256.96 | 1,804.62 |
| Successful WS connections | 2 (public=1, market=1) | 2 |
| Reconnects (count) | 10 | 10 |
| Reconnects per minute | 4.912 | 1.95 |
| Queue drops | 0 | 0 |
| Depth gaps / resyncs | 1 / 7 | 2 / 8 |
| Process RSS avg / peak | 71.08 / 187.59 MB | 135.68 / 222.2 MB |
| Manifest check | ok=True (53 files) | ok=true (338 files) |

- All 10 reconnect counts were **failed connection attempts at opening handshake** (`TimeoutError: timed out during opening handshake`). Each endpoint had exactly one successful connection and then ran to the end: there were **zero mid-stream `recv` disconnects**. The normalized reconnect rate is therefore not improved vs Phase 14.4 (4.91/min vs 1.95/min); the cause is opening-handshake timeouts on the network path, not the recv/flush loop fixed in Phase 14.5.
- RSS peak 187.59 MB is below Phase 14.4 (222.2 MB) and under the 350 MB budget. Queue drops 0, parse errors 0, all 6 L2 books ended synced.

## Part B — 14-day Vision backfill and causal resampling

Command: `PYTHONPATH=python python scripts/phase14_5_vision_backfill.py --days 14 --output reports/phase14_6/vision_backfill_14d.json`

- Dates: **2026-12-09 .. 2026-12-22** (14 days), 6 canonical symbols, elapsed **452.02 s**.
- Resumed: the 5 verified Phase 14.5 days were skipped (15 cached files per symbol: 5 days x 3 kinds); 9 new days fetched per symbol/kind plus fresh funding for every symbol (including the previously failed `BTCUSDT`).

| Symbol | aggtrades days | klines days | metrics days | funding rows | errors |
|---|---:|---:|---:|---:|---:|
| BTCUSDT | 14 | 14 | 14 | 200 | 0 |
| ETHUSDT | 14 | 14 | 14 | 200 | 0 |
| SOLUSDT | 14 | 14 | 14 | 200 | 0 |
| XRPUSDT | 14 | 14 | 14 | 200 | 0 |
| BNBUSDT | 14 | 14 | 14 | 200 | 0 |
| DOGEUSDT | 14 | 14 | 14 | 200 | 0 |

- Manifest: **258 Parquet files** (84 aggtrades_5m, 84 klines_5m, 84 metrics_5m, 6 funding), **8,095,233 bytes**, SHA-256 tracked atomically.
- Dataset size: 4,032 5m order-flow bars per symbol (**24,192 total**), 24,192 metrics rows, 24,192 5m klines, 1,200 funding rows.
- Observed RSS during backfill: ~49 MB (well below the 350 MB peak budget).
- New strictly causal resampler `python/yq/research/vision_resampler.py`: 5m -> 15m (1,344 bars/symbol) and 5m -> 1h (336 bars/symbol), same fields (OHLCV, buy/sell vol, delta, CVD, volume_imbalance, VWAP, POC/VAH/VAL, absorption_score, large_trade_delta), zero extra network download, `source_bars` provenance, unit tests for exact aggregation and no look-ahead.

## Part C — v2 edge redesign and validation

Runner: `scripts/phase14_6_edge_redesign.py`, engine `python/yq/research/vision_redesign.py`, elapsed 20.08 s, offline only.

Protocol:
- 15m and 1h bars (resampled from 5m); chronological split: first 70% = 4 purged/embargoed walk-forward folds (`n_folds=4`, `purge=6`, `embargo=6`, expanding); final 30% = **untouched holdout** (404 15m bars / 101 1h bars per symbol = 4.208 days). Holdout start timestamp 1797620400000 is strictly greater than walk-forward end 1797620399999.
- v2 thresholds fixed a priori from the Phase 14.5 diagnosis (never tuned on holdout): stops 1.8-2.5x ATR, targets 3.0-4.4x ATR, R:R >= 1.5, time exits 180-360 min (15m) / 360-720 min (1h), OI trigger >= 0.5%, per-strategy cooldown 240 min (15m) / 360 min (1h), HTF closed-bar SMA(12) trend alignment for trend-family strategies.
- Execution: taker (`entry_order_type="market"`) vs maker (`entry_order_type="limit"`, touch fill on next bars) across the 4-tier `DEFAULT_COST_GRID` (low/base/high/stress).
- 40 rows compared (10 Vision-compatible strategies x 2 timeframes x 2 execution types); `of_obi_continuation` and `of_cross_venue_divergence` unavailable (no L2/multi-venue data); `of_funding_basis_dislocation` had 0 candidates because Vision has no fresh mark-price basis (7,764 `REJECTED_BY_QUALITY` on BTC 15m), so it abstains instead of using stale basis.

### Regime calibration result

`DERIVATIVES_DRIVEN` fell from 73-80% of bars in v1 to **6.5% (15m)** and **7.1% (1h)**; trend/volatility/range regimes are no longer masked.

| Regime | 15m bars | 1h bars |
|---|---:|---:|
| VOLATILITY_CONTRACTION | 1827 (23.5%) | 364 (21.2%) |
| TRENDING_BEARISH | 1478 (19.0%) | 342 (19.9%) |
| TRENDING_BULLISH | 1111 (14.3%) | 208 (12.1%) |
| VOLATILITY_EXPANSION | 827 (10.7%) | 231 (13.5%) |
| LIQUIDITY_DRIVEN | 794 (10.2%) | 216 (12.6%) |
| SIDEWAYS_RANGE | 523 (6.7%) | 101 (5.9%) |
| DERIVATIVES_DRIVEN | 501 (6.5%) | 121 (7.1%) |
| HIGH_ORDERFLOW_IMBALANCE | 424 (5.5%) | 98 (5.7%) |
| UNCERTAIN | 222 (2.9%) | 16 (0.9%) |
| LOW_VOLATILITY | 57 (0.7%) | 0 (0.0%) |
| HIGH_VOLATILITY | 0 (0.0%) | 19 (1.1%) |

### Holdout candidates passing the numeric rule with >= 10 trades (NOT validated)

| TF | Exec | Strategy | WF Trades | WF PF | WF Exp $ | WF Base Cost Avg % | HO Trades | HO WR | HO PF | HO Exp $ | HO Net $ | HO Base Cost Avg % | HO Stress Cost Avg % |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1h | maker | `of_cvd_price_divergence` | 58 | 0.74 | -0.536 | -0.43% | 25 | 56.0% | 2.97 | 2.066 | 51.64 | 0.86% | 0.69% |
| 1h | taker | `of_cvd_price_divergence` | 58 | 0.68 | -0.670 | -0.56% | 25 | 56.0% | 2.72 | 1.881 | 47.02 | 0.78% | 0.48% |
| 15m | maker | `of_oi_price_interaction` | 60 | 1.19 | 0.355 | 0.01% | 33 | 45.5% | 1.70 | 1.160 | 38.27 | 0.77% | 0.26% |
| 15m | taker | `of_oi_price_interaction` | 60 | 1.07 | 0.142 | -0.18% | 34 | 44.1% | 1.40 | 0.720 | 24.48 | 0.49% | -0.47% |
| 1h | maker | `of_oi_price_interaction` | 30 | 0.75 | -0.486 | -0.08% | 16 | 43.8% | 1.22 | 0.248 | 3.96 | 0.07% | -0.02% |

Rows passing the rule with fewer than 10 trades (ignored):
- `of_volume_profile_auction` (1h, maker): 2 holdout trades, expectancy $2.617, PF inf — sample too small.
- `of_volume_profile_auction` (1h, taker): 2 holdout trades, expectancy $2.381, PF inf — sample too small.
- `of_vwap_mean_reversion` (1h, maker): 6 holdout trades, expectancy $0.219, PF 1.71 — sample too small.

### Key rows: walk-forward vs holdout and cost robustness

- `of_cvd_price_divergence` 1h maker: WF 58 trades, PF 0.738, net -$31.08, base cost avg -0.43%; HO 25 trades, PF 2.974, net +$51.64, base cost avg +0.86% (low 0.89 / high 0.80 / stress 0.69). Per symbol: BTCUSDT: WF 8 / HO 3 / HO net $5.73; ETHUSDT: WF 9 / HO 3 / HO net $-10.55; SOLUSDT: WF 10 / HO 5 / HO net $18.51; XRPUSDT: WF 12 / HO 5 / HO net $22.16; BNBUSDT: WF 10 / HO 5 / HO net $21.36; DOGEUSDT: WF 9 / HO 4 / HO net $-5.56. **Inconsistent across WF and holdout; not validated.**
- `of_oi_price_interaction` 15m maker: WF 60 trades, PF 1.19, exp +$0.355, net +$21.28, base cost avg +0.011% (high -0.25%, stress -0.71%); HO 33 trades, PF 1.697, exp +$1.160, net +$38.27, DD 2.41%, base cost avg +0.77% (high 0.58%, stress 0.26%). Per symbol: BTCUSDT: WF 9 / HO 6 / HO net $9.58; ETHUSDT: WF 11 / HO 9 / HO net $22.18; SOLUSDT: WF 11 / HO 7 / HO net $-6.84; XRPUSDT: WF 14 / HO 6 / HO net $18.40; BNBUSDT: WF 5 / HO 0 / HO net $0.00; DOGEUSDT: WF 10 / HO 5 / HO net $-5.05. **Most consistent candidate; still small sample, WF PF below 1.2 and WF stress costs negative.**
- `of_oi_price_interaction` 1h maker: WF 30 trades PF 0.75, HO 16 trades PF 1.22, net +$3.96, holdout base cost avg +0.07%, stress -0.02%. Marginal.
- Breadth is limited: `of_cvd_price_divergence` 1h maker is positive on 4/6 symbols (ETH and DOGE negative); `of_oi_price_interaction` 15m maker is positive on 3/6 symbols (BTC, ETH, XRP; SOL and DOGE negative; BNB had 0 holdout trades).

### Phase 14.5 v1 (5m) reference vs Phase 14.6 v2

| Strategy (v1 top) | OOS Trades | PF | Expectancy $ | Net PnL $ | Status |
|---|---:|---:|---:|---:|---|
| `of_funding_basis_dislocation` | 67 | 0.43 | -1.720 | -115.23 | INSUFFICIENT_DATA |
| `of_cvd_price_divergence` | 74 | 0.33 | -1.922 | -142.24 | INSUFFICIENT_DATA |
| `of_oi_price_interaction` | 1401 | 0.30 | -1.956 | -2741.03 | REJECTED_NO_EDGE |
| `of_volume_profile_auction` | 14 | 0.37 | -2.072 | -29.00 | INSUFFICIENT_DATA |
| `of_vwap_mean_reversion` | 92 | 0.33 | -2.232 | -205.33 | INSUFFICIENT_DATA |

- v1: 1,707 OOS trades on 5m, 0 positive strategies, cost-grid column blank due to bug A1.
- v2: 1,296 walk-forward trades + 741 holdout trades across 40 rows; overtrading is sharply reduced (v1 `of_oi_price_interaction` 1,401 trades in 5 days; v2 15m maker 60 WF + 33 holdout trades across 6 symbols). The Phase 14.5 loss pattern (tight 5m stops + 14 bps cost drag) is not repeated on 15m/1h, but the holdout sample is too short to prove an edge.

### Baselines on the untouched holdout (same 30% window, base costs)

| Timeframe | Baseline | Trades | Avg Net Return % | Avg Max DD % |
|---|---|---:|---:|---:|
| 5m | `buy_and_hold` | 6 | 0.096% | 0.17% |
| 5m | `flat` | 0 | 0.000% | 0.00% |
| 5m | `momentum` | 571 | -7.239% | 10.11% |
| 5m | `mean_reversion` | 511 | -11.631% | 12.09% |
| 5m | `random_entry` | 288 | -4.107% | 5.17% |
| 15m | `buy_and_hold` | 6 | 0.006% | 0.05% |
| 15m | `flat` | 0 | 0.000% | 0.00% |
| 15m | `momentum` | 201 | -2.732% | 4.92% |
| 15m | `mean_reversion` | 156 | -2.087% | 2.82% |
| 15m | `random_entry` | 92 | -0.376% | 1.59% |
| 1h | `buy_and_hold` | 6 | 0.004% | 0.05% |
| 1h | `flat` | 0 | 0.000% | 0.00% |
| 1h | `momentum` | 51 | -0.869% | 2.45% |
| 1h | `mean_reversion` | 36 | -0.187% | 1.07% |
| 1h | `random_entry` | 19 | 1.093% | 0.78% |

- 5m is shown as a reference on the same 14-day holdout; v2 strategies run on 15m and 1h.
- 1h `random_entry` was positive (+1.09% avg) on the 4.2-day holdout, a clear warning that short-window holdout performance can be luck.

## Tests

- New `tests/test_phase14_6_edge_redesign.py`: **13 passed** (cost-grid rows + numeric `cost_base_avg_return_pct`, causal 5m->15m/1h aggregation + no look-ahead, v2 regime calibration + non-degenerate regimes + stale-basis handling, v2 config bounds, HTF causal filter, holdout chronology, maker next-bar touch fill vs market, `LIVE_AUTHORIZED == UNREACHABLE`).
- Phase 14.5 tests: **6 passed**; combined Phase 14.3-14.6 suites: **74 passed** in 5.69 s.
- Full suite: **844 passed, 1 skipped, 0 failed** in 96.81 s (`PYTHONPATH=python python -m pytest tests/ -o addopts="" -q --disable-warnings`).

## Invariants and blockers

- `LIVE_AUTHORIZED = UNREACHABLE`; no exchange write calls, no API keys, no order path; Phase 14.3/14.4/14.5 reports untouched.
- Blockers: 14-day sample (1h holdout ~4.2 days, 16-34 trades on candidates); no walk-forward + holdout + stress-cost consistent edge; funding-basis strategy cannot be evaluated without fresh basis; L2/cross-venue strategies unavailable; maker fills assume touch with no queue model; WS opening-handshake timeouts (network path) remain a live-data reliability issue.
- Next step if continuing: extend Vision history to 60-90+ days, add 5m premiumIndexKlines for a causal basis, re-run frozen v2 configs without re-tuning, and apply DSR/PBO promotion gates before any paper eligibility.
