# Market Data Intelligence

## Overview

The Market Data Intelligence module provides autonomous market data acquisition,
validation, storage, and monitoring for YADUVEER QUANT OS. It is the foundation
for all downstream research, backtesting, and paper trading.

## Architecture

```
Exchange
  -> Raw Event Capture
  -> Event Normalization
  -> Schema Validation
  -> Sequence Validation
  -> Order Book Reconstruction
  -> Feature Computation
  -> Strategy Evaluation
  -> Risk Evaluation
  -> Paper Execution
  -> Event Storage
  -> Desktop Dashboard
```

## Modules

### 1. market_data_supervisor.py
Orchestrates all market data operations. Provides a unified interface for
collection, normalization, quality monitoring, storage, recovery, and reporting.

### 2. exchange_registry.py
Registry for exchanges and their adapters. Supports Binance, Bybit, OKX,
Hyperliquid, Deribit (registered as placeholders, requires API keys for live connection).

### 3. instrument_registry.py
Manages tradable instruments with validation, metadata, and availability checks.
Default instruments: BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT, XRPUSDT, PAXGUSDT.

### 4. market_data_normalizer.py
Normalizes raw exchange events into standard internal schema. Handles
TRADE, BBO, L2_ORDERBOOK, MARK_PRICE, INDEX_PRICE, FUNDING_RATE, OPEN_INTEREST.

### 5. data_quality_monitor.py
Monitors data quality across streams. Detects staleness, missing events,
duplicates, sequence gaps, and schema violations.

### 6. data_gap_detector.py
Detects gaps in time series data. Supports time gaps, sequence gaps, and missing intervals.

### 7. data_recovery.py
Provides resumable recovery from data gaps and failures. Implements checkpointing,
backfill, and verification.

### 8. market_data_storage.py
Storage manager with partitioning by symbol, event type, and date. Supports
append, read, and summary operations.

### 9. market_data_catalog.py
Catalogs available market data with coverage information and search capabilities.

### 10. market_data_replay.py
Deterministic replay of stored market data for backtesting and analysis.

### 11. market_data_health.py
Real-time health monitoring of market data streams. Includes alerting.

### 12. market_data_reporter.py
Generates reports on data collection progress, quality, coverage, and system health.

### 13. market_data_scheduler.py
Configurable scheduling for continuous collection, quality checks, and reporting.

### 14. historical_data_collector.py
Resumable historical data collection with pagination, rate limiting, checkpointing,
duplicate detection, and missing interval detection.

### 15. websocket_data_collector.py
Continuous WebSocket collection with reconnection, heartbeats, sequence-gap detection,
snapshot resynchronization, stale-data detection, clock synchronization, backpressure,
graceful shutdown, and duplicate event handling.

## Exchange Connectivity

### Binance USD-M Futures (Primary)
- Status: Registered (requires network for live connection)
- Endpoints: REST + WebSocket
- Data types: TRADE, BBO, L2_ORDERBOOK, CANDLE, MARK_PRICE, INDEX_PRICE, FUNDING_RATE, OPEN_INTEREST, LIQUIDATION

### Future Exchanges (Placeholders)
- Bybit: Adapter registered, requires API key
- OKX: Adapter registered, requires API key
- Hyperliquid: Adapter registered, requires API key
- Deribit: Adapter registered, requires API key

## Data Types

| Type | Description | Source |
|------|-------------|--------|
| TRADE | Executed trades | WebSocket aggTrade |
| BBO | Best bid/ask | WebSocket bookTicker |
| L2_ORDERBOOK | Order book snapshots/deltas | WebSocket depth |
| MARK_PRICE | Mark price + funding | WebSocket markPrice |
| INDEX_PRICE | Index price | WebSocket markPrice |
| FUNDING_RATE | Funding rate | REST + WebSocket |
| OPEN_INTEREST | Open interest | REST |
| LIQUIDATION | Liquidation events | WebSocket (where available) |
| CANDLE | OHLCV (derived from trades) | Derived |

## Safety

- LIVE_AUTHORIZED = UNREACHABLE enforced
- No real-money execution
- All data collection is read-only
- Simulated fills clearly labeled
