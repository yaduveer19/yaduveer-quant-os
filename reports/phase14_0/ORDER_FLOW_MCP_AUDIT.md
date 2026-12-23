# Phase 14.0 — Order Flow MCP Audit Report

## 1. MCP Source Overview

| Property | Value |
|----------|-------|
| Repository | `https://github.com/zadescoxp/order-flow-mcp` |
| License | Apache-2.0 |
| Default transport | stdio (Node.js `dist/index.js`) |
| HTTP transport | Streamable HTTP at `/mcp` with bearer token |
| Exchange SDK | Siebly exchange SDKs |
| Engine source | `order-flow-screener` code, running headless in Node |
| Node requirement | `>=20` |

## 2. Supported Exchanges

| Category | Exchanges |
|----------|-----------|
| Perpetuals | Binance, Bybit, OKX, Bitget, Hyperliquid, Deribit, Gate, KuCoin, Kraken, HTX |
| Spot | Binance, Coinbase, OKX, Bybit, Bitget, Gate, KuCoin, Kraken, HTX |
| Also | Gold/silver perpetuals, US stock/ETF perpetuals (TSLA, NVDA, SPY, QQQ on listed venues) |

## 3. Available Tools (Read-Only Market Data)

| Tool | Description | Parameters (key) |
|------|-------------|------------------|
| `get_market_snapshot` | Comprehensive market snapshot: price/spread, session OHLC, VWAP, buy/sell volume & delta, volume z-score, realized volatility, POC/VAH/VAL, book imbalance & depth bands, OI & regime, funding, basis, liquidations, block prints, absorption/iceberg, plain-language signals | `symbol` (required), `venue` (default: all), `market_type` (default: perp), `wait_seconds` (default: 10) |
| `get_footprint` | Footprint candles: OHLC, volume per price row, delta, CVD, POC, VWAP, imbalance flags, stacked imbalances | `symbol` (required), `venue` (default: all), `market_type` (default: perp), `candles` (default: 6), `max_rows` (default: 24), `row_ticks`, `timeframe` (default: 5m), `market_type` |
| `get_volume_profile` | Session volume-at-price: POC, value area %, high-volume nodes, buy/sell per row | `symbol` (required), `venue` (default: all), `market_type` (default: perp), `rows` (default: 40), `value_area_pct` (default: 70), `wait_seconds` |
| `get_order_book` | Aggregated book: cumulative size, depth 0.1–2% of mid, large walls, top of book per venue | `symbol` (required), `venue` (default: all), `depth` (default: 20), `per_venue`, `group_ticks`, `market_type` (default: perp), `wait_seconds` |
| `get_flow_series` | Time bars: OHLC, buy/sell volume, delta, CVD, trade count, volume z-score, realized volatility | `symbol` (required), `venue` (default: all), `market_type` (default: perp), `wait_seconds` |
| `get_trades` | Time & sales: executed trades with aggressor side and notional | `symbol` (required), `limit` (default: 50), `venue` (default: all), `market_type`, `wait_seconds`, `min_notional_usd` |
| `get_big_trades` | Block/whale prints: trades at least N× session average print size | `symbol` (required), `venue` (default: all), `market_type`, `wait_seconds` |
| `get_derivatives` | OI, funding, basis: aggregate and per-venue, OI change over 1/5/15/60m with price×OI regime, per-minute OI history | `symbol` (required), `venue` (default: all), `market_type` (default: perp), `wait_seconds`, `history_minutes` (default: 30) |
| `get_liquidations` | Forced liquidations on perpetuals: long vs short, per-minute buckets, largest liquidation, cascade flag | `symbol` (required), `venue` (default: all), `market_type` (default: perp), `wait_seconds` |
| `get_microstructure_events` | Absorption & iceberg detection: passive side holding against aggressive flow, hidden size refilling | `symbol` (required), `venue` (default: all), `market_type` (default: perp), `wait_seconds`, `window_minutes` (default: 60), `limit` (default: 20) |
| `scan_markets` | Screen up to 15 markets: price change, delta, volume, VWAP distance, OI change, liquidations, big prints | `venue` (default: all), `sort_by` (default: notional_5m), `symbols` (default: BTC,ETH,SOL,XRP,DOGE,BNB,HYPE,SUI), `market_type` (default: perp), `wait_seconds` |
| `watch_markets` | Start streaming markets, keep pinned for history accumulation | `symbols` (required), `market_type` (default: perp), `venue` (default: all) |
| `unwatch_market` | Stop streaming one market | `symbol`, `market_type`, `venue` |
| `list_active_markets` | See what is streaming and for how long | — |
| `open_screener` | Opens live screener page, returns URL | — |
| `wait_for` | Block until condition fires on up to 10 markets | condition spec, `markets` (max 10), `timeout_seconds` |

## 4. Transport Options

| Transport | Command | Notes |
|-----------|---------|-------|
| Stdio | `claude mcp add orderflow -- node $PWD/dist/index.js` | Server lives only as long as agent app; closing app ends stream |
| HTTP (Streamable) | `claude mcp add --transport http orderflow http://host:3333/mcp --header "Authorization: Bearer $SECRET"` | Server can run permanently via Docker; `--restart unless-stopped` recommended |
| HTTP with defaults | `npx -y github:zadescoxp/order-flow-mcp --http --port 3333 --host 127.0.0.1 --token $SECRET` | Quick start, binds to 127.0.0.1:3333 |

## 5. Key Constraints & Limitations

| Constraint | Detail |
|------------|--------|
| Max concurrent markets | 20 (configurable via `--max-markets`) |
| Some exchanges geo-block | e.g. Binance refuses US IP addresses |
| Venues quote in USDT, USDC or USD | Aggregated book can overlap by a few bps at touch |
| Live-only data by default | For 24/7 history, must run as permanent HTTP service |
| No API keys needed | Public market data only |
| Transport choice matters | stdio: server dies with agent; HTTP: persistent server via Docker |

## 6. MCP Is Market-Data Provider Only

- **Never** treat as order execution provider
- All tools are read-only
- No order placement, no trade execution
- No real-money capability
- Safety invariant: LIVE_AUTHORIZED = UNREACHABLE

## 7. Integration Recommendation for YADUVEER QUANT OS

| Aspect | Recommendation |
|--------|----------------|
| Transport | HTTP (Streamable) — persistent server via Docker; default stdio dies with agent |
| Endpoint | `http://127.0.0.1:3333/mcp` with bearer token |
| Token | Configure via env var `ORDERFLOW_HTTP_TOKEN` |
| Tools to integrate first | `get_market_snapshot`, `get_footprint`, `get_volume_profile`, `get_order_book`, `get_flow_series` |
| Fallback if HTTP unavailable | Stdio transport (development only) |
| Exchange coverage | Start with 3-4 major pairs (BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT) across Binance + Bybit |
| Symbol format | Support both `BTC`, `BTCUSDT`, `BTC-PERP` formats |
| Data freshness | Tools return live streamed data; no historical backfill by default |

## 8. Data Provenance & Source Attribution

- All tools carry `source` and `venue` in returned data
- Conflicting observations: preserve both source observations and record discrepancy
- Never fabricate data; show `NOT_AVAILABLE` when backend returns error
- Original source: Siebly exchange SDKs → venue adapters → normalized trades/books/OI/funding/liquidations

## 9. Honest Assessment

- MCP is a well-documented, read-only market-data provider with 10+ exchanges supported
- HTTP transport is the safest integration for persistent background data feed
- 15-market scanner capability exists (`scan_markets`) but capped at 20 concurrent markets
- No API keys required — public market data only, consistent with Phase 13.3/13.3.1 safety invariants
- Transport must be configured (HTTP for persistent operation; stdio dies with agent process)
- Geo-blocking may affect some regions (Binance US IP refusal)
- Tool schemas are well-defined via JSON Schema; deterministic fixtures can be written for unit tests

## 10. Safety Verification

| Check | Result |
|-------|--------|
| Read-only tools only | ✅ All 15+ tools are market-data read-only |
| No order execution | ✅ Confirmed — no placement/trade tools |
| LIVE_AUTHORIZED = UNREACHABLE | ✅ Consistent with existing safety invariant |
| No real-money orders | ✅ MCP is market-data only |
| No API secrets needed | ✅ Public data only |
