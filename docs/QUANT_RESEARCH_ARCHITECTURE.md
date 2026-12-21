# QUANT RESEARCH ARCHITECTURE (Phase 4)

Status: implemented in `python/yq/research/` (schema `0.4.0`, calc `quant_research_v4.0`).

## Layered separation

| Layer | Module | Responsibility | Order authority |
|---|---|---|---|
| A. Market Data & Provenance | `contracts.py`, `storage.py`, `ws_connector.py` | Versioned envelopes, `ExecutionMode` enum (`LIVE_AUTHORIZED` blocked), provenance validation, mode-mixing check | None |
| B. Feature Engineering | `features.py`, `quant.py`, `microstructure.py` | Pure, causal price/return/vol/drawdown, L2 book, trade-flow, VWAP/profile, statistical features | None |
| C. Statistical Research & Order Flow | `orderflow.py`, `validation.py` | Footprint aggregation, probabilistic absorption, signal forward-return validation, leakage/PBO/DSR | None |
| D. Market Regime | `regime.py` | Deterministic rule-based regime engine (`regime_v1`) + Bayesian Markov candidate | None |
| E. Strategy Research | `strategies.py` | Common `StrategySpec`/`StrategySignal` interface, 10 strategies, strict closed-bar MTF | None |
| F. Strategy Council | `council.py` | Evidence/calibration/OOS/redundancy-weighted aggregation, abstention rules | None |
| G. Portfolio Research | `portfolio.py` | Exposure, correlation, HHI, vol, funding, stress, inverse-vol, fractional Kelly, challenge simulator | None |
| H. Deterministic Risk | `risk.py` | Independent fail-closed veto, sizing, leverage/slippage/funding/book/manual-lock gates | Veto authority only |
| I. Backtesting & Replay | `backtest.py`, `replay.py` | Causal candle baseline, L2 fill estimate, cost/funding/impact/partial-fill/gap-stop simulation | None |
| J. ML & Model Validation | `ml.py` | Baseline-first sklearn pipeline, Platt calibration, Brier/ROC-AUC/ECE, PSI/KS drift, JSON registry | None |
| K. Execution Readiness | `execution_readiness.py` | Locked contracts, order state machine, idempotency, precision check, reconciliation, blockers | Strictly locked |

## Isolation invariants
1. Research modules never transmit exchange orders or read secrets.
2. Every output carries venue, symbol, market type, source, event/receive/feature timestamps, data quality, data mode, schema version, and calc version.
3. `HISTORICAL`, `REPLAY`, `PAPER`, `TESTNET`, and `LIVE_LOCKED` are reachable; `LIVE_AUTHORIZED` raises `PermissionError`.
4. Only the installed lightweight stack is used (`numpy`, `pandas`, `scipy`, `scikit-learn`, `duckdb`, `pyarrow`). No Kafka, Kubernetes, PyTorch, or forced Rust rewrite.
