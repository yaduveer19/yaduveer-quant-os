# PHASE 2 DATA SOURCE RESEARCH — Binance USD-M public WebSocket market data

Checked: 2026-12-21. Scope: official, public, read-only market data for Phase 2.
No API keys, no private endpoints, no order endpoints, no vendor subscription, no
reverse engineering of paid software.

## 1. Sources that were read (official only)

| Topic | Official URL |
|---|---|
| Binance USD-M Futures WebSocket: connect, routed paths, limits | https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/Connect |
| Binance USD-M WebSocket stream list / payloads | https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams |
| Local order book management (snapshot + diff rules) | https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/How-to-manage-a-local-order-book-correctly |
| REST market data (depth snapshot, limits, weights) | https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api |
| General info / rate limits | https://developers.binance.com/docs/derivatives/usds-margined-futures/general-info |

Reachability from this machine: docs pages served over HTTPS; the live public WS routes
and `https://fapi.binance.com/fapi/v1/depth` were tested live (section 6).

## 2. WebSocket connection model (as documented, 2026-12-21)

- Base host: `wss://fstream.binance.com`. The current docs split public traffic into
  routed paths: **`/public`** for high-frequency public data and **`/market`** for
  regular market data.
- Raw stream: `wss://fstream.binance.com/public/ws/<streamName>` or
  `wss://fstream.binance.com/market/ws/<streamName>`.
- Combined streams: `wss://fstream.binance.com/<route>/stream?streams=<stream1>/<stream2>/...`.
  Messages arrive wrapped as `{"stream": "<name>", "data": <payload>}`.
- Stream names use lowercase symbols (`btcusdt@aggTrade`).
- A connection is valid for **24 hours**; the server sends a ping every 3 minutes and
  expects a pong within 10 minutes. The `websockets` library replies to pings
  automatically, so the connector disables client-side pings (`ping_interval=None`).
- Up to 1024 streams per connection. The documented limit of 10 incoming messages per
  second applies to messages **sent to** Binance (for example SUBSCRIBE requests), not
  to data arriving from Binance. The connector sends nothing after the initial
  combined-stream URL is opened.

The official docs also state: if the 24-hour connection limit applies, the server closes
the connection and the client must reconnect (backoff first, then reconnect). Phase 2
therefore rotates both connections proactively after `max_connection_seconds = 82800`
(23 h) and reconnects with exponential backoff and jitter.

## 3. Streams used

| Config key | Stream name | Route | Push rate | Purpose |
|---|---|---|---|---|
| `depth_stream` | `<symbol>@depth@100ms` | `/public` | 100 ms or 1 s (docs: `@100ms`, `@250ms`, `@500ms` variants) | Aggregated L2 diff depth for the local book |
| `book_ticker_stream` | `<symbol>@bookTicker` | `/public` | On every book change (very high rate) | Real-time BBO and book-ticker freshness |
| `trade_stream` | `<symbol>@aggTrade` | `/market` | Real time, aggregated every 100 ms per price/taker side | Trades, aggressor flow, delta, CVD |
| `mark_price_stream` | `<symbol>@markPrice@1s` | `/market` | 1 s (or 3 s) | Mark price, index price, funding rate, next funding time |

Streams per connection for 6 symbols: `public` = 6 × 2 = **12 streams**; `market` =
6 × 2 = **12 streams**. Total 24 streams on **2 WebSocket connections**.

Streams deliberately **not** used in Phase 2: individual raw trade streams, liquidation
streams, kline streams, continuous contract book ticker, SBE/binary streams (no official
need measured, and they add complexity).

### 3.1 Payload fields relied on

**`depthUpdate`** (`<symbol>@depth@100ms`): `e="depthUpdate"`, `E` event time (ms),
`T` transaction time (ms), `s` symbol, `U` first update ID to apply, `u` final update
ID, `pu` previous final update ID, `b` bid updates `[[price, qty], ...]`, `a` ask
updates. Quantities are **absolute** new quantities at that price, not deltas; quantity
`"0"` removes the level. Prices and quantities are decimal strings in the payload.

**`bookTicker`** (USD-M): `e`, `E` event time, `T` transaction time, `u` update ID,
`s` symbol, `b` best bid price, `B` best bid qty, `a` best ask price, `A` best ask qty.
Normalized to event type `BBO`.

**`aggTrade`**: `e="aggTrade"`, `E` event time, `a` aggregate trade ID, `s` symbol,
`p` price, `q` quantity, `f` first trade ID, `l` last trade ID, `T` trade time, `m`
"buyer is the maker". Official convention used: `m == false` → taker bought (aggressor
`BUY`); `m == true` → taker sold (aggressor `SELL`). This is aggregated trade data, not
individual order execution history.

**`markPriceUpdate`** (`<symbol>@markPrice@1s`): `e`, `E`, `s`, `p` mark price, `i`
index price, `P` estimated settle price (not used), `r` funding rate, `T` next funding
time. Normalized to `MARK_PRICE`.

## 4. Local order book sync rules (official documentation, implemented in `orderbook.py`)

1. Open the stream, buffer depth events while the REST snapshot is requested.
2. Fetch `GET /fapi/v1/depth?symbol=<SYMBOL>&limit=1000` (`lastUpdateId`, `E`, `T`,
   `bids`, `asks`; weight depends on limit: 2 for 5–50, 5 for 100, 10 for 500, 20 for
   1000 per the REST docs).
3. Drop any buffered event with `u < snapshot.lastUpdateId`.
4. The first processed event must satisfy `U <= snapshot.lastUpdateId <= u`.
5. Every following event must have `pu` equal to the previous event's `u`. If not, the
   book is out of sync: discard, mark `INVALID`, fetch a new snapshot.
6. Each event's bid/ask levels replace the local price level (absolute quantity);
   quantity `0` removes the level. Removing a price that is not present locally is
   normal and is ignored.

REST snapshot limit 1000 gives the deep book; the local book keeps up to
`book_max_levels = 2000` per side, and the API/UI view uses the top
`book_view_depth = 20`.

## 5. What this data is and is not

- It is **aggregated L2** (market by price): no order IDs, no queue position, no
  individual orders. It is never relabelled as L3.
- `aggTrade` is aggregated by price and taker side in 100 ms buckets; the exchange
  supplies the buyer-maker flag so aggressor side is exchange-sourced, not inferred.
- `bookTicker` pushes on every book change. In the live smoke this single stream was
  ~94% of messages (26,388 of 28,005), so storage and CPU are dominated by it. It can
  be disabled only by stopping subscription — the stream plan always includes it
  because it is part of the book/BBO contract and DQ freshness checks.
- No historical depth endpoint is used. History comes only from locally recorded
  `norm/` and `raw/` Parquet datasets.

## 6. Live verification on this machine (2026-12-21, measured)

Probe results before the fixes:

- `wss://fstream.binance.com/public/stream?streams=btcusdt@depth@100ms` and
  `/market/stream?streams=btcusdt@aggTrade`: **handshake TimeoutError** with the
  default `websockets` connect.
- Raw TCP check: the IPv6 address returned first by DNS (`2405:200:1607:2820:41::36`)
  timed out after 6 s, while every IPv4 address connected in 0.15–0.18 s. This is the
  same IPv6-first stall already recorded for REST in D-017.
- Adding `happy_eyeballs_delay=0.25, interleave=1` to `websockets.connect` gave a
  connected stream in **0.94–1.2 s**.
- REST `fapi.binance.com/fapi/v1/depth`: 0.29–0.38 s with curl `-4`; the
  `MarketDataClient` (IPv4 transport) took 0.3 s on a later probe but one early call
  stalled 24 s and failed. The network path to `fapi.binance.com` has intermittent
  stalls from this machine. The runtime retries failed snapshots (resync interval
  1.5 s, bounded delta buffer) and reached HEALTHY for all 6 symbols with 0 sequence
  gaps in both the 30 s smoke run and the app server run.

Fix applied: `websockets.connect(..., happy_eyeballs_delay=0.25, interleave=1)` in
`ws_connector.py` (requires `websockets==15.0.1`, pinned). REST continues to use
`httpx.HTTPTransport(local_address="0.0.0.0", ...)`.

Observed live (30 s smoke, 6 symbols): 2 connections CONNECTED, 0 reconnects, 0 errors,
28,005 messages in 30.28 s (~925 msg/s), all 6 books VALID from the first snapshot with
0 resyncs and 0 sequence gaps, 0 malformed messages. Details: `PHASE2_SMOKE_RESULTS.json`
and `PHASE2_REPORT.md`.

## 7. Alternatives considered (deferred, not dropped)

| Venue | Why not Phase 2 |
|---|---|
| Bybit V5 linear | Docs reachable; adapter is a natural next venue after Binance is proven |
| OKX V5 | Unreachable from this network during Phase 1 checks; API code exists only as REST reference |
| Hyperliquid | Docs reachable; not needed for the first vertical slice |
| Deribit | Options-native; relevant to Phase 8 derivatives/options work |
| Paid vendors (CoinGlass etc.) | Not needed for MVP; licensing and cost reviewed in Phase 0 |

## 8. Open items for later phases

1. Add Bybit linear public WS with the same normalized event contract.
2. Historical dataset tooling (compaction, hourly partitions if volume grows, dataset
   manifests with checksums and retention policies per dataset).
3. Cross-venue clock-offset estimation using exchange event time vs local receive time
   (recorded now, not adjusted).
4. Re-check routed paths and limits against the docs before each live phase; stream
   names and routes can change.
