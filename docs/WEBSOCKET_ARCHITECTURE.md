# WEBSOCKET ARCHITECTURE — Phase 2 event-driven public market data

Status: implemented (`python/yq/ws_connector.py`, `python/yq/market_runtime.py`).
Read-only public market data only. No API keys, no user-data streams, no orders.

## 1. Topology

```
Binance USD-M public WS                         YADUVEER QUANT AI process
----------------------------                    ------------------------------------------------
wss://fstream.binance.com/public/stream          BinanceFuturesWSConnector (asyncio)
  ?streams=btcusdt@depth@100ms/btcusdt@bookTicker   |  public task  (12 streams for 6 symbols)
  /ethusdt@depth@100ms/...                          |  market task  (12 streams for 6 symbols)
wss://fstream.binance.com/market/stream              |
  ?streams=btcusdt@aggTrade/btcusdt@markPrice@1s     v
                                                 normalized events + raw records (callbacks)
                                                     |
                                     +---------------+----------------+
                                     |                                |
                          bounded asyncio queue              storage callback
                          (runtime.queue_maxsize=20000)      (store.write_event / write_raw)
                                     |                                |
                          single processor task                     v
                          - normalize/validate (done in connector)  MarketDataStore writer thread
                          - L2 book apply / sync / resync           bounded queue 50000
                          - trade window + flow metrics             Parquet (norm/ + raw/)
                          - microstructure features                 DuckDB read path
                          - DQ updates + latency tracking
                                     |
                     +---------------+------------------+
                     |                                  |
              /api/stream/status              agents overlay (build_features)
              /api/stream/symbol              /api/state, /api/scan
              /api/storage/status             Signal Council + Risk Engine gate
```

Public REST fallback (Phase 1) is unchanged: `MarketDataClient` still fetches klines,
tickers, depth snapshots and derivatives data for the scan loop. The stream runtime is
additive and independent of the REST client. When the stream runtime is not attached or
the stream config is disabled, Phase 1 behaviour is exactly the REST path.

## 2. Connections and stream plan

`build_stream_plan(stream_cfg)` builds exactly **two** combined-stream connections:

| Connection | Base URL | Streams (per symbol) | 6-symbol count |
|---|---|---|---|
| `public` | `wss://fstream.binance.com/public` | `<sym>@depth@100ms`, `<sym>@bookTicker` | 12 |
| `market` | `wss://fstream.binance.com/market` | `<sym>@aggTrade`, `<sym>@markPrice@1s` | 12 |

- Symbols are uppercased in config, lowercased in stream names, limited to
  `max_symbols` (default 6). Default symbols: BTCUSDT, ETHUSDT, SOLUSDT, XRPUSDT,
  BNBUSDT, DOGEUSDT.
- One combined URL per route: `<base>/stream?streams=<s1>/<s2>/...`. The connector does
  not send SUBSCRIBE/UNSUBSCRIBE frames, so the 10 messages/second client limit is not
  consumed.
- Each connection runs in its own asyncio task with an independent state machine,
  backoff counter and error counter. A failure on one route never stops the other.

## 3. Connector (`BinanceFuturesWSConnector`)

Configuration read from `stream` (`config/default.json`):

| Key | Default | Purpose |
|---|---|---|
| `base_url_public`, `base_url_market` | `wss://fstream.binance.com/{public,market}` | Routed endpoints |
| `max_connection_seconds` | `82800` (23 h) | Proactive reconnect before the 24 h server limit |
| `recv_timeout_sec` | `30.0` | No message for this long → treat connection as dead, reconnect |
| `reconnect.base_ms` | `500` | Initial backoff |
| `reconnect.max_ms` | `30000` | Backoff cap |
| `reconnect.jitter` | `0.25` | Random additive factor on the backoff delay |
| `stale_ms` | depth 5000, trades 10000, mark_price 12000, book_ticker 5000 | Staleness thresholds used by DQ |
| `flag_ttl_ms` | `15000` | How long a quality flag stays active without a new occurrence |
| `resync.min_interval_ms` | `1500` | Minimum time between REST snapshot requests per symbol |
| `resync.delta_buffer_max` | `5000` | Max buffered depth deltas while a snapshot is in flight |
| `queue_maxsize` | `20000` | Runtime normalized event queue |

Connection states: `CONNECTING`, `CONNECTED`, `RECONNECTING`, `DISCONNECTED`, `STOPPED`.
The connector exposes `status()` with per-connection state, stream count, message count,
errors, reconnects, last error, and global totals (messages received, events emitted,
malformed messages, acks, unknown-symbol messages, callback errors, last message/event
timestamps).

Connection options (`_connect_kwargs`):

- `ping_interval=None, ping_timeout=None` — the server pings every 3 minutes and the
  library answers pongs automatically; client-initiated pings are unnecessary.
- `open_timeout=10`, `close_timeout=2`, `max_size=4 MiB`, `max_queue=512`.
- `happy_eyeballs_delay=0.25, interleave=1` — required on this machine because the first
  IPv6 address for `fstream.binance.com` stalls for many seconds; this races IPv4 and
  reduced handshake time from "timeout" to under ~1 s (measured; D-024).

Reconnect loop per connection:

1. Connect → state `CONNECTING` on first attempt, `RECONNECTING` on later attempts.
2. On success, state `CONNECTED`, reset backoff, receive messages until stop, the
   connection lifetime limit, receive timeout, or an error/close.
3. On failure: increment `errors`/`reconnects`, record `last_error`, close, wait
   `min(max_ms, backoff) * (1 + U(0, jitter))`, double the backoff (capped), retry.
   Backoff is reset after a successful connection. Stop requests interrupt the wait.
4. Messages larger than 4 MiB are rejected by the library; an oversized/undecodable
   message is counted as malformed and does not crash the connection.

## 4. Message handling and normalization

`parse_ws_frame(raw_text)` handles:

- Combined-stream wrapper `{"stream": "...", "data": {...}}`. If `stream` is missing,
  the payload's `e`/`s` fields are used to infer the stream; unknown shapes raise
  `MalformedMessage`.
- Non-JSON or non-object frames → malformed (counted globally and on the symbol when
  known), never raises out of the receive loop.

`normalize_ws_message(stream, data, receive_ts_ms)` produces a normalized envelope
(`schema_version` from `core`, `event_type`, `venue=BINANCE`, `market_type=PERP_USDT`,
`instrument_id`, `symbol`, `exchange_ts_ms`, `receive_ts_ms`, `sequence_id`,
`stream`, `source="ws_native"`, payload):

| Binance event `e` | Event type | Sequence | Notes |
|---|---|---|---|
| `depthUpdate` | `BOOK_DELTA` | `U`, `u`, `pu` → `first_update_id`, `last_update_id`, `prev_update_id` | quantity `0` removes a level; non-negative prices/qty validated |
| `bookTicker` | `BBO` | `u` | negative/bad bid/ask rejected as malformed; `T` kept as transaction time |
| `aggTrade` | `TRADE` | `a` (and `f`, `l`) | aggressor from `m`: `m=false` BUY, `m=true` SELL, missing → `UNKNOWN` |
| `markPriceUpdate` | `MARK_PRICE` | — | `p` mark, `i` index, `r` funding rate, `T` next funding ts |

Each raw frame is also passed to the raw callback as a raw-record dict (connection,
stream, raw text capped at `MAX_RAW_CHARS = 65536`, receive time, symbol hint, route).
The connector never mutates strategy or risk state; it only calls `on_event`, `on_raw`,
`on_state`, `on_error`.

## 5. Runtime (`MarketDataRuntime`)

`MarketDataRuntime` runs an asyncio event loop in a dedicated daemon thread and owns:

- the event queue (`asyncio.Queue(maxsize=queue_maxsize)`),
- a single processor task (book, trades, features, DQ, storage fan-out),
- a watchdog task (1 s period) that mirrors connector connection state and storage
  health into the DQ monitor and records storage incidents,
- the connector tasks (when `start_connector=True`),
- optionally the store (writer thread) — owned when the runtime created it.

Lifecycle: `start()` → thread starts → loop creates tasks → connector connects and starts
pushing; `stop(timeout)` sets the stop flag, calls `connector.request_stop()`, signals
the loop stop event, drains queued events for up to 2 s, cancels tasks, sets DQ state
`DISCONNECTED`/`STOPPED`, joins the thread, and stops an owned store.

Initial DQ connection state is `DISCONNECTED` until the runtime actually starts; the
status API additionally reports `running=False`, `mode="OFFLINE"`, `label="STREAM
STOPPED"` so a non-running runtime can never be mistaken for live data.

Queue and backpressure rules:

- Processor is a single consumer → book/trade updates are applied strictly in arrival
  order; no locking races inside the hot path.
- If the queue is full, the event is dropped, `_dropped_queue` and the DQ
  `DROPPED_EVENTS`/`QUEUE_OVERFLOW` flags are incremented, and processing continues.
  No unbounded buffering.
- Per-connection errors and malformed frames are counted; an exception in one callback
  or symbol never terminates the processor loop.
- `submit_raw_frame(connection, raw_text, receive_ts_ms=now)` feeds a frame through the
  exact same parse → normalize path (used by tests and replay tooling).

Storage fan-out: every normalized event is written with `store.write_event`; raw frames
are written with `store.write_raw` when raw capture is enabled. Both calls are
non-blocking on the writer thread; overflow is handled by the store (section 4 of
`MARKET_DATA_STORAGE.md`) and mirrored into DQ by the watchdog.

During a book resync the runtime persists the REST snapshot as a `BOOK_SNAPSHOT` event
(`stream="rest_snapshot"`, `source="rest_snapshot"`, `exchange_ts_ms` = snapshot event
time or receive time) so recorded data can be replayed into the same book state.

## 6. Configuration and start conditions (`QuantOS` / `service.py`)

- `config/default.json` → `stream.enabled` (default `true` in this build; set `false` to
  disable streaming and keep the REST-only Phase 1 path).
- The runtime starts only when `stream.enabled` is true **and** the service is started
  with `start_loop=True` or `start_stream=True`. A disabled config is never overridden
  programmatically. `start_stream=False` suppresses an enabled config.
- If the runtime fails to start (for example missing dependency), the error is logged and
  the REST/paper app keeps working; the state reports stream `running=False`.
- Shutdown stops the runtime only when the service owns it.

## 7. Read API and UI

| Endpoint | Content |
|---|---|
| `GET /api/stream/status` | enabled/running, overall status, data_mode, label, connector (state, connections, streams, counters), DQ snapshot (connection, per-symbol status, flags, totals, latency), symbols_summary, storage summary, queue depth, dropped/gap/resync totals |
| `GET /api/stream/symbol?symbol=BTCUSDT` | full symbol snapshot: feed status/reasons/flags, book status + top-N book view, features (microstructure + provenance), flow (windows, CVD), recent trades, mark, BBO, storage brief, flattened fields for the terminal panel; `400` for syntactically invalid symbols; unknown-but-valid symbols return `feed_status="INVALID"`, `reasons=["UNKNOWN_SYMBOL"]` |
| `GET /api/storage/status` | storage status payload (writer, queues, files, write latency, disk, retention, recovery) |
| `GET /api/state` | includes `stream` (status payload), `storage`, `scan` (with stream data when healthy) and `config_public.stream` |

UI: Market Terminal has a Live Stream card (status badges, book, microstructure, flow,
depth, recent trades, provenance) and the Data screen has Stream, Per-symbol Feed,
Storage and DQ incidents cards. Terminal book/indicators switch to stream data only when
the feed status is `HEALTHY`; otherwise the UI shows the REST snapshot and a red
`FEED <status>` warning (fail-closed).

## 8. Failure handling summary

| Failure | Detection | Behaviour |
|---|---|---|
| WS handshake failure / disconnect | connect error, close, recv timeout, proactive 24 h rotation | Backoff + reconnect + resubscribe; DQ connection state `DISCONNECTED`/`CONNECTING`; symbols go non-HEALTHY |
| One route down, other up | per-connection state/counters | Other route keeps running; missing feed classes make symbols `STALE`/`CONNECTING` |
| Malformed JSON / unknown payload | parser | Count malformed; `MALFORMED_MESSAGE` flag; never crash |
| Depth sequence gap | book + `pu` check | Book `INVALID`, DQ `SEQUENCE_GAP`, resync snapshot (rate-limited), buffered deltas |
| Snapshot REST failure/timeout | provider returns `None` | Stay `SYNCING`/retry after `min_interval_ms`; no trusted features |
| Event queue overflow | `asyncio.Queue.full()` | Drop + counters + DQ flags; no stall of the receive loop |
| Storage queue overflow / write error | store counters + incident callback | Drop counted, `DROPPED_EVENTS` / `STORAGE_WRITE_FAILURE` flag; status `DEGRADED`/`ERROR` |
| Low disk | store status `LOW_DISK` | `STORAGE_LOW_DISK` incident (throttled 60 s); stream continues |

## 9. Verified live (2026-12-21)

- 30 s live smoke, 6 symbols: 2/2 connections CONNECTED, 0 reconnects, 0 errors,
  28,005 messages (~925/s), 28,001 events processed, 0 malformed, 0 dropped, 0 gaps,
  0 resyncs, all 6 symbols HEALTHY with `VALID` books. RSS 157 MB mean / 170 MB peak,
  process CPU 83% mean of one core. Percentiles and per-symbol snapshot values are in
  `PHASE2_SMOKE_RESULTS.json` and `PHASE2_REPORT.md`.
- Headless app server: all stream/storage endpoints returned 200, all 6 symbols reached
  `HEALTHY` with `VALID` books and 0 gaps/resyncs.

## 10. Known limitations

- Python asyncio connector + runtime thread, not the planned Rust core; CPU per message
  is higher than a native implementation. Measured on this laptop: ~0.83 core average
  at ~925 msg/s with storage + raw enabled (BBO stream dominates).
- `bookTicker` is very chatty (~94% of messages in the smoke). It is required for BBO
  freshness but inflates message rate, storage files and CPU; a future optimisation is
  to derive BBO freshness from depth and make the bookTicker subscription optional.
- No client-side ping; relies on server pings and the 30 s receive timeout. If Binance
  stops sending data and pings simultaneously, detection takes up to 30 s.
- No compression/binary (SBE) streams; JSON only.
- One venue (Binance USD-M), 6 symbols, one process. No multi-venue clock-skew
  correction (raw exchange vs receive times are stored as-is).
- The connector does not reconnect-resume mid-stream: after reconnect the book must
  resync from a new REST snapshot. This is by design (the official rules require a fresh
  snapshot after a gap/disconnect).
