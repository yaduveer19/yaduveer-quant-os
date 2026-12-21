# AGENT CATALOG (Phase 1)

The live registry lives in `python/yq/agents.py` (`AGENT_REGISTRY`, 35 entries) and is shown on the
Agent Swarm screen. Status is honest:

| Range | Group | Phase 1 status |
|---|---|---|
| 1-6 | Data agents | 1 Binance ACTIVE (REST), 2 Bybit ACTIVE (cross-check), 5 Deribit PARTIAL (index only), 3 OKX code ready but unreachable from this network, 4 Hyperliquid PLANNED, 6 Vendor PLANNED |
| 7-19 | Analysis agents | 7, 9-13, 15-19 ACTIVE (REST snapshot basis); 8 footprint PARTIAL (candle taker-buy proxy); 14 options/GEX FORMULAS_ONLY (no chain feed) |
| 20-26 | Strategy agents | 20-25 ACTIVE (deterministic rules); 26 statistical/arb PLANNED |
| 27-35 | System agents | 27 council ACTIVE, 28 portfolio PARTIAL, 29 risk ACTIVE, 30 execution PAPER_ONLY, 31 reconciliation NOT_APPLICABLE_PAPER, 32 performance ACTIVE, 33 model drift PLANNED, 34 research HOOK_ONLY (offline), 35 security/audit ACTIVE |

Rules: no LLM in the tick-to-order path; missing inputs -> ABSTAIN; agent output is evidence, never an order;
the Risk Engine (agent 29) has the final veto.
