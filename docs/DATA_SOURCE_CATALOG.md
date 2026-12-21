# DATA SOURCE CATALOG

Checked: 2026-12-21. Every venue row separates **verified** facts (documentation
fetched or HTTP-checked today) from **to verify in Phase 3** (rate limits, exact
fields, historical ranges, licensing). Nothing here is a promise that a venue offers
a feature. Capabilities must be confirmed against the official docs before an adapter
uses them.

## 1. Official venue documentation

| Venue | Documentation URL | Reachability 2026-12-21 | Official open-source SDK / library |
|---|---|---|---|
| Binance Spot | https://developers.binance.com/docs/binance-spot-api-docs | HTTP 202 (served) | No official Rust/Python SDK required; community `binance-connector` exists (verify license before use) |
| Binance USD-M Futures | https://developers.binance.com/docs/derivatives/usds-margined-futures/general-info | HTTP 202 (served) | See Binance derivatives docs |
| Binance COIN-M Futures | https://developers.binance.com/docs/derivatives/coin-margined-futures/general-info | HTTP 202 (served) | See Binance derivatives docs |
| Bybit (Unified V5) | https://bybit-exchange.github.io/docs/v5/intro | HTTP 200 | No single official SDK needed; REST/WS documented |
| OKX (V5) | https://www.okx.com/docs-v5/en/ | Loaded via URL reader (direct curl blocked) | Official SDKs listed in docs (verify language list in Phase 3) |
| Hyperliquid | https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api | Loaded via URL reader | Python: `hyperliquid-dex/hyperliquid-python-sdk`; Rust community `infinitefield/hypersdk`; CCXT integration |
| Deribit | https://docs.deribit.com/ | HTTP 200 | Official API docs; community SDKs exist |

## 2. Venue coverage matrix (market data)

Legend: Y = documented/expected; P = partial or conditional; V = verify in Phase 3;
N = not offered publicly (as far as documented in Phase 0).

| Capability | Binance Spot | Binance USD-M | Binance COIN-M | Bybit V5 (Spot/Linear/Inverse/Options) | OKX V5 (Spot/Futures/Swaps/Options) | Hyperliquid (Spot/Perp) | Deribit (Options/Futures/Perp) |
|---|---|---|---|---|---|---|---|
| L0 instrument metadata | Y | Y | Y | Y | Y | Y | Y |
| L1 BBO | Y | Y | Y | Y | Y (`bbo-tbt`, 1 level tick-by-tick) | Y | Y |
| L2 aggregated depth | Y | Y | Y | Y | Y (verified: `books`, `books5`, `books50-l2-tbt`, `books-l2-tbt`) | Y | Y |
| L3 individual orders (order IDs) | N (no public order IDs) | N | N | N | N (no public L3 channel found in checked docs) | N | N |
| Trades stream | Y | Y | Y | Y | Y | Y | Y |
| Aggressor side from exchange | P (buyer/maker flag on trades) | P (buyer/maker flag) | P | P (side field) | P (side field) | P (side field) | P (direction fields) |
| Mark / index price | N / Y (index reference) | Y | Y | Y | Y | P (oracle/mark in docs) | V |
| Open interest | N | Y | Y | Y | Y (verified REST OI history) | Y | Y |
| Funding rate | N | Y | Y | Y | Y | Y | Y (perps) |
| Liquidation events | N | Y (liquidation order stream) | Y | Y | Y | V (check docs) | V |
| Long/short ratios | N | Y (top trader/global account ratios) | Y | V | V (rubik/taker metrics) | N (no disclosed ratio) | N |
| Options chain / IV / greeks | N | N (options on separate venue) | N | Y (options category) | Y (options instruments; verified option OI/volume stats endpoints) | N | Y (core product) |
| Historical klines / candles | Y | Y | Y | Y | Y | Y | Y |
| Historical L2 replay data | P (public archive for some depth) | P (public archive for some depth) | P | V | V | V | V |
| WebSocket public feed | Y | Y | Y | Y | Y (incl. SBE binary option) | Y | Y |
| REST fallback / snapshots | Y | Y | Y | Y | Y | Y | Y |
| Authentication for public data | None | None | None | None | None | None | None |
| Auth for trading (not used in Phase 0) | API key + HMAC/Ed25519 | API key + HMAC/Ed25519 | API key + HMAC/Ed25519 | API key + HMAC | API key + HMAC/passphrase | Wallet key / agent key (EIP-712) | API key + secret |

### Verified details captured today

- **OKX order book channels** (from docs, 2026-12-21): `books` (400 levels),
  `books-rpi` (400 levels consolidated organic+RPI), `books5` (5 levels), `bbo-tbt`
  (tick-by-tick, 1 level), `bbo-rpi-tbt`, `books50-l2-tbt` (initial snapshot, then
  incremental every 10 ms, 50 levels), `books-l2-tbt` (initial 400 levels, incremental
  every 10 ms). Continuity must be checked with `seqId`/`prevSeqId`; the old `checksum`
  field is deprecated and fixed to 0. A client cannot subscribe to `books-l2-tbt` and
  `books50-l2-tbt`/`books` for the same symbol at the same time. OKX also offers SBE
  binary encoding for `trades`, `bbo-tbt`, `books-l2-tbt`, with the initial snapshot
  fetched by REST (approx. every 500 ms).
- **Hyperliquid**: mainnet base `https://api.hyperliquid.xyz`, testnet
  `https://api.hyperliquid-testnet.xyz`; Python SDK and CCXT integration exist.
- **Bybit**: full order book is snapshot + delta with update IDs; the project brief
  reports a 200 ms push frequency for the full-depth stream — **confirm from the V5
  docs in Phase 3**.
- **Binance**: documentation covers Spot, USD-M and COIN-M separately; USD-M includes
  liquidation order stream, mark price, funding and OI endpoints; Spot trade messages
  carry a maker/buyer flag from which aggressor side can be derived.

### Verified and used in Phase 2 (2026-12-21): Binance USD-M public WebSocket

See `PHASE2_DATA_SOURCE_RESEARCH.md` for the full notes and official URLs.

- **Routed WebSocket base paths:** `wss://fstream.binance.com/public` (high-frequency
  public streams: `depth@100ms`, `bookTicker`) and `wss://fstream.binance.com/market`
  (regular market streams: `aggTrade`, `markPrice@1s`). Combined streams:
  `<route>/stream?streams=<s1>/<s2>/...`; raw stream `<route>/ws/<name>`. Payloads are
  wrapped as `{"stream": ..., "data": ...}`. Stream names use lowercase symbols.
- **Limits verified in docs:** 24 h connection lifetime; server pings every 3 min,
  pong expected within 10 min; max 1024 streams per connection; limit of 10 incoming
  messages/second applies to client-sent messages (e.g. SUBSCRIBE), not to data.
- **Local order book rules verified in docs:** buffer diffs, REST snapshot
  `GET /fapi/v1/depth`, drop `u < lastUpdateId`, first event `U <= lastUpdateId <= u`,
  then `pu` must equal the previous `u`; absolute quantities, `0` removes; snapshot
  weight depends on limit (2–20 for limit 5–1000).
- **Streams verified live from this machine (30 s smoke, 6 symbols):** 2 connections
  CONNECTED, 28,005 messages (~925 msg/s), all 6 books VALID, 0 gaps, 0 resyncs,
  0 malformed. `bookTicker` produced ~94% of messages (on-change pushes).
- **Network note:** IPv6 route to `fstream.binance.com` stalls on this machine; WS needs
  Happy Eyeballs (`happy_eyeballs_delay=0.25, interleave=1`) and REST needs IPv4
  transport (`local_address="0.0.0.0"`, D-017). `fapi.binance.com` had intermittent
  stalls (one 24 s timeout; cold-start snapshots once took ~20 s) — retries/resync
  recovered with 0 gaps.
- **Data level:** aggregated L2 (market by price) + aggregated trades; no public L3.
- **Not used in Phase 2:** raw trade stream, liquidation stream, klines WS, SBE/binary
  streams, user-data/private streams (no keys).

### To verify in Phase 3 (do not assume)

- Exact rate limits (request weight, order limits, WebSocket connection/subscription limits,
  ping/pong rules, 24-hour connection limits) for each venue other than Binance USD-M.
- Exact depth and update frequency per stream for Bybit, Hyperliquid, Deribit, OKX.
- Re-check Binance routed paths and limits before each live phase (docs can change).
- Historical data ranges, archive download formats and license terms for each venue.
- Geographic and account restrictions (for example, availability in the user's jurisdiction).
- Whether any venue publishes L3 data through a separate official product (none found today).

## 3. Data vendors

| Vendor | URL | What it offers | Pricing (verified 2026-12-21) | Limits / notes | Decision |
|---|---|---|---|---|---|
| CoinGlass | https://docs.coinglass.com/ | Aggregated derivatives and market data: 168 REST endpoints (Futures 63, Spot 18, Options 4, On-chain 7, ETF 17, Indicators 53, Other 5, Account 1) and 4 WebSocket channels. Includes OI, funding, liquidations, long/short ratio, order book, taker buy/sell, footprint and CVD (spot), options OI/max pain | Hobbyist $35/mo (annual $29/mo), Startup $95, Standard $379, Professional $879; Enterprise custom. WS channels start at Standard | Auth header `CG-API-KEY`; base `https://open-api-v4.coinglass.com`; data update frequency ≤ 1 min; Hobbyist 30 req/min and 83 endpoints; personal-use plans, commercial only on Enterprise; Hobbyist candles limited (4h interval) | Optional, paid. Not needed for MVP; useful for cross-exchange aggregated OI/funding/liquidations later |
| TapeSurf | https://tapesurf.com/pricing | Browser order-book heatmap / market terminal with indicators | Free $0 (major spot markets, 1 layout, all indicators, 2,500 bars history); Pro $25/mo ($299/yr): 10,000+ markets, full derivatives; Enterprise from $999 incl. API access | API access only on Enterprise per pricing page | Not adopted. Reference for UI ideas only |
| Derivatives Monkey | https://derivativesmonkey.com/ (docs example: https://www.derivativesmonkey.com/sol/docs) | Options analytics dashboard for BTC, ETH, HYPE; aggregates Derive, Deribit, Binance, Bybit, OKX; vol regime, greeks, arb scanner | Not verified | API availability and terms not verified | Not adopted. Reference only; collect options data directly from exchanges |

## 4. Coverage by data level

### L0 - instrument metadata
Source: each venue's instruments/exchangeInfo REST endpoint. Must capture: venue,
market type, symbol, base, quote, settlement currency, contract multiplier, tick size,
lot/step size, min notional, precision, trading status, funding interval, margin and
maintenance-margin tiers (futures), option strike/expiry/type (options).

### L1 - best bid and ask
Best bid/ask price and size, mid, spread, microprice. Derived locally from L2 top level
or from BBO streams. Units: price in quote currency, size in base or contracts as
declared per instrument.

### L2 - market by price
Aggregated depth with price levels. Required fields: side, price, size, level count,
sequence, update type (snapshot/delta). Derived metrics: depth imbalance, slope,
cumulative depth, liquidity gaps, walls, depth-change events. Maximum depth kept in
memory is configurable (for example top 50/400 levels) and recorded with each snapshot.

### L3 - market by order
**No venue in scope publicly provides individual order IDs for crypto order books at
the time of this check.** The schema supports L3 events (add/modify/cancel/execute with
order ID) so a venue or authorized feed can be added later. L2 data is never relabeled
as L3.

### Trades and execution data
Trade ID, price, size, side/aggressor, timestamp. Derived: buy/sell volume per candle,
footprint (price x time), delta, CVD, large trades, trade intensity, sweeps, absorption.

### Liquidity and order-flow analytics
All derived locally (see `QUANT_FORMULA_CATALOG.md`). Iceberg/replenishment scores are
probabilistic estimates, not knowledge of hidden orders.

### Volume analytics
Session and fixed-range volume profile, POC, VAH, VAL, HVN/LVN, VWAP, anchored VWAP.
Derived locally from trades.

### Derivatives analytics
OI, OI change, funding (current, predicted where available, history), mark price,
index price, perp basis, futures basis, long/short ratios (only where disclosed),
taker buy/sell ratio, liquidation events, contract specs.

### Options analytics
Chain (strikes x expiries), call/put bid/ask, volume, OI, exchange or model IV, ATM IV,
skew, term structure, delta/gamma/theta/vega/rho, put/call OI ratio, GEX and gamma flip
**with explicit dealer-position assumption**, max pain (descriptive only).

## 5. Data licensing and usage

- Exchange public market data is generally free to consume through official
  APIs, but the exact terms (redistribution, commercial use, attribution, automated
  access) differ per venue and were **not reviewed in Phase 0**.
- CoinGlass: personal-use plans; commercial use requires Enterprise.
- Paid vendor data must not be redistributed or shown on multi-user reports without a license.
- Review terms in Phase 3 before building storage/redistribution features.

## 6. Source list (all checked 2026-12-21)

| Source | URL | License (if applicable) | Verified capability | Unverified assumptions |
|---|---|---|---|---|
| Binance developer docs | https://developers.binance.com/docs/ | Proprietary docs | Spot/USD-M/COIN-M doc pages serve | Exact stream settings, rate limits, archive coverage |
| Bybit V5 docs | https://bybit-exchange.github.io/docs/v5/intro | Proprietary docs | Docs reachable | 200 ms push frequency, L3 absence, rate limits |
| OKX V5 docs | https://www.okx.com/docs-v5/en/ | Proprietary docs | Order book channels, sequence rules, SBE, OI endpoints | Rate limits, historical depth availability |
| Hyperliquid docs | https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api | Proprietary docs | API page, mainnet/testnet URLs, SDK list | Exact limits, L2 history |
| Deribit docs | https://docs.deribit.com/ | Proprietary docs | Docs reachable | Rate limits, options data fields |
| CoinGlass docs | https://docs.coinglass.com/ | Proprietary docs | Endpoint counts, auth, plans, update frequency | Per-endpoint field coverage on lower plans |
| TapeSurf pricing | https://tapesurf.com/pricing | Proprietary site | Plans and API-on-Enterprise | Data latency, export freedom |
| Derivatives Monkey | https://www.derivativesmonkey.com/sol/docs | Proprietary site | Product coverage (BTC, ETH, HYPE; venues) | API existence, terms |

## 7. Open gaps

1. Confirm rate limits and update frequencies for every chosen stream (Phase 3).
2. Confirm historical tick/L2 availability for realistic backtests (Phase 3 and 15).
3. Decide the first adapter set. Proposal: Binance USD-M + Bybit linear perps for the
   first live pipeline, because both have high liquidity in crypto perps and rich
   derivatives streams; add OKX third, then Hyperliquid and Deribit for options.
4. Options analytics: Deribit first (options-native), Bybit and OKX as secondary.
5. Vendor data (CoinGlass) only after core adapters work and a concrete need is measured.
