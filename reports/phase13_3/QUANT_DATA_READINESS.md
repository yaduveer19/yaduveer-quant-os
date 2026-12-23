# Phase 13.3 — Quant Data Readiness Report

## Date: 2026-12-22

## 1. Audit Scope

Audit availability and provenance of data features for long-term quantitative
crypto scalping using order flow, liquidity, microstructure, statistical models
and mathematical validation.

## 2. Feature Audit

For each feature, record: actual source, formula/calculation method, timestamp,
update frequency, data quality dependency, missing-data behavior, whether direct,
derived or proxy.

| Feature | Source | Calculation | QD Dependency | Status |
|---------|--------|-------------|---------------|--------|
| AggTrade | Binance WS `aggTrade` event | trade_id, px, qty, aggressor (m flag) | VALID book required for features | ✅ Available |
| Aggregated L2 | Binance WS `depth@100ms` | Bids asks aggregated by price level | VALID book required for features | ✅ Available (L2 aggregated) |
| BBO | Binance WS `bookTicker` | best_bid, best_ask, spread | VALID book required for features | ✅ Available |
| Mark price | Binance WS `markPrice@1s` | mark_px, funding_rate, next_funding_ts | ✅ Available |
| Funding | Binance WS + REST | funding_rate, next_funding_ts | Not directly fed to features | ✅ Available (via mark price) |
| Open interest | Not directly from Binance USD-M futures WS | Derived from position data | N/A | ❌ Missing (not in public USD-M streams) |
| Volume profile | Aggregated from aggTrade sizes by price | Histogram of trade prices | ✅ Derived | ⚠️ Derived only |
| Delta and CVD | From aggTrade `aggressor` (m flag) | delta = buyer - seller, CVD = running sum | VALID book not required but recommended | ✅ Available |
| Microprice | From L2 book features: (bid_vol * bid_px + ask_vol * ask_px) / (bid_vol + ask_vol) | Top-of-book quantities | VALID book required | ✅ Available |
| OBI (Order Book Imbalance) | (bid_vol_5 - ask_vol_5) / (bid_vol_5 + ask_vol_5) | Top 5 bid/ask quantities | VALID book required | ✅ Available |
| OFI (Order Flow Imbalance) | Delta per 1s window / trade_count | aggTrade aggressor flag | No QD dependency on book | ✅ Available |
| Spread | best_ask - best_bid | BBO | No QD dependency | ✅ Available |
| Trade intensity | Trades per 1s / 5s / 60s window | aggTrade events | No QD dependency | ✅ Available |
| Volatility | Rolling stddev of returns (not directly in WS) | Computed from price series | ✅ Derived from candles | ⚠️ Derived |
| Regime features | Trend classification (bull/bear/sideways) | Moving averages, ADX | ✅ Derived | ⚠️ Derived |

## 3. Data Quality Dependencies

| Feature | Quality State Required | Behavior if NOT VALID |
|---------|----------------------|----------------------|
| Microprice | HEALTHY | Returns None (fail-closed) |
| OBI 5/20 | HEALTHY | Returns None |
| OFI | Any (no book dependency) | Calculated regardless |
| Delta/CVD | Any (no book dependency) | Calculated regardless |
| Spread | Any | Calculated regardless |
| Trade intensity | Any | Calculated regardless |
| Volume profile | HEALTHY | Returns None |
| Microstructure features | HEALTHY | Returns None |

## 4. Provenance and Formula Summary

### Direct Features (from raw WS events)
- AggTrade: raw event fields
- BBO: raw event fields
- Mark price: raw event fields
- Funding: raw event fields
- Delta/CVD: raw event fields (aggTrade m flag)
- OFI: raw event fields (aggTrade m flag)
- Spread: raw event fields
- Trade intensity: raw event fields (counter)

### Derived Features (from L2 book + raw events)
- Microprice: bid_vol * bid_px + ask_vol * ask_px / (bid_vol + ask_vol)
- OBI 5/20: top-of-book quantities
- Volume profile: price histogram from aggTrade
- Volatility: price series returns stddev

### Proxy Features (indirect, may need validation)
- Regime features: derived from price/volatility trends
- Open interest: not available in public USD-M streams

## 5. What Is NOT Available from Public Streams

| Missing Item | Reason | Workaround |
|--------------|--------|------------|
| L3 order-by-order data | Only aggregated L2 depth available | Accept L2 aggregation limit |
| Open interest | Not published in USD-M public WS | Use position data from private API |
| Actual iceberg detection | No suitable evidence in public data | Accept limitation |
| Absorption as proven | Statistical inference only | Use as signal, not proof |
| Per-order quantity distribution | Aggregated by price level | Accept aggregated view |

## 6. Honest Assessment

The system has **genuine availability** of:
- AggTrade (executed trades)
- Aggregated L2 (depth snapshot + diff)
- BBO (best bid/ask)
- Mark price (1s updates)
- Funding rate (via mark price)
- Delta and CVD (from trade aggressor)
- Microprice (from L2 quantities)
- OBI (from L2 quantities)
- OFI (from trade flow)
- Spread and trade intensity

The system correctly **distinguishes** between:
- Direct data (from WS events)
- Derived data (calculated from available data)
- Proxy data (assumptions or other data sources)

The system **does NOT** claim:
- L3 data from aggregated L2
- Actual iceberg detection without suitable evidence
- Absorption as proven merely from a large order-book wall
- Positive alpha from feature calculations alone

## 7. Recommendations

1. Accept that L3 order-by-order data is not available from public streams
2. Accept that open interest requires private API access
3. Use data quality gate to fail closed when book is INVALID/STALE
4. Document which features are direct, derived, or proxy
5. Do not claim positive alpha or strategy profitability from feature calculations alone
6. Use Monte Carlo and statistical validation (Phase 13.3I) to assess edge
