# Phase 14.2 — Test Report

Date: 2026-12-23 (UTC)

## 1. Full Suite Result

Command:

```
PYTHONPATH=python python -m pytest tests/ -o addopts="" -q --disable-warnings
```

Result: **770 passed, 1 skipped, 0 failed, 10 warnings in 87.04 s** (exit code 0).

Baseline before Phase 14.2: 749 collected, 741 passed, 7 failed, 1 skipped.
Changes: +22 Phase 14.2 tests, and 7 Phase 6 failures fixed. 741 + 7 + 22 = 770 passed.

## 2. Targeted Results

| Test file | Tests | Result |
|---|---:|---|
| `tests/test_phase14_2_orderflow_research.py` | 22 | 22 passed |
| `tests/test_phase6_research.py` | 31 | 31 passed |
| Combined targeted run | 53 | 53 passed, exit 0 |

Warnings observed: one Starlette/httpx deprecation warning from `TestClient`; existing
`PytestReturnNotNoneWarning` warnings from `tests/test_phase12.py`; no failures.

## 3. Phase 6 Failure Fix

The 7 failures were caused by hard-coded historical dates in the test fixture versus the
current system date (2026-12-23). `tests/test_phase6_research.py` now generates a
deterministic Parquet fixture for `PHASE6_FIXTURE_DATE="2026-12-21"` (BBO + TRADE BTCUSDT)
under a temporary `NORM_BASE` patched by a module-scoped fixture, with an autouse function
fixture. All 31 tests pass.

## 4. Phase 14.2 Test Coverage (22 tests)

- Hand-calculated features: flow series (CVD/delta/imbalance/momentum/divergence/sweep),
  order book (OBI/depth bands/spread/crossed-book safety), volume profile (POC/VAH/VAL/
  position), derivatives (OI/funding/basis/positioning), trades (volumes/imbalance/size/
  tape intensity), footprint (buy/sell row imbalance).
- Warmup, missing values, invalid values, stale groups, quality gate score clamp.
- Look-ahead prevention and duplicate removal.
- Multi-symbol isolation in fusion and service reads.
- Provenance and conflict preservation.
- 12 regime labels and edge cases (low quality -> UNKNOWN, conflict -> UNCERTAIN).
- 12 strategies: long/short symmetry, quality rejection, expiry, complete contract.
- Council: accepted signal, correlated hypotheses, contradictions, INSUFFICIENT_DATA.
- Storage write/query, DuckDB read, replay determinism, restart recovery.
- API contracts for all 5 endpoints and invalid symbol 400.
- Graceful shutdown and safety invariants (`research_only`, `LIVE_AUTHORIZED=UNREACHABLE`,
  no order execution).

## 5. Non-Test Verification Performed

- `python -m py_compile` on modified/new Python files: passed.
- Live verification script: `scripts/phase14_2_live_research.py`, `ok=true`, exit 0.
- Benchmark script: `scripts/phase14_2_benchmark.py`, `ok=true`, exit 0.
- Ops Center: `node --check` on inline JS (exit 0); Ops server smoke check passed with
  backend unavailable (see `API_OPS_INTEGRATION.md`).
- Browser UI testing was not performed.
