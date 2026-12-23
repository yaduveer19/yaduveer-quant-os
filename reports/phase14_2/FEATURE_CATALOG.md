# Phase 14.2 — Feature Catalog

Date: 2026-12-23 (UTC)
Engine version: `orderflow_features_v1`
Catalog entries: **198**
Classifications: CONFIRMED 156, PROXY 36, INFERRED 6

## 1. Metadata Contract

Every catalog entry contains: `name`, `version`, `formula`, `inputs`, `output_type`,
`units`, `timeframe`, `warmup`, `missing_behavior`, `classification`, `group`.
The live `/api/research/features` response exposes per-feature metadata under
`feature_metadata`, plus `feature_group`, `availability`, `missing_groups`,
`stale_groups`, `inferred_features`, `proxy_features`, `confirmed_features`, and
per-group provenance (`venue`, `source`, `event_ts_ms`, `receive_ts_ms`, `data_mode`).

Classification rules:
- **CONFIRMED**: direct count/aggregation from provider payload fields.
- **INFERRED**: model estimate from behavior (e.g. absorption proxy, iceberg event count,
  exhaustion proxy, liquidity sweep score, queue pressure proxy).
- **PROXY**: derived approximation (e.g. session VWAP, microprice when book not crossed,
  higher-timeframe alignment, volume-profile POC/VAH/VAL from candles).

Missing data is `None` / omitted, never zero-filled. Missing/stale flags are emitted in
`quality.warnings` and the quality gate.

## 2. Groups and Counts

| Group | Catalog entries | Provider tool / source |
|---|---:|---|
| snapshot | 24 | `get_market_snapshot` |
| flow_series | 26 | `get_flow_series` |
| trades | 10 | `get_trades` / TRADE tape |
| orderbook | 17 | `get_order_book` |
| volume_profile | 14 | `get_volume_profile` |
| derivatives | 11 | `get_derivatives` |
| footprint | 5 | `get_footprint` |
| liquidations | 8 | `get_liquidations` |
| liquidation_levels | 8 | `get_liquidation_levels` |
| liquidity_heatmap | 3 | `get_liquidity_heatmap` |
| spot_perp_flow | 24 | `get_spot_perp_flow` |
| venue_comparison | 6 | `get_venue_comparison` |
| microstructure | 4 | `get_microstructure_events` |
| big_trades | 6 | `get_big_trades` |
| scan | 15 | `scan_markets` |
| price_context | 17 | existing Binance klines feature vector / MTF / volume profile |

Required scored MCP groups (14): snapshot (weight 1.0), flow_series (1.0), orderbook (0.9),
trades (0.8), volume_profile (0.8), derivatives (0.8), footprint (0.7), liquidations
(0.6), liquidity_heatmap (0.6), venue_comparison (0.6), spot_perp_flow (0.5),
liquidation_levels (0.5), microstructure (0.4), big_trades (0.4). `scan` is informational
and not scored. `price_context` is separate provenance and not scored.

## 3. Fusion Rules

- **Timestamp alignment**: each group is aligned to its latest valid event timestamp; the
  fusion cut is `as_of_ts_ms = min(now, latest valid event time)` for point-in-time views.
- **Look-ahead prevention**: events with `exchange_ts_ms > now` are excluded; tests verify
  future events do not change features.
- **Staleness**: group age is measured from local `receive_ts_ms`; stale groups are
  excluded from quality score and flagged.
- **Conflicts preserved**: provider quality flags (`SPOT_PERP_FLOW_STALE_DATA`,
  `INCOMPLETE_DATA`, etc.) are kept in group metadata and propagated to warnings.
- **Provenance**: every group gets a provenance record; Binance price context is kept
  separate from MCP order-flow data.
- **Deduplication**: dedupe by `event_id`; multi-symbol isolation enforced.
- **Order book safety**: when provider reports `cross_venue_crossed=true`, the engine
  sets `book_crossed=true`, uses provider OBI/depth-band imbalance, and sets
  `microprice`/`microprice_dev_bps` to `None`. No L3 claim is made.
- **TRADE tape expansion**: both `TRADE` store rows and raw `get_trades` rows become a
  trade tape for trade features.

## 4. Live Observed Features (BTCUSDT final run)

179 features returned; 179 catalog metadata entries; `missing_catalog_features=[]`.
Examples from the live response:
- `trade_count=50`, `trade_tape_intensity=50.0`, `trade_delta=-0.384273`,
  `trade_imbalance=-0.053512`, `trade_size_max=2.78`.
- `scan_last=47261.6`, `scan_buy_pct_5m=70.4`, `scan_obi=-0.29`,
  `scan_funding_8h_pct=0.0109`, `scan_oi_change_5m_pct=0.02`,
  `scan_notional_5m_usd=1,922,984,995`, `scan_live_venues=10/10`.
- `spot_perp_delta_imbalance_1m=0.998022`, `spot_perp_leader_1m=perp`,
  `spot_perp_agreement_1m=aligned`.
- `stream_age_s=633`, `scan_ready=True`.

Groups missing in the final BTC/ETH passes: `liquidation_levels` only (provider rows
lacked a valid timestamp and were marked `INVALID` in an earlier probe; the group was
correctly reported missing and not zero-filled).

## 5. Feature Latency (measured)

Single-record fusion over 64 real captured BTC events (162 features without price context
in benchmark): p50 1.1886 ms, p95 1.7947 ms, p99 2.0765 ms, 780.58 calc/s.
Per-group p95 (ms): total 1.6717, flow_series 0.2772, trades 0.2181, orderbook 0.1686,
volume_profile 0.0963, footprint 0.0806, venue_comparison 0.0597, spot_perp_flow 0.0556,
snapshot 0.0497, derivatives 0.0344, microstructure 0.0288, liquidity_heatmap 0.0173,
scan 0.0169, liquidations 0.0145, big_trades 0.0110.
