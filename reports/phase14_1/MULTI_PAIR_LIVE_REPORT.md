# Phase 14.1 — Multi-Pair Live Report

Checked: 2026-12-23

## Universe design

`python/yq/providers/orderflow_mcp/universe.py` implements `MarketUniverse`:

- Up to 15 configured pairs (`max_pairs: 15`) loaded from `config/orderflow.json`.
- Each pair has: canonical symbol, MCP symbol, market type, venue selector, `enabled` flag, optional filters (`min_notional_5m_usd`, `max_spread_bps`, `min_realized_vol_pct`, `require_oi`).
- Symbols are enabled/disabled by config only, never by code edits.
- `apply_discovery(list_markets)` marks pairs supported only if the live server lists them; unsupported pairs are marked `UNSUPPORTED` and never polled.
- Each symbol has independent subscription state, provider error state, data freshness, market quality, liquidity/spread metrics, feature readiness and error status (`runtime.py` per-symbol dict). One symbol failure does not stop the others.

## Configured universe (15 pairs)

| Symbol | Enabled by default | Discovery result |
|---|---|---|
| BTCUSDT | yes | supported |
| ETHUSDT | yes | supported |
| SOLUSDT | yes | supported |
| XRPUSDT | yes | supported |
| BNBUSDT | yes | supported |
| DOGEUSDT | yes | supported |
| HYPEUSDT | yes | supported |
| SUIUSDT | yes | supported |
| AVAXUSDT | no | supported |
| LINKUSDT | no | supported |
| ADAUSDT | no | supported |
| DOTUSDT | no | **unsupported** |
| LTCUSDT | no | **unsupported** |
| ATOMUSDT | no | **unsupported** |
| APTUSDT | no | **unsupported** |

Discovery summary (`LIVE_SMOKE.json`): checked 15, supported 11, unsupported 4 (`DOTUSDT`, `LTCUSDT`, `ATOMUSDT`, `APTUSDT`).

## Live multi-pair run (actual)

Run: `scripts/phase14_1_benchmark.py --seconds 30 --symbols BTC,ETH,SOL` against the local order-flow-mcp server (127.0.0.1:3333). Source: `BENCHMARK.json`.

| Symbol | Status | Events | Stored | Errors | Quality | Freshness at stop | Price | Spread (bps) | Open interest | Funding 8h % |
|---|---|---|---|---|---|---|---|---|---|---|
| BTCUSDT | HEALTHY | 21 | 21 | 0 | 0.914 | 1803 ms | 47304.9 | 0.02 | 405560 | 0.01048 |
| ETHUSDT | HEALTHY | 21 | 21 | 0 | 0.914 | 1790 ms | 1522.15 | 0.07 | 6635500 | 0.00408 |
| SOLUSDT | HEALTHY | 21 | 21 | 0 | 0.914 | 1060 ms | 59.08 | 1.69 | 36436000 | 0.00333 |

Per-symbol tool coverage (each symbol): `scan_markets` ×4, `get_market_snapshot` ×7, `get_order_book` ×4, `get_derivatives` ×3, `get_liquidations` ×3.

Totals for the bounded run: 63 events, 63 stored, 1.978 events/sec, 55 tool calls, 0 provider errors, 0 invalid, 0 duplicates, 0 dropped, 0 conflicts.

Smoke run (2 symbols): BTC mid 47266.4, 10/10 live perp venues; ETH mid 1521.22, 10/10 live perp venues.

## Limits and isolation behavior (tested)

- `max_requests_per_sec: 4.0`, `max_concurrency: 4`, tool polling intervals 10 s (snapshot), 15 s (order book), 30 s (derivatives, liquidations), 30 s (`scan_markets`); configurable.
- Provider limits: the server reports up to 20 watched markets; the runtime never exceeds 15 configured pairs and only watches discovered, enabled symbols.
- Unit tests cover: one symbol returning errors while others stay healthy; provider down marks symbols `DISCONNECTED`/`STALE` without crashing the runtime; runtime continues running.
- No subscription push of trades by the server: this phase uses bounded polling of read-only tools.

## Scope honest note

- Live-verified pairs in this phase: **3 of 15** (BTCUSDT, ETHUSDT, SOLUSDT). The other 5 default-enabled pairs (XRP, BNB, DOGE, HYPE, SUI) were only checked through live discovery (supported) and unit test universes; they were not all run live under the 3-minute tool-call limit.
- DOTUSDT, LTCUSDT, ATOMUSDT, APTUSDT are not listed by the server; they remain configured as disabled and marked unsupported after discovery. No symbol names were invented.

Status: **PARTIAL** (implementation VERIFIED; live run verified on 3 symbols; 15-pair full live soak not executed).
