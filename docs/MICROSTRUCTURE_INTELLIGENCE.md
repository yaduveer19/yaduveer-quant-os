# Microstructure Intelligence

## Overview

The Microstructure Intelligence module calculates and validates market
microstructure features from L2 order book and trade data. All features
are computed with causal availability checks (no future information).

## Features

### Price Features
- Best bid/ask
- Mid-price
- Microprice (size-weighted mid)
- Spread (absolute and relative)

### Order Book Features
- Order book imbalance (top level)
- Multi-level order book imbalance
- Bid/ask depth (top N levels)
- Liquidity score
- Liquidity gaps
- Depth changes

### Trade Features
- Executed buy/sell volume
- Cumulative volume delta
- Trade imbalance
- Trade intensity
- Trade-size distribution

### Derived Features
- VWAP (volume-weighted average price)
- Volume profile
- Point of control (POC)
- Value area (70% volume)
- Realized volatility
- Absorption candidates
- Liquidity depletion
- Order book replenishment
- Aggressive trade flow

### Derivatives Features
- Funding rate
- Basis (mark - index)
- Open interest changes

## Implementation

### Existing Modules Reused
- `yq/microstructure.py`: Book features, OBI, OFI, depth analysis
- `yq/quant_math/microstructure.py`: Spread, mid, microprice, VWAP, volume profile, POC, value area

### New Module
- `yq/microstructure_intelligence/`: Integrates existing modules with causal availability tracking

## Feature Availability

Each feature tracks its availability status:
- AVAILABLE: Sufficient data for computation
- WARMING_UP: Insufficient historical data
- MISSING_DATA: Required data not present
- NOT_AVAILABLE: Feature cannot be computed

## Causal Availability

Every feature computation checks:
- Timestamp availability (no future data)
- Warm-up requirements
- Missing data behavior
- Unit tests for each feature

## Safety

- L2 data only (never claimed as L3)
- No iceberg order detection (not implemented)
- No hidden liquidity claims
- Inferred events explicitly labeled with method and confidence
