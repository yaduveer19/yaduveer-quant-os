# Phase 14.0 — Multi-Pair Universe Report

## 1. Configurable Market Universe Design

### Maximum Pairs: 15 (configurable)

The system supports up to 15 trading pairs initially. This is a configurable limit, not a fixed requirement. The scanner handles symbols independently so one unavailable market cannot stop the other 14.

### Default Pair Configuration

| # | Symbol | Exchange | Market Type | Enabled | Min Volume (USD) | Min Volatility |
|---|--------|----------|-------------|---------|------------------|----------------|
| 1 | BTCUSDT | Binance | perp | ✅ | 100,000 | 0.5% |
| 2 | ETHUSDT | Binance | perp | ✅ | 100,000 | 0.5% |
| 3 | SOLUSDT | Binance | perp | ✅ | 50,000 | 1.0% |
| 4 | XRPUSDT | Binance | perp | ✅ | 50,000 | 1.0% |
| 5 | BNBUSDT | Binance | perp | ✅ | 50,000 | 0.5% |
| 6 | DOGEUSDT | Binance | perp | ✅ | 30,000 | 1.0% |
| 7 | HYPEUSDT | Hyperliquid | perp | ✅ | 30,000 | 1.0% |
| 8 | SUIUSDT | Binance | perp | ✅ | 30,000 | 1.0% |
| 9 | AVAXUSDT | Binance | perp | ✅ | 30,000 | 1.0% |
| 10 | LINKUSDT | Binance | perp | ✅ | 30,000 | 1.0% |
| 11 | ADAUSDT | Binance | perp | ⏳ | 30,000 | 1.0% |
| 12 | DOTUSDT | Binance | perp | ⏳ | 30,000 | 1.0% |
| 13 | MATICUSDT | Binance | perp | ⏳ | 30,000 | 1.0% |
| 14 | LTCUSDT | Binance | perp | ⏳ | 30,000 | 1.0% |
| 15 | ATOMUSDT | Binance | perp | ⏳ | 30,000 | 1.0% |

## 2. Universe Configuration Schema

```json
{
  "market_universe": {
    "max_pairs": 15,
    "pairs": [
      {
        "symbol": "BTCUSDT",
        "exchange": "binance",
        "market_type": "perp",
        "enabled": true,
        "filters": {
          "min_volume_24h_usd": 100000,
          "min_volatility_pct": 0.5,
          "max_spread_bps": 20,
          "min_book_depth_usd": 10000
        },
        "data_requirements": {
          "order_book": true,
          "trades": true,
          "derivatives": true,
          "funding": true,
          "open_interest": true,
          "liquidations": true,
          "microstructure": true
        }
      }
    ]
  }
}
```

## 3. Per-Symbol Data Coverage Report

| Symbol | Exchange | Stream Status | Freshness | Coverage | Notes |
|--------|----------|---------------|-----------|----------|-------|
| BTCUSDT | Binance | ⏳ Not yet connected | N/A | N/A | Requires MCP integration |
| ETHUSDT | Binance | ⏳ Not yet connected | N/A | N/A | Requires MCP integration |
| SOLUSDT | Binance | ⏳ Not yet connected | N/A | N/A | Requires MCP integration |

*Full coverage report will be populated after MCP integration and data collection.*

## 4. Symbol Discovery & Validation Rules

1. **Symbol format normalization**: Support `BTC`, `BTCUSDT`, `BTC-PERP` formats
2. **Exchange mapping**: Each pair maps to specific exchange + market_type
3. **Validation**: Check symbol exists on target exchange before enabling
4. **Liquidity filter**: Min 24h volume, min book depth, max spread
5. **Volatility filter**: Min realized volatility to ensure scalping opportunity
6. **Funding/OI check**: Require derivatives data availability for perp pairs
7. **Per-pair independence**: One unavailable market does not stop others

## 5. Feature Availability by Market Type

| Feature Category | Perpetuals | Spot |
|-----------------|------------|------|
| Trade flow | ✅ | ✅ |
| Order book | ✅ | ✅ |
| Footprint | ✅ | ✅ |
| Liquidity walls | ✅ | ✅ |
| Open interest | ✅ | ❌ |
| Funding | ✅ | ❌ |
| Basis | ✅ | ❌ |
| Liquidations | ✅ | ❌ |
| Price × OI regime | ✅ | ❌ |

## 6. Scanning Rules

- Max 15 pairs initially (configurable up to 20 via MCP `--max-markets`)
- Each pair scanned independently
- If one pair is unavailable, scanner continues with remaining pairs
- Per-pair freshness check: data must be < 10s old
- Per-pair quality gate: data must pass validation before features computed
- Scanner reports per-symbol status, not aggregate

## 7. Honest Assessment

- Universe design is complete; implementation pending
- Symbol validation requires live MCP connection for actual exchange coverage check
- 8 pairs configured initially; 7 additional pairs available for activation
- No assumption that all 15 will be traded — scanning ≠ trading
- Per-pair independence enforced: one unavailable market cannot stop 14 others
