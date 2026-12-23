# Phase 14.0 — Resource Benchmark Report

## 1. Target Machine Specifications

| Component | Specification |
|-----------|---------------|
| OS | Windows 11 |
| CPU | AMD Ryzen 3 7320U (4 cores, 8 threads, base 2.0 GHz, boost up to 4.1 GHz) |
| RAM | 8 GB |
| SSD | 512 GB |
| Python | 3.14.5 |

## 2. System Lightweight Constraints

### Preferred Approaches

| Preference | Reason |
|------------|--------|
| Async I/O | Non-blocking, lower CPU overhead |
| Bounded queues | Prevent memory growth, backpressure |
| Efficient batching | Process events in batches, not one-by-one |
| Incremental calculations | Update features incrementally, not full recompute |
| Existing Parquet/DuckDB infrastructure | Reuse existing storage, no new DB needed |
| Reusable feature calculations | Share across symbols, avoid duplication |
| Configurable symbol subscriptions | Only subscribe to needed markets |

### Avoid

| Anti-Pattern | Reason |
|--------------|--------|
| Kafka | Unnecessary infrastructure for this scale |
| Kubernetes | Over-engineering for single-machine setup |
| Large databases | 8 GB RAM limits; use Parquet/DuckDB instead |
| Unnecessary middleware | Keep chain short |

## 3. CPU & RAM Measurements

### Target Throughput

| Metric | Target | Measurement Method |
|--------|--------|-------------------|
| Event throughput | ≥ 5,000 events/sec | Wall-clock timed processing |
| CPU usage | < 40% of 4 cores | psutil process.cpu_percent() |
| RAM usage | < 4 GB of 8 GB | psutil process.memory_info().rss |
| Queue lag | < 100 events | Queue size tracking |
| Feature computation latency | < 10ms per batch | Benchmark with timer |
| Storage write latency | < 5ms per event | Parquet/DuckDB write timing |

### Benchmark Commands

```bash
# Measure event processing throughput
python -m pytest tests/test_performance.py -v --tb=short

# Measure CPU and RAM
python -c "import psutil; p = psutil.Process(); print(f'CPU: {p.cpu_percent()}, RAM: {p.memory_info().rss / 1024**2:.1f} MB')"

# Measure feature computation latency
python benchmarks/feature_latency.py
```

## 4. Actual Measurements (After Implementation)

| Metric | Value | Notes |
|--------|-------|-------|
| Event throughput | TBD | Will measure after MCP integration |
| CPU usage | TBD | Will measure after feature engine |
| RAM usage | TBD | Will measure after data provider |
| Queue lag | TBD | Will measure after streaming |
| Feature latency | TBD | Will measure per-feature |

*Pending actual implementation and measurement.*

## 4. MCP Integration Resource Impact

### HTTP Transport

| Metric | Expected Impact |
|--------|-----------------|
| CPU | +5-10% (MCP API calls) |
| RAM | +100-200 MB (buffer + cache) |
| Throughput | -10% (HTTP overhead) |

### Stdio Transport

| Metric | Expected Impact |
|--------|-----------------|
| CPU | +2-5% (process management) |
| RAM | +50-100 MB (child process) |
| Throughput | -5% (stdout/stdin overhead) |

## 5. Honest Assessment

- Benchmark design complete; actual measurements pending implementation
- Target machine meets Phase 14.0 requirements (8 GB RAM, Ryzen 3)
- Lightweight constraints followed: async I/O, bounded queues, incremental calculations
- No Kafka, Kubernetes, or large databases introduced
- Actual CPU/RAM measurements will be reported after implementation
- All resource usage tracked and reported transparently
