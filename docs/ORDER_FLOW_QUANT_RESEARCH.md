# ORDER-FLOW QUANT RESEARCH (Phase 4)

Module: `python/yq/research/orderflow.py` (`orderflow_v1`).

## 1. Footprint reconstruction (`build_footprint`)
- Input: normalized `aggTrade` events (`px`, `qty`, `aggressor`, `exchange_ts_ms`).
- Aggregation modes: `tick`, `time` (ms), `volume` (base qty), `range` (`high - low`).
- Per price bucket: `buy_vol`, `sell_vol`, `unknown_vol`, `total_vol`, `delta`, `trade_count`,
  diagonal buy/sell imbalance (`ratio >= imbalance_ratio`), stacked imbalance runs (`stacked_min`).
- Per bar: OHLC, POC, HHI volume concentration, trade intensity/sec, stacked flags.
- **Limitation:** Binance USD-M `aggTrade` aggregates fills sharing price & taking side every
  100 ms. It is **not** full individual order-level execution visibility.

## 2. Probabilistic absorption & liquidity (`detect_absorption_and_liquidity`)
- Combines aggressive volume ratio, low net price progress, rejection wick, delta/price
  divergence, and optional L2 top-5 depth replenishment/depletion.
- Outputs `probabilistic=True`, `score` in `[0,1]`, `confidence` capped (`0.75` max, lower
  without L2 snapshots), `raw_evidence`, `observation_window_ms`, `invalidation_conditions`.
- **Hard honesty rule:** `iceberg_quantity_estimated` is always `None`. Hidden/iceberg orders
  cannot be directly observed from aggregated L2 data and are never fabricated.

## 3. Signal validation (`validate_orderflow_signal`)
- Evaluates multi-horizon forward returns (`h1, h5, h10, h20`), hit rate, gross & net bps
  (subtracting round-trip transaction costs), t-statistic, MFE/MAE, persistence probability,
  and per-regime net bps breakdown.
- Flags `statistically_inconclusive=True` when `count < 30`.
- Correlation is never interpreted as causation; validate out of sample before promotion.
