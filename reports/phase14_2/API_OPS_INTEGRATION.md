# Phase 14.2 — API and Ops Center Integration

Date: 2026-12-23 (UTC)
Status: **VERIFIED (API live contract + Ops proxy smoke); UI not visually inspected in a browser**

## 1. Read-Only Research API

Added GET routes in `python/yq/api.py` backed by `python/yq/service.py`:

| Route | Purpose |
|---|---|
| `/api/research/features?symbol=SYM` | fused features, metadata, availability, quality, timings, provenance |
| `/api/research/regime?symbol=SYM` | 12-label order-flow regime, confidence, explanation codes |
| `/api/research/strategies?symbol=SYM` | 12 strategy specs, thresholds, evaluations |
| `/api/research/signals?symbol=SYM` | council verdict, accepted/rejected signals, contradictions, expiry |
| `/api/research/data-quality?symbol=SYM` | quality gate, freshness, provider state, storage read metadata |

Existing `/api/orderflow/status` and `/api/research/catalog` remain available. Symbol is
validated; invalid symbols return HTTP 400.

### Live contract check (`LIVE_RESEARCH.json` -> `api_checks`)

| Route | HTTP | Data mode | Notes |
|---|---:|---|---|
| `/api/research/features?symbol=BTCUSDT` | 200 | HISTORICAL | 179 features, 179 metadata entries, 90,442 bytes |
| `/api/research/regime?symbol=BTCUSDT` | 200 | HISTORICAL | 4,266 bytes |
| `/api/research/strategies?symbol=BTCUSDT` | 200 | HISTORICAL | 42,766 bytes |
| `/api/research/signals?symbol=BTCUSDT` | 200 | HISTORICAL | verdict NO_TRADE, 52,355 bytes |
| `/api/research/data-quality?symbol=BTCUSDT` | 200 | HISTORICAL | 42,302 bytes |
| `/api/orderflow/status` | 200 | — | 30,876 bytes |
| `/api/research/catalog` | 200 | — | 6,180 bytes |
| `/api/research/features?symbol=bad symbol!` | 400 | — | rejected |

All responses include `research_only=true` and `live_authorized="UNREACHABLE"`.
`data_mode` is `HISTORICAL` in the final run because the runtime was stopped before API
checks; during attached live calls it reported the same freshness-derived mode.

## 2. Ops Center Backend (`scripts/phase13_3_1_ops_integration.py`)

- Added `RESEARCH_ENDPOINTS` for the 5 research routes and `DATA_DISTINCTIONS` list.
- `/api/status` now includes:
  - `research`: bundle of the 5 endpoints for BTCUSDT (or `{"status":"NOT_AVAILABLE"}` if backend is down);
  - `data_distinctions`: the 6 data labels.
- Added direct proxy routes: `/api/research`, `/api/research/features`, `/api/research/regime`,
  `/api/research/strategies`, `/api/research/signals`, `/api/research/data-quality`,
  with symbol query forwarding.
- When the backend is unreachable, proxy returns `NOT_AVAILABLE` with the error; it never
  fabricates values.

### Smoke check

Started Ops Center on `127.0.0.1:8099` with backend unreachable:
- `/api/health` -> 200;
- `/` -> 200, contains `id="research"` and the 10-item research panel;
- `/api/research/features?symbol=BTCUSDT` -> 200 `{"status":"NOT_AVAILABLE", ...}`;
- `/api/status` -> keys include `research` and `data_distinctions`.

## 3. Ops Center Frontend (`desktop/ops_center/index.html`)

New Section G: **Order-Flow Research Engine — Regime / Signals / Data Quality**.

The 10 display items are implemented in `renderResearch`:
1. MCP provider status (`provider.status`, `provider_state`).
2. Symbol-wise feed health (Section E table + data quality `symbol_feed_health`).
3. Data freshness (`latest_event_age_ms`, quality warnings).
4. Feature availability (feature count, confirmed/inferred/proxy, per-group availability,
   missing/stale groups).
5. Current market regime (regime, confidence, explanation codes, conflicting features).
6. Strategy candidate status (verdict, active candidate count, candidate table).
7. Signal evidence (accepted signal table with confidence, R:R, expected net bps,
   reason codes, and feature evidence JSON).
8. Conflicting strategy outputs (contradiction list, correlated clusters, rejected table).
9. Data-quality warnings (score, status, gate pass, warnings, missing/stale groups).
10. Feature calculation latency (`feature_calc_ms`, `calc_latency_ms`, strategy/signal
    timings, per-group timings).

Data-mode labels are shown as distinct badges:
`LIVE PUBLIC MARKET DATA`, `HISTORICAL DATA`, `REPLAY DATA`, `SYNTHETIC DATA`,
`PAPER RESEARCH`, `UNAVAILABLE DATA`. The label comes from the backend `data_mode` /
`mode_label`; the UI never upgrades historical data to live.

JavaScript syntax verified with `node --check` (exit 0). The UI was **not opened in a
browser** in this session, so visual layout and interaction are not visually verified.

## 4. Limitations

- Section G defaults to BTCUSDT; the symbol input accepts other symbols and calls the
  Ops proxy endpoints.
- When the backend is not running, the panel shows `NOT_AVAILABLE`.
- Full live backend + browser visual verification remains a manual follow-up.
