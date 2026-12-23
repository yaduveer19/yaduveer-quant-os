# Phase 14.0 — Quantitative Features Report

## 1. Feature Engine Design

### Reuse Existing Features First

The existing feature infrastructure (`python/yq/microstructure.py`, `python/yq/tradeflow.py`, `python/yq/orderbook.py`) is reused wherever possible. No duplicate indicators or calculations are created. New features are added only where the existing code does not cover them.

### Feature Categories

#### A. Trade Flow Features
| Feature | Definition | Source | Warm-up | Missing Data |
|---------|-----------|--------|---------|-------------|
| Aggressive buy volume | Sum of buy-aggressor trade sizes over window | MCP `get_trades`, existing trade stream | 1 min | 0 if no trades |
| Aggressive sell volume | Sum of sell-aggressor trade sizes over window | MCP `get_trades`, existing trade stream | 1 min | 0 if no trades |
| Delta | Buy volume - Sell volume over window | Computed from trade flow | 1 min | 0 if no trades |
| CVD (Cumulative Volume Delta) | Running sum of delta | Computed from trade flow | 1 min | Carry forward last |
| Volume imbalance | (Buy volume - Sell volume) / (Buy volume + Sell volume) | Computed | 1 min | 0 if no volume |
| Large trade detection | Trades ≥ N× session average print size | MCP `get_big_trades` | 5 min | None if no big trades |
| Trade intensity | Trades per second over window | Computed from trade stream | 1 min | 0 if no trades |
| Volume burst | Current volume / rolling average volume (z-score) | Computed | 20 bars | 0 if insufficient data |

#### B. Order Book Features
| Feature | Definition | Source | Warm-up | Missing Data |
|---------|-----------|--------|---------|-------------|
| Bid depth (0.1-2% band) | Sum of bid size within 0.1-2% of mid | MCP `get_order_book`, existing orderbook | 1 snapshot | 0 if no book |
| Ask depth (0.1-2% band) | Sum of ask size within 0.1-2% of mid | MCP `get_order_book`, existing orderbook | 1 snapshot | 0 if no book |
| Order book imbalance | (Bid depth - Ask depth) / (Bid depth + Ask depth) | Computed | 1 snapshot | 0 if no book |
| Microprice | (Bid×Ask size + Ask×Bid size) / (Bid size + Ask size) | Computed | 1 snapshot | Mid price if no book |
| OFI (Order Flow Imbalance) | Net change in bid/ask sizes over time | Computed | 5 min | 0 if insufficient |
| Spread | Best ask - Best bid | Computed | 1 snapshot | None if no book |
| Spread bps | (Spread / Mid) × 10000 | Computed | 1 snapshot | None if no book |
| Liquidity walls | Price levels with size > 3× average | MCP `get_order_book` | 5 min | None if no walls |
| Wall changes | New/removed walls between snapshots | Computed | 2 snapshots | None if no change |

#### C. Footprint Features
| Feature | Definition | Source | Warm-up | Missing Data |
|---------|-----------|--------|---------|-------------|
| Bid×ask volume per price | Volume at each price level, split by aggressor | MCP `get_footprint` | 1 candle | Empty if no data |
| Price-level delta | Buy - Sell at each price level | Computed from footprint | 1 candle | 0 if no data |
| Stacked imbalance | 3+ consecutive price levels with imbalance ratio > 3× | Computed | 1 candle | None if no stacked |
| POC (Point of Control) | Price level with highest total volume | MCP `get_volume_profile`, computed | 1 session | None if no data |
| Volume concentration | Top 3 price levels as % of total volume | Computed | 1 session | None if no data |
| Absorption candidate | Price not moving despite high volume at level | MCP `get_microstructure_events` | 5 min | None if no absorption |

#### D. Liquidity Features
| Feature | Definition | Source | Warm-up | Missing Data |
|---------|-----------|--------|---------|-------------|
| Liquidity concentration | Volume in top 5 price levels as % of total | Computed | 1 session | None if no data |
| Sweep detection | Price breaks level, then returns within N seconds | Computed | 5 min | None if no sweep |
| Stop-run candidate | Price breaks key level with high volume, then reverses | Computed | 5 min | None if no candidate |
| Liquidity replenishment | Wall size increases after being consumed | Computed | 2 snapshots | None if no replenishment |
| Failed breakout | Price breaks level but fails to sustain | Computed | 5 min | None if no failure |

#### E. Derivatives Features
| Feature | Definition | Source | Warm-up | Missing Data |
|---------|-----------|--------|---------|-------------|
| Open interest | Total open interest across venues | MCP `get_derivatives` | 1 snapshot | None if no perp data |
| OI change (1/5/15/60m) | OI delta over rolling window | Computed | 60 min | 0 if no data |
| Funding rate | Current funding rate (native + 8h normalized) | MCP `get_derivatives` | 1 snapshot | None if no perp data |
| Basis | Mark price - Index price | MCP `get_derivatives` | 1 snapshot | None if no perp data |
| Price × OI regime | New longs / short covering / new shorts / long unwind | MCP `get_derivatives` | 1 snapshot | None if no data |
| Liquidation intensity | Liquidations per minute (long vs short) | MCP `get_liquidations` | 5 min | 0 if no liquidations |
| Spot/perp flow divergence | Spot CVD - Perp CVD | Computed | 5 min | None if one missing |

#### F. Market Context Features
| Feature | Definition | Source | Warm-up | Missing Data |
|---------|-----------|--------|---------|-------------|
| VWAP | Volume-weighted average price (session) | MCP `get_market_snapshot`, existing | 1 min | None if no volume |
| Anchored VWAP | VWAP anchored to specific event (e.g., session open) | Computed | 1 min | None if no volume |
| Volume profile | Volume distribution by price (session) | MCP `get_volume_profile` | 1 session | None if no data |
| Volatility regime | Realized volatility percentile vs historical | Computed | 100 bars | None if no data |
| Trend/range classification | Price relative to VWAP + volatility | Computed | 50 bars | None if no data |
| Session context | Which trading session (Asian/European/US) | Computed | 0 | Always available |
| Multi-timeframe context | Alignment of 1m/5m/15m trends | Computed | 15 min | None if no data |

## 2. Feature Provenance

Every feature output includes:
```json
{
  "feature_name": "order_book_imbalance",
  "value": 0.35,
  "symbol": "BTCUSDT",
  "exchange": "binance",
  "timestamp_ms": 1700000000000,
  "source": "computed",
  "input_sources": ["mcp_get_order_book", "binance_ws_depth"],
  "warm_up_complete": true,
  "confidence": 0.95
}
```

## 3. Observed vs Inferred Distinction

| Label | Meaning | Example |
|-------|---------|---------|
| OBSERVED | Directly measured from data | Trade volume, price, OI |
| INFERRED | Computed from observed data | Absorption candidate, iceberg detection |
| ESTIMATED | Statistical estimate with uncertainty | Volatility regime, trend classification |

All inferred/estimated features are clearly labeled. No inferred behavior is presented as confirmed fact.

## 4. Safety Invariants

- No future data used in feature computation
- All features use only data available at computation time
- Missing data → feature returns None (not 0 or fabricated value)
- Warm-up requirements enforced
- Feature provenance tracked for auditability
