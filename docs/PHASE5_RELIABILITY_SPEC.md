# PHASE 5 — RELIABILITY SPECIFICATION

Version: `0.5.0-phase5` · Reliability layer: `reliability_v1` · Date: 2026-12-22

Phase 5 wraps the existing Phase 1–4 engine in a reliability layer. It does not add
strategies, edge claims, or execution. It answers: **is the infrastructure healthy, is
the data trustworthy, and did we lose events?**

## 1. Module map

| Layer | Module | Responsibility |
|---|---|---|
| Connection | `python/yq/ws_connector.py` | Reconnect with exponential backoff + jitter, retry cap, lifecycle log, per-connection health, downtime |
| Sequencing | `python/yq/orderbook.py` | Snapshot/diff sync (`U/u/pu`), duplicate/stale detection, crossing/empty detection, `EMPTY/SYNCING/VALID/INVALID/STALE` |
| Source quality | `python/yq/dataquality.py` | Per-symbol feed states, ages, gaps, overflow counters, clock estimate |
| Clock | `python/yq/clock.py` | `GET /fapi/v1/time` min-RTT midpoint offset + uncertainty |
| Runtime | `python/yq/market_runtime.py` | Bounded queue, single processor, watchdog, ledger counters, reliability report |
| Reliability | `python/yq/reliability.py` (**new**) | Health aggregation, event ledger, queue monitor, clock-jump detector, DQ gate, resource sampling |
| Venues | `python/yq/venue_contract.py` (**new**) | Capability contract for Binance/Bybit/OKX/Hyperliquid/Deribit (5 venues, 1 connected) |
| API | `python/yq/api.py` | `/api/reliability`, `/api/venues/contract` |
| UI | `desktop/index.html`, `desktop/app.js` | Reliability Center screen |

## 2. Health model

Four verdicts, one ordering: `UNHEALTHY > DEGRADED > HEALTHY > UNKNOWN`.

Required subsystems (they gate `overall`): connection, data quality, order books,
storage (when enabled), clock. Informational (never gating): queue, latency,
throughput, resources, replay.

Rules:

1. A missing required measurement is never reported as `HEALTHY`; `UNKNOWN` collapses
   the overall verdict to at most `DEGRADED`.
2. A socket that is open but silent (no message within `degraded_after_ms`) is
   `DEGRADED`. Socket state and health are separate fields: `state=CONNECTED`,
   `health=DEGRADED`.
3. Storage `ERROR`/`LOW_DISK` is `UNHEALTHY`; `DISABLED` is `UNKNOWN`, not healthy.
4. Clock uncertainty `>= clock_uncertainty_block_ms` (default 250 ms) is `UNHEALTHY`.

## 3. Connection lifecycle

Socket states (the ones actually emitted): `STOPPED → CONNECTING → CONNECTED →
RECONNECTING → CONNECTED`, with `DISCONNECTED` on loss. `DEGRADED` is not faked as a
socket state — it is the health verdict. Every state change appends to a bounded
lifecycle log (`from`, `to`, `ts_ms`, `reason`, last 50 returned by the API).

Backoff: `delay = min(max_ms, base_ms · 2^attempt) · (1 + U(0, jitter))`, interruptible
by stop. `stream.reconnect.max_retries = 0` means unlimited; otherwise the loop stops
with `MAX_RETRIES_EXCEEDED` and `retries_exhausted` is incremented. Downtime per
connection and in total is measured from `last_disconnected_at_ms` to the next
successful connect.

Subscription restoration: the plan is a combined-stream URL, so reconnecting restores
all subscriptions in one frame. `acks_received` counts acknowledgement frames; the
Phase 5 pipeline sends no `SUBSCRIBE` frames (documented in `subscription_acks`).

## 4. Queue and backpressure

- Bounded `asyncio.Queue` (`stream.queue_maxsize`, default 20 000).
- Overflow: event counted in `EventLedger.dropped(reason="QUEUE_OVERFLOW")` with event
  type, symbol, count and time range; DQ flag `QUEUE_OVERFLOW`; never silent.
- Occupancy: `< warn_pct` healthy, `>= warn_pct` degraded, `>= critical_pct` overloaded.
- Slow consumer: depth `>= warn_pct` and queue-delay p95 `>= slow_consumer_p95_ms`.
- Recovery: crossing back below the critical band increments `recoveries`.
- Book updates are never discarded to favour UI updates: the processor drains the same
  FIFO for every event type; only an explicit overflow drops, and it is recorded.

## 5. Event accounting (no invented success)

`EventLedger` (bounded to 10–200 distinct loss reasons):

| Stage | Meaning |
|---|---|
| `received` | normalized event handed to the runtime |
| `queued` | accepted into the bounded queue |
| `processed` | book/feature stage completed |
| `persisted` | storage confirmed the Parquet file rename (never on enqueue) |
| `rejected` | failed validation (malformed frames, batch rejections) |
| `dropped` | discarded (queue overflow, storage write failure) |

`persisted < processed` is normal and honest: events can still be buffered. The
Reliability Center shows that gap explicitly.

## 6. Configuration

All thresholds live in `config/default.json → stream.reliability` (values in
`DEFAULT_THRESHOLDS`). Defaults: queue warn/critical 50/80 %, queue p95 500 ms,
slow consumer 750 ms, clock warn/block 50/250 ms, clock age 15 min, clock jump 250 ms,
storage pending 50 %, storage write p95 2 500 ms, disk free warn 2 048 MB, CPU/RAM warn
90 %, resource sample cache 2 000 ms.

`stream.degraded_after_ms` (15 000) controls silent-socket detection.
`stream.reconnect.max_retries` (0 = unlimited).

## 7. Safefy

Phase 5 adds no order route. `LIVE_AUTHORIZED` stays unreachable
(`yq.research.contracts.assert_mode_allowed`). No hidden override or environment
shortcut was added.
