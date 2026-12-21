# PHASE 2 REPORT — event-driven public market data plane

Date: 2026-12-21. Scope: Phase 2 (project brief) only — WebSocket-first market data over
official Binance USD-M Futures public streams, L2 book, microstructure/flow features,
Parquet + DuckDB storage, deterministic replay, data quality, agent integration, API/UI,
tests, docs. No Phase 3 work was started. Awaiting user approval before Phase 3.

**Git:** implementation + docs commit `b918ccb` ("Phase 2: event-driven public market
data plane ...") on `main`; this report is a follow-up docs-only commit directly on top
(see `git log --oneline -3`). Nothing was pushed. Working tree was clean after the
report commit.

**Status in one line:** the Phase 2 backend, tests, live 30 s public-stream smoke, replay
determinism check and headless app run all pass; the desktop UI changes are served by
HTTP and pass JS syntax check, but were **not** visually inspected in a browser.

## 1. Official sources used (public, read-only, no keys)

| Purpose | Official URL |
|---|---|
| WS connect, routed `/public` + `/market` paths, limits | https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/Connect |
| WS stream payloads | https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams |
| Local order book rules | https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/How-to-manage-a-local-order-book-correctly |
| REST depth snapshot + weights | https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api |
| General info / limits | https://developers.binance.com/docs/derivatives/usds-margined-futures/general-info |

Live endpoints used: `wss://fstream.binance.com/public/stream?streams=...` (depth@100ms,
bookTicker), `wss://fstream.binance.com/market/stream?streams=...` (aggTrade,
markPrice@1s), `GET https://fapi.binance.com/fapi/v1/depth`. No API key, no private
endpoint, no order endpoint, no vendor data, no reverse engineering. Full notes:
`PHASE2_DATA_SOURCE_RESEARCH.md`.

## 2. Architecture changes

- **Before (Phase 1):** REST polling snapshots (scan every 30 s; terminal on demand) ->
  features -> agents/council -> risk -> paper -> SQLite ledger -> FastAPI -> dashboard.
- **After (Phase 2):** the same app plus an additive streaming data plane:

```
Binance USD-M public WS (2 connections, 24 streams for 6 symbols)
  -> BinanceFuturesWSConnector (asyncio; parse/normalize/raw capture; backoff+jitter; 24 h rotation)
  -> MarketDataRuntime (thread + event loop; bounded asyncio.Queue 20000; single processor)
       -> LocalOrderBook (Decimal L2, official U/u/pu sync, EMPTY/SYNCING/VALID/INVALID, resync)
       -> TradeWindow (aggTrade aggressor from exchange flag; 1s/5s/60s delta, CVD)
       -> microstructure_v1 features (microprice, OBI 5/20, weighted imbalance, gaps, OFI, rate)
       -> DataQualityMonitor (states/reasons/TTL flags; latency p50/p95/p99)
       -> storage fan-out (non-blocking) -> MarketDataStore (single writer, Parquet norm+raw, DuckDB reads)
       -> REST snapshot resync, persisted as BOOK_SNAPSHOT for replay
  -> /api/stream/status, /api/stream/symbol, /api/storage/status, /api/state
  -> agents.build_features overlay (HEALTHY only) -> Signal Council -> Risk Engine (fail-closed)
  -> Terminal Live Stream card + Data screen Stream / per-symbol / Storage / DQ cards
```

- Single venue (Binance USD-M), aggregated **L2 only** (never L3), max 6 symbols.
- Runtime starts only when `stream.enabled=true` AND `start_loop`/`start_stream`; a
  disabled config is never overridden; `start_stream=False` suppresses an enabled config.
  Without a runtime the Phase 1 REST path and labels (`rest_snapshot`) are unchanged.
- Healthy stream overrides REST book/flow in `build_features`; any non-HEALTHY state sets
  `has_book=False` and adds `DATA_QUALITY_GATE` + `STREAM_<status>` to agent/council
  rationale (fail-closed). Provenance + calc version are attached to features, proposals
  and council decisions; registry is v1.1.
- Schema/envelope `0.2.0`; app version `0.2.0-phase2`; calc versions `microstructure_v1`,
  `tradeflow_v1`, `agents_v1.1+microstructure_v1`.
- Storage is additive to SQLite: Parquet under `data/market/norm` and `data/market/raw`,
  DuckDB queries capped at 256 MB, read-only readers never prune.
- Replay (`REPLAY - NOT LIVE`) runs recorded events through the same book/trade/feature
  code and returns a SHA-256 feature digest.

## 3. Files created / modified

**New backend modules (`python/yq/`, 4,143 lines):** `orderbook.py` (364),
`microstructure.py` (332), `tradeflow.py` (249), `dataquality.py` (445), `storage.py`
(1,050), `replay.py` (360), `ws_connector.py` (550), `market_runtime.py` (793).

**New tests + helpers (`tests/`, 1,802 lines):** `p2_helpers.py`, `test_microstructure.py`
(21 tests), `test_ws_connector.py` (8), `test_dataquality.py` (9),
`test_storage_replay.py` (10), `test_market_runtime.py` (7), `test_stream_api.py` (4),
`test_live_smoke.py` (1, opt-in via `YQ_RUN_LIVE_SMOKE=1`).

**New script:** `scripts/phase2_live_smoke.py` (240 lines) — opt-in read-only 30 s live
capture + measurements, writes `docs/PHASE2_SMOKE_RESULTS.json`, uses a temp store.

**New docs:** `PHASE2_DATA_SOURCE_RESEARCH.md`, `WEBSOCKET_ARCHITECTURE.md`,
`ORDER_BOOK_RECONSTRUCTION.md`, `MARKET_DATA_STORAGE.md`, `DATA_QUALITY_SPEC.md`,
`EVENT_REPLAY_SPEC.md`, `PHASE2_SMOKE_RESULTS.json`, this report.

**New in `docs/`?** No other new docs; existing docs updated: `README.md`,
`ARCHITECTURE_MASTER.md`, `MARKET_DATA_SCHEMA.md`, `DATA_SOURCE_CATALOG.md`,
`DEVELOPMENT_ROADMAP.md`, `PHASE_STATUS.md`, `DECISIONS.md` (D-023..D-030).

**Modified code/config:** `python/yq/agents.py` (registry v1.1, stream overlay,
provenance, council gate), `service.py` (optional runtime start, `enrich_snapshot`,
book view from stream, state `stream`/`storage`, shutdown), `api.py` (3 new endpoints),
`core.py` (schema `0.2.0`), `exchange.py` (`binance_depth_snapshot`), `__init__.py`
(version), `config/default.json` (`stream` block), `requirements.txt` (pins
`websockets==15.0.1`, `duckdb==1.5.4`, `pyarrow==24.0.0`), `desktop/index.html`,
`desktop/app.js`, `desktop/styles.css`, `scripts/run_checks.sh` (comment only).

No new frameworks were introduced; WS/Parquet/DuckDB libraries were already in the
Phase 1 pinned dependency list. No keys or secrets were added (secret scan: clean).

## 4. Features delivered

| # | Feature | Where | Verified by |
|---|---|---|---|
| 1 | Routed Binance USD-M public WS, 2 combined connections, 4 stream types × 6 symbols (24 streams), raw capture, normalization, per-connection error containment | `ws_connector.py` | 8 unit tests; live smoke (2/2 CONNECTED, 28,005 msgs) |
| 2 | Reconnect backoff + jitter, 24 h rotation, recv timeout, malformed-frame handling | `ws_connector.py` | unit tests (fake connections) |
| 3 | L2 book: Decimal levels, official `U/u/pu` bridge, `pu` chaining, zero-qty removal, absent-level ignore, crossed/unsorted/negative checks, bounded levels | `orderbook.py` | 21 microstructure + runtime tests; live: all 6 books VALID, 0 gaps |
| 4 | Gap -> INVALID -> rate-limited REST resync -> buffer replay; snapshot persisted as `BOOK_SNAPSHOT` | `market_runtime.py` | runtime tests; live replay of recorded data rebuilt 6/6 VALID books |
| 5 | Microstructure `microstructure_v1` (mid, spread, microprice + dev, OBI 5/20, weighted imbalance 20, depth 5/20, liquidity gaps, OFI last/20-step/cumulative, update rate) | `microstructure.py` + runtime | 21 tests; live values present in snapshot |
| 6 | Trade flow `tradeflow_v1` (exchange-flag aggressor, 1s/5s/60s windows, delta, CVD, intensity, ratio, trade dedupe/gap counters) | `tradeflow.py` | unit + runtime tests; live flow/CVD in snapshot |
| 7 | Data quality: CONNECTING/HEALTHY/DEGRADED/STALE/DISCONNECTED/INVALID, reasons, TTL flags, global malformed counter, overflow counters, latency trackers (bounded 20,000 samples, p50/p95/p99) | `dataquality.py`, runtime | 9 DQ tests; live DQ HEALTHY |
| 8 | Storage: single writer thread, bounded queues, Parquet `norm/event_type/venue/symbol/date` + `raw/venue/date`, `.tmp` + atomic rename, recovery/quarantine, bounded dedupe, retention prune (writer only), disk guard, status API | `storage.py` | 10 storage/replay tests; live: 28,936 events, 0 drops |
| 9 | Deterministic replay with SHA-256 feature digest, `REPLAY - NOT LIVE`, speed-independent output | `replay.py` | tests; live: 29,003 events, identical digest on 2 runs |
| 10 | Agent integration: registry v1.1, provenance/calc version, HEALTHY override, `DATA_QUALITY_GATE` + `STREAM_<status>`, REST path unchanged without runtime | `agents.py` | existing + runtime/API tests; live running overlay |
| 11 | Runtime + service + API: optional start gating, `/api/stream/status`, `/api/stream/symbol`, `/api/storage/status`, state `stream`/`storage`/`scan.stream` | `market_runtime.py`, `service.py`, `api.py` | 4 stream API tests; live HTTP checks |
| 12 | UI: Terminal Live Stream card + book hint + recent trades; Data screen Stream, per-symbol feed, Storage, DQ incidents cards | `desktop/*` | `node --check` OK, assets served HTTP 200; **not visually reviewed** |

## 5. Test results (executed 2026-12-21)

Command: `bash scripts/run_checks.sh` → exit 0, "ALL CHECKS PASSED".

| Check | Result |
|---|---|
| Phase 0 formula checks | All passed (28/28) |
| Python `pytest` (offline) | **100 passed, 1 skipped** (101 collected; exit 0; 27.24 s in a direct run). Skipped = `test_live_smoke.py` (opt-in). |
| Rust `cargo test --workspace` | **10 passed** (3 + 3 + 4) |
| Opt-in live pytest `YQ_RUN_LIVE_SMOKE=1 ... tests/test_live_smoke.py` | **1 passed** (BTCUSDT HEALTHY + VALID book; 94 events, 0 dropped, 0 gaps, 0 resyncs) |
| `node --check desktop/app.js` | JS syntax OK |
| Secret scan over all changed/new text files | No hits (keys/tokens/private keys/cloud keys) |

Test breakdown: Phase 1 tests 41 (agents 6, api 3, backtest 5, paper 6, quant 12, risk 9);
Phase 2 new tests 60 (dataquality 9, live smoke 1, market runtime 7, microstructure 21,
storage/replay 10, stream API 4, WS connector 8).

Regression/compat notes: all 41 Phase 1 tests still pass unchanged; new tests use
`asyncio.run` (no `pytest_asyncio` dependency); tests never touch the network.

## 6. Live public smoke results (real data, 30.28 s, 6 symbols, read-only)

Command: `.venv/Scripts/python.exe scripts/phase2_live_smoke.py --seconds 30` → exit 0.
Raw JSON: `docs/PHASE2_SMOKE_RESULTS.json`. Environment: Windows 11, Python 3.14.5,
8 logical CPUs, 5.83 GB RAM. Temp store auto-deleted after the run.

**Stream health**

| Metric | Value |
|---|---|
| Overall status / data mode | `HEALTHY` / `LIVE_PUBLIC_STREAM` |
| Connectors | `public` CONNECTED (27,187 msgs, 12 streams, 0 errors/reconnects); `market` CONNECTED (818 msgs, 12 streams, 0 errors/reconnects) |
| Symbols HEALTHY at end | 6/6: BTCUSDT, ETHUSDT, SOLUSDT, XRPUSDT, BNBUSDT, DOGEUSDT |
| Book status | 6/6 `VALID`; sequence gaps 0; resyncs 0; duplicate/invalid levels 0 |
| Samples with all 6 symbols HEALTHY | 87% (first samples were during initial sync) |
| WebSocket messages | 28,005 in 30.28 s = **924.87 msg/s** |
| Events processed | 28,001 = **924.74 events/s** |
| Malformed / duplicates / dropped / queue overflow | 0 / 0 / 0 / 0 |
| Max runtime queue depth observed | 0 (of 20,000) |
| Event mix (replay `by_type`) | BBO 26,388 · BOOK_DELTA 1,745 · TRADE 672 · MARK_PRICE 192 · BOOK_SNAPSHOT 6 |

**Per-symbol snapshot at end of smoke** (prices are a 30 s snapshot, not live now):

| Symbol | Feed / Book | Best bid / ask | Spread bps | OBI(20) | Levels bid/ask | Trades | Delta 60s (=CVD) | Feed age ms |
|---|---|---|---|---|---|---|---|---|
| BTCUSDT | HEALTHY / VALID | 44,793.6 / 44,793.7 | 0.0223 | −0.0291 | 1,689 / 1,845 | 316 | −21.233 | 502 |
| ETHUSDT | HEALTHY / VALID | 1,476.52 / 1,476.53 | 0.0677 | −0.5491 | 1,558 / 1,632 | 156 | −333.269 | 448 |
| SOLUSDT | HEALTHY / VALID | 57.11 / 57.12 | 1.7509 | +0.0550 | 1,000 / 1,005 | 56 | −2,164.67 | 450 |
| XRPUSDT | HEALTHY / VALID | 0.7495 / 0.7496 | 1.3341 | +0.1869 | 1,001 / 1,003 | 51 | −25,965.0 | 496 |
| BNBUSDT | HEALTHY / VALID | 438.74 / 438.75 | 0.2279 | −0.1974 | 1,000 / 1,016 | 35 | −36.18 | 452 |
| DOGEUSDT | HEALTHY / VALID | 0.04742 / 0.04743 | 2.1086 | +0.0286 | 999 / 1,001 | 24 | −114,032.0 | 506 |

**Latency — p50 / p95 / p99 (ms)** (bounded 20,000-sample trackers; n=20,000 each)

| Stage | p50 | p95 | p99 | mean | max |
|---|---|---|---|---|---|
| `feed_exchange_to_receive` (receive − exchange event time) | **443.0** | **748.0** | **780.0** | 492.3 | 897.0 |
| `processing` (dequeue → state updated) | **0.01** | **1.66** | **4.58** | 0.375 | 350.3 (single outlier) |
| `exchange_ts_delay` (age at ingestion) | **462.0** | **796.0** | **911.0** | 529.8 | 1,070.0 |

**CPU / RAM (process, sampled every 1 s, 23 samples; single Python process)**

| Metric | Value |
|---|---|
| RSS mean / peak | **157.46 MB / 170.31 MB** |
| Process CPU mean / peak (psutil, 100% = one logical core) | **83.23% / 115.4%** (≈ 0.83–1.15 of one core out of 8 logical CPUs; machine 5.83 GB RAM) |

**Storage (same 30 s run)**

| Metric | Value |
|---|---|
| Status | `HEALTHY`, schema `0.2.0` |
| Normalized events written / raw frames written | 28,936 / 28,460 |
| Batches / files / dataset size | 60 / 1,092 / 15.202 MB |
| Bytes per normalized event | ≈ 550.2 |
| Dropped / duplicates / errors | 0 / 0 / 0 |
| Storage queue pending at end | 36 of 50,000 (0.07%) |
| Batch write latency p50 / p95 / p99 | 199.68 / 757.93 / 1,969.87 ms (n=60 batches; includes Parquet compression of many partition groups) |

**Replay determinism (recorded smoke dataset, replayed twice read-only via DuckDB)**

| Metric | Value |
|---|---|
| Events replayed | 29,003 (matches "recorded_events") |
| Digest run 1 / run 2 | `97d521e6dec8a41bdfbbd6239ec09de372484c438b406054bc3e033eb77f9ee5` (identical) |
| Label / mode / source | `REPLAY - NOT LIVE` / `REPLAY` / `replay` |
| Feature snapshots | 2,386 |
| Wall duration run 1 | 7,180 ms (≈ 4,040 events/s including Parquet/DuckDB read) |
| Book gaps / resync requests / trade gaps | 0 / 0 / 0 |
| Invalid / missing-ts / out-of-order events | 0 / 0 / 0 |
| Final book status | `VALID` for all 6 symbols |

## 7. Headless app server verification (real app, port 8792)

Command: `PYTHONPATH=python YQ_DATA_DIR=data/verify/data .venv/Scripts/python.exe
desktop/launcher.py --headless --port 8792`, then HTTP requests. Server stopped and
temp data removed afterwards.

| Request | Result |
|---|---|
| `/api/health` | 200 — `ok: true, version 0.2.0-phase2, mode PAPER, live_locked true` |
| `/api/state` | 200 — includes `stream` (enabled/running/HEALTHY/LIVE_PUBLIC_STREAM), `storage`, `config_public.stream` |
| `/api/stream/status` | 200 — overall `HEALTHY`, running true, 6/6 symbols HEALTHY, books VALID |
| `/api/stream/symbol?symbol=BTCUSDT` | 200 — book/features/flow/recent trades + flattened fields + provenance |
| `/api/storage/status` | 200 — storage `HEALTHY`, schema 0.2.0 |
| `/api/stream/symbol?symbol=bad%20symbol!` | 400 — invalid symbol message |
| `/` , `/static/app.js`, `/static/styles.css` | 200 / 200 (78,981 bytes) / 200 (16,585 bytes) |

Honest observations from this run:

- At the ~15 s check, the stream showed `CONNECTING` / books `EMPTY` (trades + BBO were
  already flowing), while the REST snapshot provider was slow to get all six depth
  snapshots and the scan's REST klines tasks also logged `TimeoutError`. By the next
  check (~35 s) all 6 symbols were `HEALTHY` with `VALID` books, 0 gaps, 0 resyncs,
  overall `HEALTHY`. So cold-start sync can be delayed by bad network moments on
  `fapi.binance.com`; the runtime retries automatically. This is reported as a real
  limitation, not hidden.
- In the earlier app run before the flattened-field fix, `/api/stream/status` showed
  feed latency p50 ~392 ms, p95 ~604 ms, p99 ~670 ms (14,000+ msgs) once connected.
- The UI was **not** clicked through in a browser in this phase; only HTTP asset checks
  and `node --check` were done. Visual state of the new cards is unverified.

## 8. Bugs found during live verification and fixed

| Bug | Fix | Regression coverage |
|---|---|---|
| Runtime crashed on start with a real connector: `'MarketDataRuntime' object has no attribute '_connector'` (mock tests use `start_connector=False`) | `_main` now calls `self.connector.run()` | new unit test with a stub connector exercising `start_connector=True` + watchdog state mapping |
| All WS handshakes timed out (`fstream.binance.com` IPv6-first stall) | `happy_eyeballs_delay=0.25, interleave=1` in `websockets.connect`; measured handshake ~1 s | live smoke + opt-in pytest |
| Replay of live-recorded session had no initial snapshot → books stayed EMPTY | runtime persists each applied REST snapshot as `BOOK_SNAPSHOT`; replay rebuilt 6/6 VALID books | storage/replay tests + live smoke replay |
| `/api/stream/symbol` lacked flattened fields read by the terminal stream panel | `symbol_snapshot` merges summary fields (`best_bid`, `spread_bps`, `microprice`, `obi_*`, `buy/sell_volume`, `trade_delta`, `trade_count`, `update_rate_per_sec`, `last_update_id`, `sequence_gaps`, `book_resyncs`, ...) | runtime snapshot test assertions |
| Book could be crossed/unsorted yet report ready; negative `bookTicker` qty accepted; malformed frames with no symbol not in DQ totals; read-only store could prune | `get_book_status` INVALID on crossed/unsorted, `compute_book_features` all-null on any flag; reject invalid BBO; global malformed counter; prune only when `start_writer=True` | microphone/DQ/storage tests |

## 9. Known limitations (honest)

- **Not an edge, not live-ready.** Research/paper only; live trading remains hard-locked.
  Phase 2 is data infrastructure. No profitability claim, no ML, no calibration.
- **Single venue, aggregated L2.** Binance USD-M only. Depth is market-by-price at 100 ms;
  no L3, no queue position, no iceberg detection. `aggTrade` is aggregated trade data.
- **Network-bound latency from this machine.** Feed p50 ~443 ms / p99 ~780 ms (includes
  local-vs-exchange clock offset; measured as `receive_ts − exchange_ts`). Local
  processing p50 0.01 ms / p99 4.58 ms (one 350 ms scheduling outlier in the smoke).
- **CPU / file-count overhead.** ~83% mean of one core at ~925 msg/s with storage + raw
  enabled; `bookTicker` = ~94% of messages; 2 s flushes create many small Parquet files
  (1,092 in 30 s). Mitigations (optional bookTicker, larger batches, compaction) are
  noted but were not implemented in Phase 2.
- **Cold-start resync depends on `fapi.binance.com`.** Intermittent stalls were observed
  (one 24 s timeout in a probe; one ~20 s cold start in the app run, alongside scan
  klines timeouts). Snapshot limit 1000; no independent HTTP timeout tuning yet.
- **No real-disconnect drill.** Reconnect/backoff/gap/resync are unit-tested with fake
  frames/connections; no forced live disconnect was run during the 30 s smoke.
- **Storage limits.** Bounded in-memory dedupe cache (best-effort across restarts/no
  compaction), no file checksums, single-process single writer only, default retention
  7 days / 2 GB, no `FEATURE_SNAPSHOT` persistence to Parquet (digest computed from
  recorded inputs), no hourly sub-partitions.
- **Replay limits.** No network resync during replay (only recorded `BOOK_SNAPSHOT`
  repairs a gap); no strategy/agent replay in Phase 2; replay reads via DuckDB in batches
  (~4,040 events/s on this machine including Parquet read).
- **DQ limits.** Percentiles are over the latest 20,000 samples per stage; malformed
  frames without a symbol only raise the global counter; flags expire after 15 s so a
  trickle of bad frames can flicker HEALTHY/DEGRADED while counters stay cumulative.
- **UI not visually reviewed** (see section 7). Phase 1 limits remain (Tauri not built,
  Rust crates are reference-only and not wired to runtime, no ML/LLM in the loop).
- **Phase 3 not started.** No Bybit/OKX/Hyperliquid/Deribit streaming, no compaction or
  dataset export tooling, no research pipeline.

## 10. Run instructions

From `C:\Users\nishant yadav\yaduveer-quant-ai`:

```bash
# 1. Offline checks: formula checks + pytest (live smoke skipped) + Rust tests
bash scripts/run_checks.sh

# 2. App with live public stream runtime (default stream.enabled=true)
.venv/Scripts/python.exe desktop/launcher.py --headless --port 8765
#    or start_yaduveer.bat for the desktop window.
#    Set "enabled": false under "stream" in config/default.json for REST-only Phase 1 mode.
#    Endpoints: /api/stream/status, /api/stream/symbol?symbol=BTCUSDT, /api/storage/status

# 3. Opt-in live read-only smoke (30 s, public Binance endpoints, no keys, temp store)
.venv/Scripts/python.exe scripts/phase2_live_smoke.py --seconds 30
#    -> prints and writes docs/PHASE2_SMOKE_RESULTS.json

# 4. Opt-in live pytest (needs network; skipped by default)
YQ_RUN_LIVE_SMOKE=1 .venv/Scripts/python.exe -m pytest tests/test_live_smoke.py -q -s

# 5. Read-only replay of recorded data
.venv/Scripts/python.exe -c "import sys; sys.path.insert(0,'python'); from yq.storage import MarketDataStore; from yq.replay import ReplayEngine; s=MarketDataStore(root='data/market', start_writer=False); r=ReplayEngine(s).run(symbols=['BTCUSDT'], dataset_label='demo'); s.stop(); print(r['label'], r['events_replayed'], r['feature_digest_sha256'])"
```

Config (excerpt, `config/default.json` → `stream`): `enabled true`, `symbols`
[BTCUSDT, ETHUSDT, SOLUSDT, XRPUSDT, BNBUSDT, DOGEUSDT], `max_symbols 6`,
`depth_stream "depth@100ms"`, `trade_stream "aggTrade"`, `mark_price_stream
"markPrice@1s"`, `book_ticker_stream "bookTicker"`, `book_snapshot_limit 1000`,
`book_max_levels 2000`, `queue_maxsize 20000`, `max_connection_seconds 82800`,
`recv_timeout_sec 30`, `stale_ms {depth 5000, trades 10000, mark_price 12000,
book_ticker 5000}`, `flag_ttl_ms 15000`, `resync {min_interval_ms 1500,
delta_buffer_max 5000}`, `storage {enabled true, batch_size 500, flush_interval_ms 2000,
queue_maxsize 50000, raw_enabled true, compression "snappy", retention_days 7,
max_bytes 2147483648, min_free_disk_mb 1024, prune_interval_sec 300}`.

## 11. Git

- Implementation + docs: `b918ccb` — 43 files changed, 8,767 insertions(+), 206 deletions(-)
  (new modules, tests, script, docs, UI, config, requirements); no push.
- This report is a docs-only follow-up commit on `main` (see `git log --oneline -3`).
- No remote was configured/pushed; no secrets in the repo; live trading remains locked.

**Phase 2 stops here. Phase 3 has not been started and waits for user approval.**
