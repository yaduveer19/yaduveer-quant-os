# Phase 14.2 — Regime Engine Report

Date: 2026-12-23 (UTC)
Model version: `regime_v2_orderflow`
Status: **IMPLEMENTED AND UNIT-VERIFIED; LIVE-VERIFIED ON CAPTURED MCP DATA (2 non-UNKNOWN labels)**

## 1. Labels (12)

`TRENDING_BULLISH`, `TRENDING_BEARISH`, `SIDEWAYS_RANGE`, `HIGH_VOLATILITY`,
`LOW_VOLATILITY`, `VOLATILITY_EXPANSION`, `VOLATILITY_CONTRACTION`, `LIQUIDITY_DRIVEN`,
`HIGH_ORDERFLOW_IMBALANCE`, `DERIVATIVES_DRIVEN`, `UNCERTAIN`, `UNKNOWN`.

`UNKNOWN` is returned when data is absent or quality score < 0.30. `UNCERTAIN` is returned
when trend and flow signals conflict and quality is acceptable. Each result includes
rule-based `confidence`, `explanation_codes`, `supporting_features`,
`conflicting_features`, `dimensions`, and `probability_note` (not a calibrated
probability).

## 2. Versioned Thresholds

| Threshold | Value |
|---|---:|
| `trend_ret_20_min` | 0.002 |
| `trend_ret_60_min` | 0.004 |
| `trend_score_min` | 0.4 |
| `vol_ratio_expansion` | 1.35 |
| `vol_ratio_contraction` | 0.7 |
| `atr_pct_high` | 1.5 |
| `atr_pct_low` | 0.3 |
| `realized_vol_high_pct` | 120.0 |
| `spread_bps_high` | 8.0 |
| `book_instability_high` | 0.5 |
| `liquidity_change_high` | 0.5 |
| `sweep_score_high` | 0.5 |
| `flow_score_high` | 0.25 |
| `volume_imbalance_high` | 0.35 |
| `oi_change_pct_high` | 0.5 |
| `funding_8h_pct_high` | 0.03 |
| `basis_bps_high` | 10.0 |
| `liq_imbalance_high` | 0.8 |
| `capacity` | 0.9 |

`REGIME_SUITABILITY` in `council.py` was extended with 10 new regime keys x 12 order-flow
strategy IDs; existing Phase 6 keys were left unchanged.

## 3. Unit Verification

Hand-fixture tests verify: empty features -> UNKNOWN; low quality (<0.30) -> UNKNOWN;
trend features -> TRENDING_BULLISH/HIGH_ORDERFLOW_IMBALANCE; trend/flow conflict ->
UNCERTAIN; all 12 labels are reachable through rule branches; explanation codes and
supporting/conflicting features are populated.

## 4. Live Results (final run)

| Symbol | Regime | Confidence | Explanation codes | Quality |
|---|---|---:|---|---:|
| BTCUSDT | LIQUIDITY_DRIVEN | 0.74 | liquidity stress codes from crossed/aggregated book | 0.9479 OK |
| ETHUSDT | DERIVATIVES_DRIVEN | (see LIVE_RESEARCH.json) | derivatives active / liquidation imbalance | 0.9479 DEGRADED |
| SOLUSDT | UNKNOWN | 0.0 | quality too low | 0.2813 DEGRADED |
| XRP/BNB/DOGE/HYPE/SUI | UNKNOWN | 0.0 | quality too low | 0.0 DEGRADED |

The earlier fresh-event pass produced `LIQUIDITY_DRIVEN` for ETH with confidence 0.8,
codes `LIQUIDITY_STRESS`, `BOOK_UNSTABLE`, `LIQUIDITY_CHANGE_LARGE`, `BOOK_CROSSED`.
The `BOOK_CROSSED` flag is expected because the provider aggregates venues and reports
`cross_venue_crossed=true`; it is preserved, not hidden.

## 5. Limitations

- Confidence is a rule score, not a calibrated probability.
- Regime labels are sensitive to event age; when the sample stream is old the engine
  correctly degrades to `UNKNOWN` or `HISTORICAL` mode rather than forcing a regime.
- No historical regime backtest or transition matrix has been validated yet.
