# Real-Time Data Pipeline

## Overview

The real-time data pipeline provides a reliable, WebSocket-first architecture
for processing market data in real-time. It separates the fast deterministic
trading pipeline from the slower AI research pipeline.

## Pipeline Flow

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

## Components

### WebSocket Data Collector
- Reconnection with exponential backoff
- Heartbeat monitoring
- Sequence-gap detection
- Snapshot resynchronization
- Stale-data detection
- Clock synchronization monitoring
- Backpressure (bounded queues)
- Graceful shutdown
- Duplicate event handling
- Deterministic replay

### Data Quality Monitor
- Staleness detection
- Missing event detection
- Duplicate detection
- Sequence gap tracking
- Schema validation

### Order Book Reconstruction
- L2 aggregated book
- Snapshot/diff synchronization
- Sequence validation
- Book validation

## Queue Management

- Bounded queues (max 10,000 events)
- Backpressure when queue full
- Dropped event counting
- No unbounded memory growth

## Performance Targets (8 GB RAM, Windows 11)

- WebSocket message rate: ~100 msg/sec per symbol
- Processing latency: < 10ms per event
- Queue delay: < 5ms
- Memory usage: < 2 GB for 6 symbols

## Safety

- LLM agents do NOT process every tick
- Fast deterministic pipeline separated from AI research
- No heavyweight infrastructure (Kafka, Kubernetes)
- Optimized for Windows 11 and 8 GB RAM
