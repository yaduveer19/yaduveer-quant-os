# EVENT REPLAY SPEC — deterministic replay of recorded market events

Status: implemented in Phase 2 (`python/yq/replay.py`, `python/yq/storage.py`).
Decisions: D-027. Replay output is always labelled **`REPLAY - NOT LIVE`** and is never
presented as live market data.

## 1. Purpose

- Re-run recorded normalized events through the same L2 book, trade window and
  microstructure functions used live.
- Produce a deterministic, reproducible summary (including a SHA-256 feature digest)
  so two runs over the same dataset can be compared byte-for-byte.
- Support research, regression tests and (later) backtesting over recorded sessions
  without touching the live WS path.

## 2. Input

- A `MarketDataStore` (default) or any iterable of normalized event dicts (tests).
- `store.replay_dataset(event_types=None, symbols=None, start_ms=None, end_ms=None,
  batch_size=2000)` reads the `norm/` Parquet dataset through DuckDB in batches and
  yields events ordered by **`exchange_ts_ms ASC, ingest_seq ASC`** (`ingest_seq` is
  the writer's recording order and breaks timestamp ties deterministically).
- Supported event types: `BOOK_SNAPSHOT`, `BOOK_DELTA`, `TRADE`, `MARK_PRICE`, `BBO`.
  Any other type or missing symbol is counted in `invalid_events` and skipped.
- Events without a numeric `exchange_ts_ms` are counted in `missing_timestamp_events`
  and skipped (they cannot be ordered). REST snapshots recorded by the runtime get
  `exchange_ts_ms = snapshot event time or receive time`, so they are included.

## 3. Processing rules

`ReplayEngine(store=None, *, speed=0.0, ...)` with `run(start_ms=None, end_ms=None,
symbols=None, event_types=None, events=None, dataset_label="recorded")`:

- One independent state per symbol: `LocalOrderBook`, `TradeWindow` (windows 1 s, 5 s,
  60 s), OFI/update-rate state, last features.
- Events are applied in the order delivered (`exchange_ts_ms`, `ingest_seq`):
  - `BOOK_SNAPSHOT` → applied with the official buffering rules (deltas buffered while
    `EMPTY`/`SYNCING` are dropped if `u < lastUpdateId`, the first must satisfy
    `U <= lastUpdateId <= u`, and later ones must chain with `pu`). A snapshot that
    cannot be bridged leaves the book INVALID and the replay continues.
  - `BOOK_DELTA` → applied when `VALID` and chained; otherwise buffered (bounded) while
    `EMPTY`/`SYNCING`; a gap marks the book INVALID and increments
    `book_sequence_gaps` / `book_resync_requests`. **Replay never fetches network
    snapshots** — it can only recover when a later recorded `BOOK_SNAPSHOT` appears.
  - `TRADE` → trade window update, aggressor from the recorded `aggressor` field
    (unknown stays unknown), duplicate/missing trade IDs counted in
    `trade_sequence_gaps`.
  - `MARK_PRICE`, `BBO` → update stored mark/BBO state; they do not alter the book.
- Feature computation: after book/trade/BBO events, the same `compute_book_features`,
  `ofi_from_top`, `update_rate` functions as the live pipeline run on the current
  book snapshot and trade window. First features are taken once the book is valid;
  later updates follow the event stream. Feature snapshots are sampled for the response
  (`feature_sample_limit`, default 5) and **all** of them feed the digest.
- `speed`: `0` = as fast as possible (default for tests/research), `1` = original
  wall-clock pacing, `>1` = accelerated. Pacing uses `time.sleep` with a configurable
  sleeper for tests and **never changes outputs** (the digest is identical for every
  speed; verified in tests).
- `start_ms` / `end_ms` are applied by the store query before reading; events passed
  directly via `events=` are used as given.

## 4. Output schema

```json
{
  "ok": true,
  "label": "REPLAY - NOT LIVE",
  "mode": "REPLAY",
  "source": "replay",
  "note": "Replay data is historical/recorded data. It is not live market data.",
  "dataset_label": "live-smoke",
  "events_replayed": 29003,
  "by_type": {"BBO": 26388, "BOOK_DELTA": 1745, "MARK_PRICE": 192, "TRADE": 672, "BOOK_SNAPSHOT": 6},
  "by_symbol": {"BTCUSDT": 0},
  "symbols_seen": ["BNBUSDT", "BTCUSDT", "DOGEUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"],
  "missing_symbol_data": [],
  "first_ts_ms": 0, "last_ts_ms": 0,
  "replay_speed": 0,
  "wall_duration_ms": 7180.36,
  "feature_snapshots": 2386,
  "feature_digest_sha256": "97d521e6…9ee5",
  "feature_sample_interval": 1,
  "features_sample": [],
  "last_features_by_symbol": {},
  "final_books": {"BTCUSDT": {"status": "VALID", "valid": true, "...": "..."}},
  "book_resync_requests": 0,
  "book_sequence_gaps": 0,
  "trade_sequence_gaps": 0,
  "invalid_events": 0,
  "out_of_order_events": 0,
  "missing_timestamp_events": 0,
  "invalid_event_details": [],
  "rule": "…"
}
```

(Field values above are illustrative shapes; the measured live-smoke values are in
section 6.)

## 5. Determinism

`feature_digest_sha256` is computed over a canonical JSON serialization
(`json.dumps(..., sort_keys=True, separators=(",", ":"), default=str)`) of:

1. every computed feature snapshot (per symbol, in replay order), and
2. the final state per symbol: final book view (or status) and trade-window snapshot.

Because the input order is fixed (`exchange_ts_ms`, `ingest_seq`), all feature math is
pure, and replay never uses wall-clock time for feature values, the digest is identical
across runs, across `speed` values and across processes. Timing fields
(`wall_duration_ms`) and the sampled feature list are outside the digest.

`tests/test_storage_replay.py` asserts: identical digest on repeated runs, same digest
with different replay speeds, different digest for a modified input, and that replay
with a recorded snapshot + deltas reproduces the VALID book with zero gaps.

## 6. Measured live replay (2026-12-21 smoke)

The smoke script recorded 30.28 s of live data for 6 symbols, then replayed it twice
read-only through DuckDB/Parquet:

| Item | Value |
|---|---|
| Recorded / replayed events | 29,003 (all rows read) |
| Event mix | `BBO` 26,388 · `BOOK_DELTA` 1,745 · `TRADE` 672 · `MARK_PRICE` 192 · `BOOK_SNAPSHOT` 6 |
| Runs | 2 |
| Digest run 1 | `97d521e6dec8a41bdfbbd6239ec09de372484c438b406054bc3e033eb77f9ee5` |
| Digest run 2 | same |
| Deterministic | yes |
| Feature snapshots | 2,386 |
| Wall duration (run 1) | 7,180 ms (≈ 4,040 events/s including Parquet/DuckDB read) |
| Book sequence gaps / resync requests | 0 / 0 |
| Trade sequence gaps | 0 |
| Invalid events / missing timestamps / out-of-order | 0 / 0 / 0 |
| Final book status (all 6 symbols) | `VALID` |

## 7. Usage

```bash
# from the project root, read-only replay of the recorded dataset
.venv/Scripts/python.exe -c "
import sys; sys.path.insert(0, 'python')
from yq.storage import MarketDataStore
from yq.replay import ReplayEngine
store = MarketDataStore(root='data/market', start_writer=False)
res = ReplayEngine(store).run(symbols=['BTCUSDT', 'ETHUSDT'], dataset_label='demo')
store.stop()
print(res['label'], res['events_replayed'], res['feature_digest_sha256'])
"
```

A reader store (`start_writer=False`) never prunes or writes; it only reads Parquet
through DuckDB with a 256 MB memory limit.

## 8. Limitations

- Replay only reproduces features that are computed from `BOOK_SNAPSHOT`, `BOOK_DELTA`,
  `TRADE`, `MARK_PRICE`, `BBO`. Phase 2 does not persist derived `FEATURE_SNAPSHOT`
  rows to Parquet; the digest is computed on the fly from recorded inputs.
- Replay has no network access: it cannot resync a gapped book from REST. A gap can
  only be repaired by a later recorded `BOOK_SNAPSHOT`; otherwise the symbol's book
  stays INVALID for the rest of the replay and downstream features remain null.
- Data recorded before the runtime started persisting `BOOK_SNAPSHOT` events on
  snapshot application (or any capture that omitted the snapshot) will show an EMPTY /
  INVALID book on replay. The runtime now writes one `BOOK_SNAPSHOT` per applied REST
  snapshot.
- Replay does not run the live DQ monitor, the WS connector, the agent council, the
  risk engine or paper trading; it is the market-data replay layer. Agent/strategy
  replay on top of recorded events is later-phase work.
- Dedupe in the store's bounded seen-key cache and the replay's own event validation
  mean replay counts may differ slightly from a raw capture if duplicate events exist
  in an externally produced dataset.
- Positions in the feature sample are a convenience preview, not a full feature
  export; use the digest and per-symbol final state for equality checks.
