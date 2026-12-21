# PHASE 5 — SOAK TEST SPECIFICATION

Tooling: `scripts/phase5_soak_test.py` (read-only live) and
`scripts/phase5_reliability_benchmark.py` (offline synthetic).

## 1. Soak test

```
.venv/Scripts/python.exe scripts/phase5_soak_test.py --hours 24
.venv/Scripts/python.exe scripts/phase5_soak_test.py --minutes 10 --symbols BTCUSDT,ETHUSDT
.venv/Scripts/python.exe scripts/phase5_soak_test.py --seconds 45 --sample-interval 5 --book-ticker off
```

Options: `--hours/--minutes/--seconds`, `--symbols`, `--sample-interval`, `--out-dir`,
`--store-dir`, `--book-ticker on|off`, `--keep-store`, `--label`.

Behaviour:

- Starts `MarketDataRuntime` against official public Binance USD-M streams (read-only).
- Samples `runtime.status()` + `runtime.reliability()` at the interval.
- Prints a periodic summary line; prints immediately when overall ≠ HEALTHY.
- Writes `docs/PHASE5_SOAK_RESULTS.json` with every sample (thinned to ≤500 samples).
- Stops the runtime and confirms the storage flush.

Collected per sample: throughput, queue depth/delay, processing/feed/storage latency,
book validity and DQ per symbol, storage status/files, reconnects, dropped events,
accounting counters, CPU/RAM/disk.

Report fields: `status`, `coverage_pct`, `elapsed_seconds`, `max_sample_gap_s`,
`first_healthy_s`, `health_counts`, `final`, `storage_final`, `machine`, `samples`.

Status rules:

- `COMPLETE` only when the loop ran to the target and coverage ≥ 95 %.
- Anything else is `INCOMPLETE` with `error` (`KeyboardInterrupt`, exception,
  `COVERAGE_BELOW_95_PERCENT`).
- Exit code 0 only for `COMPLETE`.

Honesty rules (enforced by naming/labels):

- A short development run must be labelled as such (`--label`) and never described as a
  24 h soak.
- A simulated/synthetic run is never called a live soak.
- Soak results are reliability data; they are not evidence of a trading edge.

## 2. Benchmark

```
.venv/Scripts/python.exe scripts/phase5_reliability_benchmark.py --events 6000
.venv/Scripts/python.exe scripts/phase5_reliability_benchmark.py --compare docs/PHASE3_SMOKE_RESULTS.json
```

Offline deterministic workload: 50 % `BOOK_DELTA`, 30 % `TRADE`, 10 % `BBO`,
10 % `MARK_PRICE`, one `BOOK_SNAPSHOT` per symbol, timestamps near wall clock. Measures
flush confirmation, events/s, process CPU (as % of one core), RSS before/after, storage
file count/avg size, write and event→write latency, replay duration twice + digest,
and a queue-monitor sample. Writes `docs/PHASE5_BENCHMARK_RESULTS.json`.

`--compare` attaches previous results as **context only** with
`comparable=false` and an explicit reason (different workload/duration/network).

## 3. Phase 5 runs actually executed

**Soak — 45.02 s development smoke (COMPLETE, coverage 100 %)**

- Command: `phase5_soak_test.py --seconds 45 --sample-interval 5 --book-ticker off`
- 6 symbols, official public streams, temp store, 9 samples, all `DEGRADED` overall.
- Feed: 6/6 `HEALTHY` from t=5.63 s; books 6/6 `VALID` at every sample; 0 reconnects;
  4 865 messages = 4 865 normalized events; 0 dropped, 0 rejected.
- Latency: queue delay p50 0.73 / p95 86.42 / p99 164.06 ms; processing p50 2.06 /
  p95 5.14 / p99 8.21 ms; feed p50 298 / p95 398 / p99 475 ms; storage write p50 40.9 /
  p95 2 506.8 ms (6 batches only).
- Resources (last sample): CPU 39.6 %, RAM 88.1 %, RSS 142.4 MB, disk free 324 GB.
- Storage: 4 871 normalized + 4 865 raw events, 30 files, 166 240 B avg, 4.99 MB,
  0 drops/rejections. Status `STOPPED` after the confirmed shutdown flush.
- Accounting at the last sample: received 4 865 = queued 4 865 = processed 4 865;
  persisted 362 (final 4 871 after the shutdown flush).
- Why `DEGRADED`: storage write p95 2 506.8 ms exceeded the 2 500 ms warn threshold
  (6 samples), and clock sync is reported with its own uncertainty. Not a data-integrity
  failure.

**Benchmark — 6 006 synthetic events**

- 4 430.4 events/s; 82.99 % of one core; RSS 70.55 → 125.35 MB.
- 24 files, 35 139 B avg, 843 336 B total, write p50 1 273.7 ms (one cycle),
  event→write p50 35 093 / p95 62 093 / p99 64 493 ms (buffer/rotation wait).
- Replay: 6 006 events, run1 1.242 s, run2 1.183 s, digest identical (`ff3412…1dce0`),
  0 out-of-order, 6/6 final books `VALID`.

## 4. Not executed

- No 24-hour continuous soak. Do not claim one.
- No forced live disconnect drill inside a live run (unit-tested with stubs only).
- No power-loss/hardware-failure test.
