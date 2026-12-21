# PHASE 5 REPORT — Production Reliability, Data Integrity & Resilience

Date: 2026-12-22 · Version `0.5.0-phase5` · Persisted schema unchanged (`0.2.0`) ·
Reliability layer `reliability_v1` · Branch `main` · Nothing pushed.

## 1. Repository audit findings

- `git log` confirmed `4b8f9d6` ("Phase 4: Quant Research & Strategy Intelligence Engine")
  as HEAD before Phase 5; working tree was clean.
- The brief referenced `python/yq/data/ws_connector.py` and `python/yq/data/orderbook.py`.
  The real layout is `python/yq/ws_connector.py` and `python/yq/orderbook.py` (no `yq/data/`
  package). Phase 5 changed the real files; no duplicate stubs were created.
- Phase 3/4 claims were verified by source and tests, not by report text: storage rotation,
  clock offset, `heapq` top-N, agent gating, 10 strategies, Council, validation, ML and
  locked readiness all exist and their tests pass.
- Confirmed gaps that Phase 5 addressed: no unified health verdict, no explicit event-loss
  ledger (persisted vs processed), no slow-consumer detection, no clock-jump detection, no
  explicit order-book `STALE`, no per-connection health/downtime, storage write failures not
  visible as drops in one place, no soak/benchmark tooling, no venue contract, no
  Reliability Center UI, `/api/reliability` missing.
- Concrete defect found during Phase 5 testing: the reliability `EventLedger` first version
  kept evicted loss-reason keys in the dict (unbounded growth) — fixed to a bounded list with
  a test asserting exactly the cap.
- Design decision corrected during testing: a `pytest`-injected runtime has no connector, so
  connection health must be `UNKNOWN` (`CONNECTOR_DISABLED`), not `UNHEALTHY`.

### Phase 3 limitations — status after Phase 5

| Limitation | Status | Evidence |
|---|---|---|
| Forced live disconnect drill | **OPEN** | reconnect/backoff/retry-cap/book-invalidation are unit-tested with stubs; no forced disconnect during a live run |
| Multi-hour soak | **OPEN** | only a 45.02 s live development smoke ran; no 24 h run |
| Desktop UI visual inspection | **OPEN** | JS syntax + API tests only; Reliability Center not viewed in a browser |
| Queue delay p95 ≈ 736 ms | **IMPROVED (measured, not proven universal)** | 45 s live smoke: queue delay p95 86.4 ms / p99 164.1 ms with `book-ticker off`; different workload than the Phase 3 run |
| Clock uncertainty ≈ 98 ms | **VISIBLE, not reduced** | uncertainty is estimated and exposed per sync; no better network path was introduced |
| Storage latency sample count | **PARTIAL** | soak produced 6 write batches; percentile still small-sample (shown as-is, never "sufficient") |
| Single live venue | **OPEN (by design)** | only Binance USD-M connected; other venues are contract stubs |
| Aggregated L2 only | **UNCHANGED / documented** | no L3 claim anywhere; `data_level=L2_AGGREGATED` |

No limitation was silently marked resolved.

## 2. Files created

- `python/yq/reliability.py` — health model, `EventLedger`, `RateMeter`, `QueueMonitor`,
  `ClockJumpDetector`, `evaluate_data_quality_gate`, `FEATURE_DEPENDENCIES`,
  `resource_snapshot`, `build_reliability_report`.
- `python/yq/venue_contract.py` — capability contract + registry (5 venues, 1 connected).
- `tests/test_phase5_reliability.py` — 22 tests.
- `scripts/phase5_soak_test.py` — configurable read-only live soak with JSON report.
- `scripts/phase5_reliability_benchmark.py` — offline synthetic benchmark.
- `docs/PHASE5_REPORT.md`, `PHASE5_RELIABILITY_SPEC.md`, `PHASE5_DATA_INTEGRITY_SPEC.md`,
  `PHASE5_RECOVERY_SPEC.md`, `PHASE5_OBSERVABILITY_SPEC.md`, `PHASE5_SOAK_TEST_SPEC.md`.
- `docs/PHASE5_SOAK_RESULTS.json`, `docs/PHASE5_BENCHMARK_RESULTS.json` (generated evidence).

## 3. Files modified

- `python/yq/ws_connector.py` — retry cap (`max_retries`, `retries_exhausted`), lifecycle log
  (bounded 200), per-connection `health`/`message_age_ms`/`downtime_ms`, `degraded_after_ms`,
  `subscription_acks`, status fields.
- `python/yq/orderbook.py` — `BOOK_STALE`, `mark_stale()`, `is_stale()`, `stale_transitions`,
  `status_label()`.
- `python/yq/market_runtime.py` — ledger counters (received/queued/processed/persisted/
  rejected/dropped), clock-jump detection, throughput sampling, `reliability()`,
  `_recovery_status()`, status now exposes `throughput`, `ledger`, `reliability_overall`.
- `python/yq/service.py` — `reliability_status()`.
- `python/yq/api.py` — `GET /api/reliability`, `GET /api/venues/contract`.
- `python/yq/core.py`, `config/default.json` — version `0.5.0-phase5`; `stream.reliability`
  thresholds, `reconnect.max_retries`, `degraded_after_ms`.
- `desktop/index.html`, `desktop/app.js` — Reliability Center nav entry, section, renderer,
  polling, badge colours.
- `README.md`, `docs/ARCHITECTURE_MASTER.md`, `MARKET_DATA_SCHEMA.md`, `RISK_ENGINE_SPEC.md`,
  `DEVELOPMENT_ROADMAP.md`, `PHASE_STATUS.md`, `DECISIONS.md` (D-041…D-048).

## 4. Architectural changes

- Reliability is **aggregation only** (`build_reliability_report`) over existing payloads; it
  starts no timers, opens no sockets and does not touch strategy or risk logic.
- Health vocabulary `HEALTHY / DEGRADED / UNHEALTHY / UNKNOWN` with a strict rule: a missing
  required measurement is never `HEALTHY`.
- Socket state and connection health are separate (an open but silent socket is `DEGRADED`).
- `persisted` means the Parquet write was confirmed; buffered events are visible as
  `processed − persisted`.
- Feature dependencies are declared, so a missing L2 source blocks L2 features instead of
  producing zeros.
- The venue contract is metadata only; no second connection exists.

## 5. Reliability improvements

1. Reconnect: exponential backoff + jitter (kept), **retry cap** with explicit exhaustion,
   lifecycle log, downtime accounting, per-connection health.
2. Order book: duplicate/stale/gap/cross/empty handling (kept) plus explicit `STALE`.
3. Queue: bounded (kept) + occupancy, overload, slow-consumer, recovery counters and
   explicit drop reasons (`QUEUE_OVERFLOW`).
4. Clock: offset/uncertainty (kept) + jump detection, sync age, health thresholds; one-way
   delay always labelled an estimate.
5. DQ gate: `ALLOW/ABSTAIN/NO_TRADE` with blocked feature list.
6. Storage: write failures recorded as drops; low-disk and pending backlog surface in health;
   recovery counters exposed; shutdown flush confirmed.
7. Event accounting: six-stage ledger, bounded loss reasons, per-type/per-symbol counters.
8. Observability: `/api/reliability` + `/api/state.stream.ledger` + Reliability Center UI.
9. Tooling: soak test (honest status) and offline benchmark (no invented baselines).

## 6. Before / after

There is no reproducible Phase 3 workload on this machine to re-run like-for-like, so no
before/after speedup is claimed. The Phase 3 numbers came from a live 30 s smoke; Phase 5
numbers come from different runs.

| Metric | Phase 3 (live 30 s, reported) | Phase 5 (live 45 s, measured now) |
|---|---|---|
| Symbols / streams | 6 / bookTicker on | 6 / bookTicker **off** |
| Messages | 28 005 (925/s) | 4 865 (108/s) |
| Queue delay p50/p95/p99 | not split in Phase 3 report | 0.73 / 86.42 / 164.06 ms |
| Processing p50/p95/p99 | 0.01 / 1.66 / 4.58 ms | 2.06 / 5.14 / 8.21 ms |
| Feed p50/p95/p99 | 443 / 748 / 780 ms | 298 / 398 / 475 ms |
| Storage files / avg size | 54 files (Phase 3) | 30 files / 166 240 B |
| Dropped / rejected | 0 / 0 | 0 / 0 |
| Books VALID | 6/6 | 6/6 |

Offline benchmark (6 006 events): 4 430.4 events/s, 82.99 % of one core, 24 files,
35 139 B avg, replay digest `ff34129044e666e7b72c3d3a0bd0f902b7d9c142ed0cfb06bdc2c64c55b1dce0`
identical on two runs, 6/6 final books VALID. Full data:
`docs/PHASE5_BENCHMARK_RESULTS.json`.

## 7. Test commands and exact results

| # | Command | Result |
|---|---|---|
| 1 | `.venv/Scripts/python.exe scripts/phase0_formula_check.py` | 28/28 passed |
| 2 | `.venv/Scripts/python.exe -m pytest -o addopts="" -q` | **156 passed, 1 skipped** (156+1) in 48.20 s |
| 3 | `cargo test --workspace` | **10 passed** |
| 4 | `node --check desktop/app.js` | OK |
| 5 | `.venv/Scripts/python.exe -m pytest tests/test_phase5_reliability.py` | 22 passed |
| 6 | `python scripts/phase5_reliability_benchmark.py --events 6000` | exit 0 (flush confirmed, digest identical, 0 dropped) |
| 7 | `python scripts/phase5_soak_test.py --seconds 45 --sample-interval 5 --book-ticker off` | exit 0, `COMPLETE`, coverage 100 % |

Skip reason: `tests/test_live_smoke.py` (Phase 2 opt-in live test) requires
`YQ_RUN_LIVE_SMOKE=1`; it is skipped by design in the offline suite.

Phase 5 test coverage: ledger bounds/conservation, rate meter, queue overload/recovery,
unknown-without-samples rule, clock health/jump/min-RTT, DQ gate (allow/abstain/no-trade/
missing source/blocked features), DQ-agent contract, book STALE, connector retry cap +
lifecycle + silent-socket health, runtime reliability report + ledger, queue overflow
accounting, storage write failure as drop, unhealthy-component report, connection recency,
health ordering, low-disk + flush confirmation, restart recovery + replay determinism +
source immutability, venue contract honesty, `/api/reliability` + `/api/venues/contract`,
resource snapshot cache.

## 8. Live smoke results (actually executed)

45.02 s, 6 symbols, official public Binance USD-M streams, read-only, temp store:

- Status `COMPLETE` (coverage 100 %, 9 samples, first HEALTHY feed at t=5.63 s).
- Overall `DEGRADED` at every sample: storage write p95 2 506.8 ms just above the
  2 500 ms warn threshold (6 batches) — no data-integrity failure.
- Feed 6/6 `HEALTHY`, books 6/6 `VALID`, 0 reconnects, 4 865 messages = 4 865 events,
  0 dropped, 0 rejected.
- Latency: queue 0.73/86.42/164.06 ms, processing 2.06/5.14/8.21 ms, feed 298/398/475 ms
  (p50/p95/p99).
- Resources: CPU 39.6 %, RAM 88.1 %, RSS 142.4 MB, disk free 324 GB.
- Storage: 4 871 normalized + 4 865 raw events, 30 files, 166 240 B avg, 4.99 MB, 0 drops.
- Accounting at the last sample: 4 865 received = queued = processed, 362 persisted before
  the shutdown flush (final 4 871 after the confirmed flush).

## 9. Soak duration and status

- Executed: **45.02 s development smoke**, `COMPLETE`. Not a 24 h soak.
- No 24-hour continuous run was performed; the tool supports it
  (`--hours 24`), but the environment was not committed to that duration.

## 10. Known limitations

- Reliability Center UI was not visually inspected in a browser.
- No forced live disconnect drill and no power-loss test.
- Only 6 storage write batches in the smoke → storage percentiles are small-sample.
- `bookTicker` was disabled for the soak to reduce load; BBO-path behaviour at full volume
  was not re-measured this phase.
- Clock uncertainty is reported, not reduced; one-way delay remains an estimate.
- Throughput rate is computed between API calls, so it depends on polling cadence.
- `persisted` and `processed` can differ by design (buffered events) — this is visible, not
  hidden, but it means "persisted" lags under light load.

## 11. Remaining blockers

- 24 h soak (OPEN), forced live disconnect drill (OPEN), browser UI pass (OPEN), second
  venue (OPEN, by design), L3 data (not available from these feeds).
- Live execution: all Phase 4 readiness blockers stay open.

## 12. Security and live-trading safety

- No order placement/cancel/modify code was added. No keys, no secrets, no `.env`.
- `LIVE_AUTHORIZED` remains unreachable; `live_locked=true`; `/api/health` still reports
  `mode=PAPER`.
- No hidden override, environment shortcut or undocumented bypass was added.
- Reliability success does not authorize trading; the deterministic Risk Engine keeps the
  final veto.

## 13. Git

Local commit created after all checks (see `git log --oneline -1`); **not pushed**.

## 14. Working tree

Clean after the commit.

## 15. Run instructions

```bash
# full local checks (formula + pytest + cargo)
bash scripts/run_checks.sh

# desktop app
start_yaduveer.bat                       # or:
.venv/Scripts/python.exe desktop/launcher.py --port 8765

# reliability report / venue contract
curl http://127.0.0.1:8765/api/reliability
curl http://127.0.0.1:8765/api/venues/contract

# reliability tooling
.venv/Scripts/python.exe scripts/phase5_soak_test.py --minutes 10
.venv/Scripts/python.exe scripts/phase5_reliability_benchmark.py --events 20000
```

Phase 6 was not started. Phase 5 stops here and waits for explicit approval.
