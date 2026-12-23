# Phase 14.5 Report — Binance Data Vision Backfill, Real Walk-Forward Validation & WS Hardening

Generated: 2026-12-23T22:00:00Z  
Status: **COMPLETE_NO_VALIDATED_EDGE**  
Safety: `LIVE_AUTHORIZED = UNREACHABLE` (strictly read-only public data and offline research)

## 1. Part A — WebSocket Reconnect Hardening (`evidence_factory.py`)
- **Root cause of Phase 14.4's 10 reconnects in 5m:** `_stream_endpoint()` was calling `await asyncio.to_thread(self.writer.maybe_flush)` inline inside the `ws.recv()` loop every 0.5s while `_flush_loop()` was already flushing in parallel, stalling frame drainage under `ping_interval=20, ping_timeout=20`.
- **Fix applied:** Removed redundant inline disk flush from `_stream_endpoint()`, enlarged `max_queue=8192`, relaxed client keepalive to `ping_interval=60, ping_timeout=45, close_timeout=2`, added jittered exponential backoff, and added a 20-entry `reconnect_reasons` diagnostic ring buffer.
- **Verification:** Covered by behavioral unit test in `tests/test_phase14_5_vision_walkforward.py` + all 25 existing Phase 14.4 tests passing (31 passed, 0 failed). Live 2m soak: `NOT_RUN`.

## 2. Part B — Fast Historical Order-Flow Backfill (`binance_vision.py`)
- Streamed public Binance USD-M Futures daily archives (`2026-12-17` to `2026-12-21`, 5 full days) for all 6 canonical symbols (`BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `XRPUSDT`, `BNBUSDT`, `DOGEUSDT`) directly into partitioned Parquet under `data/vision_history/` (gitignored) with atomic `manifest.json` + SHA-256 checksums.
- **Volume:** 1,440 real 5m order-flow bars per symbol (**8,640 total bars**) aggregated from tick-by-tick `aggTrades`, plus 1,440 `metrics_5m` OI rows per symbol and `funding` rows (with automatic fallback to local historical funding parquet when BTCUSDT REST timed out once).
- **Elapsed time:** 297.4 seconds total.
- **Provenance:** Strictly tagged `data_mode = HISTORICAL_BINANCE_VISION`. Live L2 orderbook (`orderbook`) and cross-venue quotes (`venue_comparison`) are explicitly marked `UNAVAILABLE_IN_VISION_ARCHIVE` and never fabricated.

## 3. Part C — Real 4-Fold Purged Walk-Forward Validation (`vision_walkforward.py`)
- Evaluated all 12 Phase 14.2 strategies across 4 chronological purged/embargoed folds (`purge=6`, `embargo=6`, `warmup=50`) with realistic costs (taker 5 bps, maker 2 bps, spread 1 bps, slippage 2 bps/side, 8h funding).
- **Total OOS trades executed:** **1,707** across 9 active strategies (2 strategies unavailable in Vision archives; `of_liquidity_sweep_reclaim` produced 0 OOS trades).
- **Honest Result:** **0 strategies** achieved positive net OOS PnL after realistic costs (`NO_VALIDATED_POSITIVE_EDGE`).
  - Top 5 by trade count:
    - `of_oi_price_interaction`: 1,401 trades, 19.3% WR, PF 0.30, Net **-$2,741.03** (`REJECTED_NO_EDGE`)
    - `of_vwap_mean_reversion`: 92 trades, 25.0% WR, PF 0.33, Net **-$205.33**
    - `of_cvd_price_divergence`: 74 trades, 28.4% WR, PF 0.33, Net **-$142.24**
    - `of_funding_basis_dislocation`: 67 trades, 35.8% WR, PF 0.43, Net **-$115.23**
    - `of_mtf_trend_continuation`: 43 trades, 20.9% WR, PF 0.33, Net **-$106.77**

## 4. Exact Diagnosis (Why All Active Strategies Lost After Costs)
1. **5m noise + tight stops + 14 bps round-trip cost drag:** Tight `1.0–1.2x ATR` stops with 10–20 min time exits on 5m bars get whipsawed repeatedly while paying taker+spread+slippage on every entry/exit.
2. **Hyperactive OI trigger:** `of_oi_price_interaction` triggered 1,401 trades in 5 days because `|oi_change_pct| >= 0.05%` fires on normal 5m noise.
3. **Regime gate starvation:** `DERIVATIVES_DRIVEN` dominated ~80% of 5m bars, blocking trend/momentum/breakout strategies (`of_momentum_continuation`: 6 trades, `of_volatility_breakout`: 1 trade).

## 5. Next Recommended Action
Before touching live capital (`LIVE_AUTHORIZED = UNREACHABLE` remains locked):
1. **Phase 14.6 (Strategy Edge Redesign on Higher Horizon / Maker-Oriented Execution):** Test 15m/1h holding horizons, wider structural stops (`2.0–3.0x ATR`), stricter OI/regime filters, and limit/maker entries on the already-downloaded Vision dataset (plus 30-day backfill) to see if any hypothesis achieves positive net OOS expectancy after costs.
2. **Phase 15 (Unified Windows Desktop App):** Integrate `desktop/` UI with Evidence Factory, Vision Walk-Forward Leaderboard, and Agent Harness Center so all diagnostics are visible in one native app.
