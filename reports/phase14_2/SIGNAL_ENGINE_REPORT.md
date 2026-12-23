# Phase 14.2 — Signal Engine Report

Date: 2026-12-23 (UTC)
Strategy engine: `orderflow_strategies_v1`
Council wrapper: `orderflow_council_v1`
Status: **VERIFIED (unit + live read-only)**

## 1. Signal Contract

Every strategy evaluation returns:
`strategy_id`, `strategy_version`, `threshold_set_version`, `status`
(`CANDIDATE`, `REJECTED_BY_QUALITY`, `NO_SIGNAL`, `EXPIRED`, etc.), `direction`
(`LONG`/`SHORT`/`NONE`), `confidence_score`, `reward_risk_estimate`, `expected_net_bps`,
`reason_codes`, `inferred_features_used`, `feature_evidence`, `entry/stop/take-profit`
levels where applicable, `expires_at_ms`, `data_mode`, `provenance`, `research_only=true`,
`live_authorized="UNREACHABLE"`, `order_execution=false`.

## 2. Council Rules

- Accepts only valid candidate signals whose data quality gate passes and that are not
  expired.
- Detects direct LONG/SHORT contradictions; conflicting hypotheses are kept in
  `contradictions` and the verdict becomes `NO_TRADE` / `UNCERTAIN` as applicable.
- Groups correlated hypotheses into clusters (`correlated_hypotheses`) to avoid
  over-counting.
- Never forces a trade: no candidates -> `NO_TRADE` (or `INSUFFICIENT_DATA` when the
  quality gate fails).
- Confidence is an uncalibrated research score.
- Outputs `council_version`, `verdict`, `direction`, `confidence`, `active_strategies`,
  `accepted_signals`, `rejected_signals`, `contradictions`, `correlated_hypotheses`,
  `signal_expiry_ms`, and rationale.

## 3. Live Council Outputs (final run)

| Symbol | Regime | Verdict | Direction | Active | Accepted | Contradictions | Latency |
|---|---|---|---|---|---:|---:|---:|---:|
| BTCUSDT | LIQUIDITY_DRIVEN | NO_TRADE | NONE | 0 | 0 | 0 | (see `LIVE_RESEARCH.json`: all five calls 774 ms) |
| ETHUSDT | DERIVATIVES_DRIVEN | NO_TRADE | NONE | 0 | 0 | 0 | 488 ms all five calls |
| SOLUSDT | UNKNOWN | INSUFFICIENT_DATA | NONE | 0 | 0 | 0 | 312 ms all five calls |
| XRP/BNB/DOGE/HYPE/SUI | UNKNOWN | INSUFFICIENT_DATA | NONE | 0 | 0 | 0 | 270–302 ms all five calls |

BTC and ETH reasons: `NO_CANDIDATE_SIGNALS` (all 12 rejected by data-quality or input-age
gates). SOL and the five scan-only pairs: `DATA_QUALITY_GATE_FAILED`.

All eight symbol signal responses had `research_only=true`, `live_authorized="UNREACHABLE"`
and no order-execution fields (`safety_checks.all_symbol_signal_responses_research_only=true`).

## 4. Unit Verification

Tests cover:
- accepted signal populated with direction, confidence, R:R, expected net bps, expiry;
- signal expiry detection;
- quality-gate rejection;
- council acceptance, correlation clustering, contradiction detection;
- `INSUFFICIENT_DATA` on missing data;
- complete signal contract and research-only invariants.

## 5. Limits

- No calibration of confidence to win rate.
- No paper fill simulation or PnL for order-flow signals yet; cost assumption is a fixed
  14 bps round-trip input check only.
- The council is deterministic and rule-based; no LLM is in the hot path.
