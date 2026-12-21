"""Historical market-data storage: Parquet datasets + DuckDB analytical queries.

Design (docs/MARKET_DATA_STORAGE.md):
  - Parquet is the persistent dataset, partitioned by event type, venue, symbol, date.
  - Raw messages are stored separately from normalized events.
  - One background writer thread owns all disk writes (single-writer design).
  - Bounded in-memory queue with explicit overflow accounting (dropped counter +
    callback for data-quality incidents). No unbounded memory growth.
  - Every file is written to a .tmp file and atomically renamed; recovery removes
    leftover .tmp files and quarantines unreadable Parquet files.
  - DuckDB is used for read-only analytical queries over the Parquet files with a
    memory limit; the whole dataset is never loaded into RAM.
  - Historical data keeps source="ws_native"/"replay" and is never labelled live.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import queue
import re
import shutil
import threading
import time
import uuid
from collections import OrderedDict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from .core import DATA_DIR, now_ms
from .dataquality import LatencyTracker

STORAGE_SCHEMA_VERSION = "0.2.0"
WRITER_VERSION = "yq-marketdata-store/0.2.0"
_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_.-]+$")

COMMON_FIELDS = [
    pa.field("schema_version", pa.string()),
    pa.field("event_id", pa.string()),
    pa.field("event_type", pa.string()),
    pa.field("venue", pa.string()),
    pa.field("market_type", pa.string()),
    pa.field("instrument_id", pa.string()),
    pa.field("symbol", pa.string()),
    pa.field("exchange_ts_ms", pa.int64()),
    pa.field("receive_ts_ms", pa.int64()),
    pa.field("ingest_ts_ms", pa.int64()),
    pa.field("sequence_id", pa.int64()),
    pa.field("prev_sequence_id", pa.int64()),
    pa.field("stream", pa.string()),
    pa.field("source", pa.string()),
    pa.field("quality_status", pa.string()),
    pa.field("quality_flags", pa.string()),
    pa.field("quality_confidence", pa.float64()),
    pa.field("payload_json", pa.string()),
    pa.field("ingest_seq", pa.int64()),
    # Phase 3 additive timestamp instrumentation (schema version stays 0.2.0).
    pa.field("receive_mono_ns", pa.int64()),
    pa.field("processing_start_mono_ns", pa.int64()),
    pa.field("processing_done_mono_ns", pa.int64()),
    pa.field("storage_write_ts_ms", pa.int64()),
]

EXTRA_FIELDS: dict[str, list[pa.Field]] = {
    "TRADE": [
        pa.field("trade_id", pa.int64()), pa.field("first_trade_id", pa.int64()),
        pa.field("last_trade_id", pa.int64()), pa.field("px", pa.float64()),
        pa.field("qty", pa.float64()), pa.field("quote_qty", pa.float64()),
        pa.field("aggressor", pa.string()), pa.field("buyer_maker", pa.bool_()),
        pa.field("aggressor_source", pa.string()), pa.field("transaction_ts_ms", pa.int64()),
    ],
    "BOOK_DELTA": [
        pa.field("first_update_id", pa.int64()), pa.field("last_update_id", pa.int64()),
        pa.field("prev_update_id", pa.int64()), pa.field("bids_json", pa.string()),
        pa.field("asks_json", pa.string()),
    ],
    "BOOK_SNAPSHOT": [
        pa.field("last_update_id", pa.int64()), pa.field("depth", pa.int64()),
        pa.field("bids_json", pa.string()), pa.field("asks_json", pa.string()),
    ],
    "MARK_PRICE": [
        pa.field("mark_px", pa.float64()), pa.field("index_px", pa.float64()),
        pa.field("funding_rate", pa.float64()), pa.field("next_funding_ts_ms", pa.int64()),
        pa.field("mark_avg_px", pa.float64()),
    ],
    "BBO": [
        pa.field("bid_px", pa.float64()), pa.field("bid_qty", pa.float64()),
        pa.field("ask_px", pa.float64()), pa.field("ask_qty", pa.float64()),
        pa.field("update_id", pa.int64()),
    ],
}

RAW_SCHEMA = pa.schema([
    pa.field("receive_ts_ms", pa.int64()),
    pa.field("ingest_seq", pa.int64()),
    pa.field("venue", pa.string()),
    pa.field("stream", pa.string()),
    pa.field("symbol", pa.string()),
    pa.field("raw_json", pa.string()),
    pa.field("parsed", pa.bool_()),
    pa.field("error", pa.string()),
    pa.field("storage_write_ts_ms", pa.int64()),
])


def _schema_for(event_type: str) -> pa.Schema:
    return pa.schema(COMMON_FIELDS + EXTRA_FIELDS.get(event_type, []))


def _date_utc(ms: int) -> str:
    return datetime.fromtimestamp(int(ms) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")


def _i(v: Any) -> int | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _f(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _s(v: Any) -> str | None:
    return None if v is None else str(v)


def _js(v: Any) -> str:
    return json.dumps(v, separators=(",", ":"), sort_keys=True, default=str)


def event_dedupe_key(event: dict) -> str:
    """Reliable duplicate key where the venue supplies a stable identifier."""
    et = str(event.get("event_type") or "")
    venue = str(event.get("venue") or "")
    sym = str(event.get("symbol") or "")
    p = event.get("payload") or {}
    if et == "TRADE" and p.get("trade_id") is not None:
        return f"TRADE|{venue}|{sym}|{p.get('trade_id')}"
    if et == "BOOK_DELTA" and p.get("last_update_id") is not None:
        return (f"BOOK_DELTA|{venue}|{sym}|{p.get('prev_update_id')}|"
                f"{p.get('first_update_id')}|{p.get('last_update_id')}")
    return f"{et}|{venue}|{sym}|{event.get('event_id')}"


def _estimate_event_bytes(event_type: str, event: dict) -> int:
    """Cheap, conservative in-memory size estimate used for buffer bounding/rotation."""
    p = event.get("payload") or {}
    if event_type == "BOOK_SNAPSHOT":
        return 512 + (len(p.get("bids") or []) + len(p.get("asks") or [])) * 18
    if event_type == "BOOK_DELTA":
        return 420 + (len(p.get("bids") or []) + len(p.get("asks") or [])) * 18
    return {"BBO": 400, "TRADE": 540, "MARK_PRICE": 400}.get(event_type, 600)


def _row_for(event: dict, event_type: str, storage_write_ts_ms: int | None = None) -> dict:
    payload = event.get("payload") or {}
    dq = event.get("data_quality") or {}
    flags = dq.get("flags") or []
    row: dict[str, Any] = {
        "receive_mono_ns": _i(event.get("receive_mono_ns")),
        "processing_start_mono_ns": _i(event.get("processing_start_mono_ns")),
        "processing_done_mono_ns": _i(event.get("processing_done_mono_ns")),
        "storage_write_ts_ms": _i(storage_write_ts_ms if storage_write_ts_ms is not None else event.get("storage_write_ts_ms")),
        "schema_version": _s(event.get("schema_version")),
        "event_id": _s(event.get("event_id")),
        "event_type": event_type,
        "venue": _s(event.get("venue")),
        "market_type": _s(event.get("market_type")),
        "instrument_id": _s(event.get("instrument_id")),
        "symbol": _s(event.get("symbol")),
        "exchange_ts_ms": _i(event.get("exchange_ts_ms")),
        "receive_ts_ms": _i(event.get("receive_ts_ms")),
        "ingest_ts_ms": _i(event.get("ingest_ts_ms")),
        "sequence_id": _i(event.get("sequence_id")),
        "prev_sequence_id": _i(event.get("prev_sequence_id")),
        "stream": _s(event.get("stream")),
        "source": _s(event.get("source")),
        "quality_status": _s(dq.get("status")),
        "quality_flags": ",".join(str(f) for f in flags) if flags else "",
        "quality_confidence": _f(dq.get("confidence")),
        "payload_json": _js(payload),
        "ingest_seq": _i(event.get("ingest_seq")),
    }
    if event_type == "TRADE":
        row.update({
            "trade_id": _i(payload.get("trade_id", payload.get("agg_trade_id"))),
            "first_trade_id": _i(payload.get("first_trade_id")),
            "last_trade_id": _i(payload.get("last_trade_id")),
            "px": _f(payload.get("px")), "qty": _f(payload.get("qty")),
            "quote_qty": _f(payload.get("quote_qty")),
            "aggressor": _s(payload.get("aggressor")),
            "buyer_maker": payload.get("buyer_maker") if isinstance(payload.get("buyer_maker"), bool) else None,
            "aggressor_source": _s(payload.get("aggressor_source")),
            "transaction_ts_ms": _i(payload.get("transaction_ts_ms")),
        })
    elif event_type == "BOOK_DELTA":
        row.update({
            "first_update_id": _i(payload.get("first_update_id")),
            "last_update_id": _i(payload.get("last_update_id")),
            "prev_update_id": _i(payload.get("prev_update_id")),
            "bids_json": _js(payload.get("bids") or []),
            "asks_json": _js(payload.get("asks") or []),
        })
    elif event_type == "BOOK_SNAPSHOT":
        row.update({
            "last_update_id": _i(payload.get("last_update_id")),
            "depth": _i(payload.get("depth", len(payload.get("bids") or []))),
            "bids_json": _js(payload.get("bids") or []),
            "asks_json": _js(payload.get("asks") or []),
        })
    elif event_type == "MARK_PRICE":
        row.update({
            "mark_px": _f(payload.get("mark_px")), "index_px": _f(payload.get("index_px")),
            "funding_rate": _f(payload.get("funding_rate")),
            "next_funding_ts_ms": _i(payload.get("next_funding_ts_ms")),
            "mark_avg_px": _f(payload.get("mark_avg_px")),
        })
    elif event_type == "BBO":
        row.update({
            "bid_px": _f(payload.get("bid_px")), "bid_qty": _f(payload.get("bid_qty")),
            "ask_px": _f(payload.get("ask_px")), "ask_qty": _f(payload.get("ask_qty")),
            "update_id": _i(payload.get("update_id")),
        })
    return row


def _decode_event_row(row: dict) -> dict:
    out = dict(row)
    pj = out.pop("payload_json", None)
    try:
        out["payload"] = json.loads(pj) if pj else {}
    except (TypeError, ValueError):
        out["payload"] = {}
    flags = out.get("quality_flags")
    out["quality_flags"] = [f for f in str(flags).split(",") if f] if flags else []
    return out


class MarketDataStore:
    """Single-writer Parquet event store with DuckDB query interface."""

    def __init__(self, root: Path | str | None = None, cfg: dict | None = None, *,
                 clock: Callable[[], int] | None = None,
                 on_incident: Callable[[str, Any], None] | None = None,
                 on_write: Callable[[dict], None] | None = None,
                 start_writer: bool = True) -> None:
        self.cfg = dict(cfg or {})
        self.root = Path(root) if root is not None else (DATA_DIR / "market")
        self.clock = clock or now_ms
        self.on_incident = on_incident
        self.on_write = on_write
        self.raw_dir = self.root / "raw"
        self.norm_dir = self.root / "norm"
        self.manifest_path = self.root / "manifest.json"
        self.norm_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir.mkdir(parents=True, exist_ok=True)

        self.batch_size = max(1, int(self.cfg.get("batch_size", 500)))
        self.flush_interval_s = max(0.05, float(self.cfg.get("flush_interval_ms", 2000)) / 1000.0)
        self.queue_max = max(10, int(self.cfg.get("queue_maxsize", 50000)))
        self.raw_enabled = bool(self.cfg.get("raw_enabled", True))
        self.compression = str(self.cfg.get("compression", "snappy"))
        self.retention_days = max(1, int(self.cfg.get("retention_days", 7)))
        self.max_bytes = max(0, int(self.cfg.get("max_bytes", 2 * 1024 ** 3)))
        self.min_free_disk_mb = max(0, int(self.cfg.get("min_free_disk_mb", 1024)))
        self.prune_interval_s = max(5.0, float(self.cfg.get("prune_interval_sec", 300)))
        self.dedupe_max = max(100, int(self.cfg.get("dedupe_max", 100000)))
        # Phase 3: accumulate rows per partition in bounded buffers and rotate by target
        # size / row count / age. This removes the Phase 2 small-file explosion (one
        # Parquet file per partition per flush cycle).
        self.min_file_bytes = max(4096, int(self.cfg.get("min_file_bytes", 1_000_000)))
        self.rotation_max_rows = max(1, int(self.cfg.get("rotation_max_rows", 50_000)))
        self.rotation_max_age_s = max(0.05, float(self.cfg.get("rotation_max_age_ms", 600_000)) / 1000.0)
        self.max_buffer_bytes = max(self.min_file_bytes, int(self.cfg.get("max_buffer_bytes", 64 * 1024 * 1024)))
        self.max_buffer_rows = max(1000, int(self.cfg.get("max_buffer_rows", 250_000)))

        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._pending: deque[tuple[int, dict]] = deque()
        self._pending_raw: deque[tuple[int, dict]] = deque()
        self._first_pending_mono: float | None = None
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._ingest_seq = 0
        self._stopping = False
        self._writing = False
        self._flush_requested = False
        self._force_flush = False
        self._started = False
        self._last_prune_mono = time.monotonic()
        self._buffers: dict[tuple, dict] = {}
        self._buffered_events = 0
        self._buffered_bytes = 0
        self._buffered_rows_total = 0
        self._files_written = 0
        self._file_count = 0
        self._dataset_bytes = 0
        self._last_write_completed_ts_ms: int | None = None
        self._write_cycles = 0

        self._events_written = 0
        self._raw_written = 0
        self._batches = 0
        self._duplicates = 0
        self._dropped = 0
        self._rejected = 0
        self._errors = 0
        self._consecutive_errors = 0
        self._last_error: str | None = None
        self._last_error_ts_ms: int | None = None
        self._last_write_ts_ms: int | None = None
        self._bytes_written = 0
        self._write_latency = LatencyTracker(5000)
        self._event_to_write_latency = LatencyTracker(5000)
        self._incidents: deque[dict] = deque(maxlen=50)
        self._queue_overflow_notified = False
        self._duck: duckdb.DuckDBPyConnection | None = None
        self._duck_lock = threading.Lock()
        self._recovered: dict = {"tmp_removed": 0, "corrupt_quarantined": 0, "repaired": False}

        self._load_or_create_manifest()
        self._recover()
        self._file_count, self._dataset_bytes = self._count_files()
        if start_writer:
            # Retention pruning runs only for the writer instance; read-only readers
            # must never delete historical partitions just by opening the store.
            self._prune_now()
        self._thread: threading.Thread | None = None
        if start_writer:
            self._start_writer()

    # ------------------------------------------------------------- manifest/recovery
    def _load_or_create_manifest(self) -> None:
        manifest = None
        try:
            if self.manifest_path.exists():
                manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = None
        if not isinstance(manifest, dict):
            manifest = {}
        if manifest.get("schema_version") not in (None, STORAGE_SCHEMA_VERSION):
            self._incident("SCHEMA_VERSION_MISMATCH",
                           {"manifest": manifest.get("schema_version"), "reader": STORAGE_SCHEMA_VERSION})
        manifest.update({
            "schema_version": STORAGE_SCHEMA_VERSION,
            "writer_version": WRITER_VERSION,
            "partitioning": "norm/event_type=<type>/venue=<venue>/symbol=<symbol>/date=YYYY-MM-DD/; raw/venue=<venue>/date=YYYY-MM-DD/",
            "updated_at_ms": self.clock(),
        })
        manifest.setdefault("created_at_ms", self.clock())
        self.manifest = manifest
        self._write_manifest()

    def _write_manifest(self) -> None:
        tmp = self.manifest_path.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps(self.manifest, indent=2), encoding="utf-8")
            os.replace(tmp, self.manifest_path)
        except OSError as exc:
            self._incident("MANIFEST_WRITE_FAILED", str(exc))
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def _recover(self) -> None:
        """Remove leftover temp files and quarantine unreadable Parquet files."""
        removed = 0
        corrupt = 0
        for tmp in list(self.root.rglob("*.tmp")):
            try:
                tmp.unlink()
                removed += 1
            except OSError:
                pass
        for p in list(self.root.rglob("*.parquet")):
            try:
                md = pq.read_metadata(p)
                if md.num_rows < 0:
                    raise ValueError("negative row count")
            except Exception:  # unreadable/incomplete file -> quarantine
                try:
                    p.rename(p.with_suffix(".parquet.corrupt"))
                    corrupt += 1
                except OSError:
                    pass
        self._recovered = {"tmp_removed": removed, "corrupt_quarantined": corrupt,
                           "repaired": bool(removed or corrupt)}
        if removed or corrupt:
            self._incident("RECOVERY_PERFORMED", dict(self._recovered))

    def _incident(self, kind: str, detail: Any) -> None:
        self._incidents.appendleft({"ts_ms": self.clock(), "kind": kind, "detail": detail})
        if self.on_incident is not None:
            try:
                self.on_incident(kind, detail)
            except Exception:
                pass

    # ------------------------------------------------------------- lifecycle
    def _start_writer(self) -> None:
        if self._started:
            return
        self._started = True
        self._stopping = False
        self._thread = threading.Thread(target=self._writer_loop, name="yq-market-store", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        with self._cv:
            if self._stopping and (self._thread is None or not self._thread.is_alive()):
                return
            self._stopping = True
            self._flush_requested = True
            self._cv.notify_all()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        with self._duck_lock:
            if self._duck is not None:
                try:
                    self._duck.close()
                except Exception:
                    pass
                self._duck = None

    close = stop
    shutdown = stop

    def __enter__(self) -> "MarketDataStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # ------------------------------------------------------------- public write API
    def write_event(self, event: dict, *, blocking: bool = False) -> bool:
        """Enqueue one normalized event for the writer thread (non-blocking by default).

        Returns False when rejected (invalid, duplicate, queue full, stopped).
        """
        if not isinstance(event, dict) or not event.get("event_type") or not event.get("symbol") or not event.get("venue"):
            with self._lock:
                self._rejected += 1
            return False
        key = event_dedupe_key(event)
        with self._cv:
            if self._stopping:
                self._rejected += 1
                return False
            if len(self._pending) >= self.queue_max:
                self._dropped += 1
                self._incident("QUEUE_OVERFLOW", {"dropped": 1, "symbol": event.get("symbol"),
                                                  "event_type": event.get("event_type")})
                return False
            if key in self._seen:
                self._duplicates += 1
                return False
            self._remember_key_locked(key)
            self._ingest_seq += 1
            seq = self._ingest_seq
            stamped = dict(event)
            stamped["ingest_seq"] = seq
            stamped.setdefault("ingest_ts_ms", self.clock())
            self._pending.append((seq, stamped))
            if self._first_pending_mono is None:
                self._first_pending_mono = time.monotonic()
            self._cv.notify_all()
            if blocking:
                while self._pending and not self._stopping:
                    self._cv.wait(timeout=0.5)
        return True

    def write_raw(self, record: dict) -> bool:
        """Enqueue one raw message record (kept separate from normalized events)."""
        if not isinstance(record, dict):
            return False
        with self._cv:
            if self._stopping or not self.raw_enabled:
                return False
            if len(self._pending_raw) >= self.queue_max:
                self._dropped += 1
                if not self._queue_overflow_notified:
                    self._queue_overflow_notified = True
                    self._incident("RAW_QUEUE_OVERFLOW", {"dropped": 1})
                return False
            self._ingest_seq += 1
            seq = self._ingest_seq
            self._pending_raw.append((seq, {**record, "ingest_seq": seq}))
            if self._first_pending_mono is None:
                self._first_pending_mono = time.monotonic()
            self._cv.notify_all()
        return True

    def write_batch(self, events: Iterable[dict], *, raw: Iterable[dict] | None = None,
                    flush: bool = True) -> dict:
        """Enqueue a batch (and flush by default). Returns counters for this call."""
        accepted = duplicates_before = dropped_before = rejected_before = 0
        with self._lock:
            duplicates_before = self._duplicates
            dropped_before = self._dropped
            rejected_before = self._rejected
        for ev in events or []:
            if self.write_event(ev):
                accepted += 1
        for rec in raw or []:
            self.write_raw(rec)
        if flush:
            self.flush()
        with self._lock:
            return {
                "accepted": accepted,
                "duplicates": self._duplicates - duplicates_before,
                "dropped": self._dropped - dropped_before,
                "rejected": self._rejected - rejected_before,
            }

    def _remember_key_locked(self, key: str) -> None:
        self._seen[key] = None
        while len(self._seen) > self.dedupe_max:
            self._seen.popitem(last=False)

    def flush(self, timeout: float = 10.0) -> bool:
        """Wait until all queued records AND buffered partition rows are written to disk."""
        deadline = time.monotonic() + timeout
        with self._cv:
            if not self._started:
                # No writer thread: write synchronously so direct/tests use works.
                self._flush_sync_locked()
                return True
            self._force_flush = True
            self._flush_requested = True
            self._cv.notify_all()
            while (self._pending or self._pending_raw or self._writing or self._buffers
                   or self._force_flush) and time.monotonic() < deadline:
                self._cv.wait(timeout=0.1)
            return not (self._pending or self._pending_raw or self._writing or self._buffers)

    def _flush_sync_locked(self) -> None:
        events = list(self._pending)
        raws = list(self._pending_raw)
        self._pending.clear()
        self._pending_raw.clear()
        self._first_pending_mono = None
        if events or raws:
            self._buffer_items_locked(events, raws)
        due = self._select_due_buffers_locked(force=True)
        if due:
            res: dict = {}
            ok, err = True, None
            try:
                res = self._write_due(due)
            except Exception as exc:
                ok, err = False, f"{type(exc).__name__}: {exc}"
                res = {"duration_ms": 0.0, "files": 0, "events_written": 0, "raw_written": 0,
                       "events_total": sum(len(b["items"]) for k, b in due if k[0] == "norm"),
                       "raw_total": sum(len(b["items"]) for k, b in due if k[0] == "raw")}
            self._finish_cycle_locked(res, ok, err)
            self._notify_write(res, ok, err)

    # ------------------------------------------------------------- partition buffers
    def _buffer_items_locked(self, stamped: list[tuple[int, dict]], raws: list[tuple[int, dict]]) -> None:
        now_mono = time.monotonic()
        for seq, ev in stamped:
            et = str(ev.get("event_type"))
            venue = str(ev.get("venue") or "UNKNOWN")
            sym = str(ev.get("symbol") or "UNKNOWN")
            if not (_SAFE_TOKEN.match(et) and _SAFE_TOKEN.match(venue) and _SAFE_TOKEN.match(sym)):
                self._dropped += 1
                self._incident("UNSAFE_PARTITION_TOKEN", {"event_type": et, "venue": venue, "symbol": sym})
                continue
            ts = ev.get("exchange_ts_ms")
            if ts is None:
                ts = ev.get("receive_ts_ms")
            if ts is None:
                ts = self.clock()
            date = _date_utc(int(ts))
            key = ("norm", et, venue, sym, date)
            buf = self._buffers.get(key)
            if buf is None:
                buf = {"items": [], "est_bytes": 0, "first_mono": now_mono,
                       "first_seq": seq, "last_seq": seq}
                self._buffers[key] = buf
            est = _estimate_event_bytes(et, ev)
            buf["items"].append((seq, ev))
            buf["last_seq"] = seq
            buf["est_bytes"] += est
            self._buffered_events += 1
            self._buffered_bytes += est
        for seq, rec in raws:
            venue = str(rec.get("venue") or "UNKNOWN")
            if not _SAFE_TOKEN.match(venue):
                self._dropped += 1
                self._incident("UNSAFE_PARTITION_TOKEN", {"venue": venue, "dataset": "raw"})
                continue
            date = _date_utc(int(rec.get("receive_ts_ms") or self.clock()))
            key = ("raw", venue, date)
            buf = self._buffers.get(key)
            if buf is None:
                buf = {"items": [], "est_bytes": 0, "first_mono": now_mono,
                       "first_seq": seq, "last_seq": seq}
                self._buffers[key] = buf
            est = 280 + len(str(rec.get("raw_json") or ""))
            buf["items"].append((seq, rec))
            buf["last_seq"] = seq
            buf["est_bytes"] += est
            self._buffered_events += 1
            self._buffered_bytes += est

    def _select_due_buffers_locked(self, *, force: bool = False) -> list[tuple[tuple, dict]]:
        """Pick partition buffers ready for safe rotation and remove them from the map."""
        now_mono = time.monotonic()
        keys: list[tuple] = []
        for key, buf in self._buffers.items():
            if (force or len(buf["items"]) >= self.rotation_max_rows
                    or buf["est_bytes"] >= self.min_file_bytes
                    or (now_mono - buf["first_mono"]) >= self.rotation_max_age_s):
                keys.append(key)
        selected = set(keys)
        if (len(keys) < len(self._buffers)
                and (self._buffered_bytes > self.max_buffer_bytes or self._buffered_events > self.max_buffer_rows)):
            sim_bytes = self._buffered_bytes - sum(self._buffers[k]["est_bytes"] for k in keys)
            sim_rows = self._buffered_events - sum(len(self._buffers[k]["items"]) for k in keys)
            remaining = [k for k in self._buffers if k not in selected]
            remaining.sort(key=lambda k: (-self._buffers[k]["est_bytes"], self._buffers[k]["first_mono"]))
            for k in remaining:
                if sim_bytes <= self.max_buffer_bytes and sim_rows <= self.max_buffer_rows:
                    break
                keys.append(k)
                selected.add(k)
                sim_bytes -= self._buffers[k]["est_bytes"]
                sim_rows -= len(self._buffers[k]["items"])
        out: list[tuple[tuple, dict]] = []
        for key in keys:
            buf = self._buffers.pop(key, None)
            if buf is None:
                continue
            self._buffered_events -= len(buf["items"])
            self._buffered_bytes -= buf["est_bytes"]
            out.append((key, buf))
        return out

    # ------------------------------------------------------------- writer thread
    def _writer_loop(self) -> None:
        while True:
            due: list[tuple[tuple, dict]] = []
            with self._cv:
                while True:
                    now = time.monotonic()
                    stop_or_force = self._stopping or self._force_flush
                    if self._pending or self._pending_raw:
                        if self._first_pending_mono is None:
                            self._first_pending_mono = now
                        ready = (stop_or_force or len(self._pending) >= self.batch_size
                                 or len(self._pending_raw) >= self.batch_size
                                 or (now - self._first_pending_mono) >= self.flush_interval_s)
                        if ready:
                            evs = [self._pending.popleft() for _ in range(min(self.batch_size, len(self._pending)))]
                            raws = [self._pending_raw.popleft() for _ in range(min(self.batch_size, len(self._pending_raw)))]
                            if evs or raws:
                                self._buffer_items_locked(evs, raws)
                            if not self._pending and not self._pending_raw:
                                self._first_pending_mono = None
                    drain_done = not self._pending and not self._pending_raw
                    due = self._select_due_buffers_locked(force=stop_or_force and drain_done)
                    if due:
                        self._writing = True
                        break
                    if (self._pending or self._pending_raw) and (
                            stop_or_force or len(self._pending) >= self.batch_size
                            or len(self._pending_raw) >= self.batch_size):
                        continue
                    if self._stopping and not self._pending and not self._pending_raw and not self._buffers:
                        self._writing = False
                        self._cv.notify_all()
                        return
                    if self._force_flush and not self._buffers and not self._pending and not self._pending_raw:
                        self._force_flush = False
                        self._flush_requested = False
                        self._cv.notify_all()
                        continue
                    self._cv.wait(timeout=0.05 if (self._buffers or self._pending or self._pending_raw) else 0.25)
            ok, err = True, None
            res: dict = {}
            try:
                res = self._write_due(due)
            except Exception as exc:  # storage failure never crashes the feed
                ok = False
                err = f"{type(exc).__name__}: {exc}"
                res = {"duration_ms": 0.0, "files": 0, "events_written": 0, "raw_written": 0,
                       "events_total": sum(len(b["items"]) for k, b in due if k[0] == "norm"),
                       "raw_total": sum(len(b["items"]) for k, b in due if k[0] == "raw")}
            with self._cv:
                self._finish_cycle_locked(res, ok, err)
                self._writing = False
                if not self._pending and not self._pending_raw and not self._writing:
                    if not self._force_flush:
                        self._flush_requested = False
                self._cv.notify_all()
            self._notify_write(res, ok, err)
            # periodic retention maintenance (outside the lock while scanning)
            if time.monotonic() - self._last_prune_mono >= self.prune_interval_s:
                self._last_prune_mono = time.monotonic()
                try:
                    self._prune_now()
                except Exception as exc:
                    self._incident("PRUNE_FAILED", str(exc))

    def _finish_cycle_locked(self, res: dict, ok: bool, err: str | None) -> None:
        self._write_cycles += 1
        if ok:
            self._batches += 1
            self._last_write_ts_ms = res.get("write_ts_ms") or self.clock()
            self._last_write_completed_ts_ms = self._last_write_ts_ms
            self._consecutive_errors = 0
            self._write_latency.add(res.get("duration_ms"))
            for v in res.get("event_to_write_ms") or []:
                self._event_to_write_latency.add(v)
            self._events_written += int(res.get("events_written", 0))
            self._raw_written += int(res.get("raw_written", 0))
            self._files_written += int(res.get("files", 0))
            self._queue_overflow_notified = False
        else:
            self._errors += 1
            self._consecutive_errors += 1
            self._last_error = err
            self._last_error_ts_ms = self.clock()
            lost = int(res.get("events_total", 0)) + int(res.get("raw_total", 0))
            if lost:
                self._dropped += lost
            self._incident("WRITE_FAILED", {"error": err, "lost_events": lost})

    def _notify_write(self, res: dict, ok: bool, err: str | None) -> None:
        if self.on_write is None:
            return
        try:
            self.on_write({"ok": ok, "error": err, "duration_ms": res.get("duration_ms"),
                           "files": res.get("files", 0), "events_written": res.get("events_written", 0),
                           "raw_written": res.get("raw_written", 0), "write_ts_ms": res.get("write_ts_ms"),
                           "event_to_write_ms": list(res.get("event_to_write_ms") or [])})
        except Exception:
            pass

    def _atomic_write(self, target_dir: Path, table: pa.Table, first_seq: int = 0, last_seq: int = 0) -> int:
        target_dir.mkdir(parents=True, exist_ok=True)
        name = f"part-{int(first_seq):012d}-{int(last_seq):012d}-{uuid.uuid4().hex[:6]}.parquet"
        final = target_dir / name
        tmp = target_dir / f".{final.name}.tmp"
        try:
            pq.write_table(table, tmp, compression=self.compression)
            os.replace(tmp, final)
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            raise
        size = final.stat().st_size
        with self._lock:
            self._bytes_written += size
            self._file_count += 1
            self._dataset_bytes += size
        return size

    def _write_due(self, due: list[tuple[tuple, dict]]) -> dict:
        t0 = time.perf_counter()
        write_ts = self.clock()
        files = events_written = raw_written = events_total = raw_total = 0
        event_lat: list[float] = []
        for key, buf in due:
            items = buf["items"]
            if key[0] == "norm":
                _, et, venue, sym, date = key
                events_total += len(items)
                schema = _schema_for(et)
                rows = [_row_for(ev, et, storage_write_ts_ms=write_ts) for _seq, ev in items]
                table = pa.Table.from_pylist(rows, schema=schema)
                target = (self.norm_dir / f"event_type={et}" / f"venue={venue}" / f"symbol={sym}" / f"date={date}")
                self._atomic_write(target, table, buf["first_seq"], buf["last_seq"])
                files += 1
                events_written += len(items)
                for _seq, ev in items:
                    rx = ev.get("receive_ts_ms")
                    if isinstance(rx, (int, float)):
                        event_lat.append(max(0.0, float(write_ts) - float(rx)))
            else:
                _, venue, date = key
                raw_total += len(items)
                rows = [{
                    "receive_ts_ms": _i(r.get("receive_ts_ms")),
                    "ingest_seq": _i(r.get("ingest_seq")),
                    "venue": _s(r.get("venue") or venue),
                    "stream": _s(r.get("stream")),
                    "symbol": _s(r.get("symbol")),
                    "raw_json": _s(r.get("raw_json")),
                    "parsed": bool(r.get("parsed", True)),
                    "error": _s(r.get("error")),
                    "storage_write_ts_ms": write_ts,
                } for _seq, r in items]
                table = pa.Table.from_pylist(rows, schema=RAW_SCHEMA)
                target = self.raw_dir / f"venue={venue}" / f"date={date}"
                self._atomic_write(target, table, buf["first_seq"], buf["last_seq"])
                files += 1
                raw_written += len(items)
        return {
            "duration_ms": (time.perf_counter() - t0) * 1000.0,
            "files": files, "events_written": events_written, "raw_written": raw_written,
            "events_total": events_total, "raw_total": raw_total,
            "event_to_write_ms": event_lat, "write_ts_ms": write_ts,
        }

    # ------------------------------------------------------------- retention/disk
    def _disk(self) -> dict:
        try:
            u = shutil.disk_usage(self.root)
            return {"total_bytes": u.total, "used_bytes": u.used, "free_bytes": u.free,
                    "free_mb": round(u.free / (1024 * 1024), 1)}
        except OSError as exc:
            return {"total_bytes": None, "used_bytes": None, "free_bytes": None,
                    "free_mb": None, "error": str(exc)}

    def _dataset_sizes(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for base in (self.norm_dir, self.raw_dir):
            if not base.exists():
                continue
            for date_dir in base.rglob("date=*"):
                if not date_dir.is_dir():
                    continue
                date = date_dir.name.split("=", 1)[1]
                if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
                    continue
                size = 0
                for p in date_dir.rglob("*.parquet"):
                    try:
                        size += p.stat().st_size
                    except OSError:
                        pass
                out[date] = out.get(date, 0) + size
        return out

    def _count_files(self) -> tuple[int, int]:
        files = 0
        size = 0
        for base in (self.norm_dir, self.raw_dir):
            if not base.exists():
                continue
            for p in base.rglob("*.parquet"):
                files += 1
                try:
                    size += p.stat().st_size
                except OSError:
                    pass
        return files, size

    def _prune_now(self) -> dict:
        """Delete date partitions older than retention_days and enforce max_bytes."""
        result = {"files_removed": 0, "bytes_freed": 0, "dates_removed": []}
        cutoff = (datetime.now(timezone.utc) - timedelta(days=self.retention_days)).strftime("%Y-%m-%d")
        by_date = self._dataset_sizes()
        def drop_date(date: str) -> None:
            for base in (self.norm_dir, self.raw_dir):
                for d in list(base.rglob(f"date={date}")):
                    if not d.is_dir():
                        continue
                    for p in d.rglob("*.parquet"):
                        try:
                            result["bytes_freed"] += p.stat().st_size
                            result["files_removed"] += 1
                        except OSError:
                            pass
                    shutil.rmtree(d, ignore_errors=True)
            result["dates_removed"].append(date)
        for date in sorted(by_date):
            if date < cutoff:
                drop_date(date)
                by_date.pop(date, None)
        if self.max_bytes > 0:
            total = sum(by_date.values())
            for date in sorted(by_date):
                if total <= self.max_bytes:
                    break
                total -= by_date[date]
                drop_date(date)
        # remove now-empty parent directories (safe, root dirs are kept)
        for base in (self.norm_dir, self.raw_dir):
            if not base.exists():
                continue
            for d in sorted([x for x in base.rglob("*") if x.is_dir()], key=lambda p: len(str(p)), reverse=True):
                try:
                    if not any(d.iterdir()):
                        d.rmdir()
                except OSError:
                    pass
        if result["files_removed"]:
            self._last_prune_result = result
            with self._lock:
                self._file_count, self._dataset_bytes = self._count_files()
            self._incident("RETENTION_PRUNED", result)
        return result

    def prune(self) -> dict:
        res = self._prune_now()
        self._last_prune_mono = time.monotonic()
        return res

    # ------------------------------------------------------------- DuckDB queries
    def _duck_con(self) -> duckdb.DuckDBPyConnection:
        with self._duck_lock:
            if self._duck is None:
                con = duckdb.connect(":memory:")
                con.execute("SET memory_limit='256MB'")
                con.execute("SET threads=2")
                self._duck = con
            return self._duck

    def _dataset_files(self, dataset: str, event_type: str | None = None,
                       symbol: str | None = None, start_ms: int | None = None,
                       end_ms: int | None = None, venue: str | None = None) -> list[str]:
        base = self.norm_dir if dataset == "norm" else self.raw_dir
        if not base.exists():
            return []
        files: list[str] = []
        start_date = _date_utc(start_ms) if start_ms is not None else None
        end_date = _date_utc(end_ms) if end_ms is not None else None
        if dataset == "norm":
            et_pat = event_type if event_type and _SAFE_TOKEN.match(event_type) else "*"
            sym_pat = symbol.upper() if symbol and _SAFE_TOKEN.match(symbol.upper()) else "*"
            venue_pat = venue if venue and _SAFE_TOKEN.match(venue) else "*"
            pattern = f"event_type={et_pat}/venue={venue_pat}/symbol={sym_pat}/date=*/*.parquet"
            for p in base.glob(pattern):
                date = None
                for part in p.parts:
                    if part.startswith("date="):
                        date = part.split("=", 1)[1]
                if start_date and date and date < start_date:
                    continue
                if end_date and date and date > end_date:
                    continue
                files.append(str(p))
        else:
            venue_pat = venue if venue and _SAFE_TOKEN.match(venue) else "*"
            for p in base.glob(f"venue={venue_pat}/date=*/*.parquet"):
                date = None
                for part in p.parts:
                    if part.startswith("date="):
                        date = part.split("=", 1)[1]
                if start_date and date and date < start_date:
                    continue
                if end_date and date and date > end_date:
                    continue
                files.append(str(p))
        return sorted(files)

    @staticmethod
    def _sql_files(files: list[str]) -> str:
        return "[" + ",".join("'" + f.replace("'", "''") + "'" for f in files) + "]"

    def query_events(self, *, event_type: str | None = None, symbol: str | None = None,
                     start_ms: int | None = None, end_ms: int | None = None,
                     limit: int = 1000, offset: int = 0, order: str = "asc") -> list[dict]:
        """Query normalized events through DuckDB (payload decoded)."""
        limit = max(1, min(200000, int(limit)))
        offset = max(0, int(offset))
        files = self._dataset_files("norm", event_type=event_type, symbol=symbol,
                                    start_ms=start_ms, end_ms=end_ms)
        if not files:
            return []
        where = []
        params: list[Any] = []
        if event_type:
            where.append("event_type = ?")
            params.append(event_type)
        if symbol:
            where.append("symbol = ?")
            params.append(symbol.upper())
        if start_ms is not None:
            where.append("exchange_ts_ms >= ?")
            params.append(int(start_ms))
        if end_ms is not None:
            where.append("exchange_ts_ms <= ?")
            params.append(int(end_ms))
        sql = (
            "SELECT schema_version, event_id, event_type, venue, market_type, instrument_id, symbol, "
            "exchange_ts_ms, receive_ts_ms, ingest_ts_ms, sequence_id, prev_sequence_id, stream, source, "
            "quality_status, quality_flags, quality_confidence, payload_json, ingest_seq "
            f"FROM read_parquet({self._sql_files(files)}, union_by_name=true)"
            + (" WHERE " + " AND ".join(where) if where else "")
            + f" ORDER BY exchange_ts_ms {'ASC' if order.lower() != 'desc' else 'DESC'} NULLS LAST, ingest_seq "
            + f"LIMIT {limit} OFFSET {offset}"
        )
        con = self._duck_con()
        try:
            cur = con.execute(sql, params)
            cols = [d[0] for d in cur.description]
            return [_decode_event_row(dict(zip(cols, row))) for row in cur.fetchall()]
        except duckdb.Error:
            return []

    def query_trades(self, *, symbol: str | None = None, start_ms: int | None = None,
                     end_ms: int | None = None, limit: int = 10000) -> list[dict]:
        limit = max(1, min(500000, int(limit)))
        files = self._dataset_files("norm", event_type="TRADE", symbol=symbol,
                                    start_ms=start_ms, end_ms=end_ms)
        if not files:
            return []
        where = []
        params: list[Any] = []
        if symbol:
            where.append("symbol = ?")
            params.append(symbol.upper())
        if start_ms is not None:
            where.append("exchange_ts_ms >= ?")
            params.append(int(start_ms))
        if end_ms is not None:
            where.append("exchange_ts_ms <= ?")
            params.append(int(end_ms))
        sql = (
            "SELECT trade_id, symbol, venue, px, qty, quote_qty, aggressor, buyer_maker, aggressor_source, "
            "first_trade_id, last_trade_id, exchange_ts_ms, receive_ts_ms, sequence_id, ingest_seq "
            f"FROM read_parquet({self._sql_files(files)}, union_by_name=true)"
            + (" WHERE " + " AND ".join(where) if where else "")
            + " ORDER BY exchange_ts_ms ASC NULLS LAST, ingest_seq ASC "
            + f"LIMIT {limit}"
        )
        con = self._duck_con()
        try:
            cur = con.execute(sql, params)
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
        except duckdb.Error:
            return []

    def query_order_book_events(self, *, symbol: str | None = None,
                                event_type: str = "BOOK_DELTA",
                                start_ms: int | None = None, end_ms: int | None = None,
                                limit: int = 5000) -> list[dict]:
        if event_type not in ("BOOK_DELTA", "BOOK_SNAPSHOT"):
            return []
        limit = max(1, min(200000, int(limit)))
        files = self._dataset_files("norm", event_type=event_type, symbol=symbol,
                                    start_ms=start_ms, end_ms=end_ms)
        if not files:
            return []
        where = []
        params: list[Any] = []
        if symbol:
            where.append("symbol = ?")
            params.append(symbol.upper())
        if start_ms is not None:
            where.append("exchange_ts_ms >= ?")
            params.append(int(start_ms))
        if end_ms is not None:
            where.append("exchange_ts_ms <= ?")
            params.append(int(end_ms))
        if event_type == "BOOK_DELTA":
            cols = ("event_id, symbol, first_update_id, last_update_id, prev_update_id, bids_json, asks_json, "
                    "exchange_ts_ms, receive_ts_ms, sequence_id, prev_sequence_id, ingest_seq")
        else:
            cols = ("event_id, symbol, last_update_id, depth, bids_json, asks_json, exchange_ts_ms, "
                    "receive_ts_ms, ingest_seq")
        sql = (
            f"SELECT {cols} FROM read_parquet({self._sql_files(files)}, union_by_name=true)"
            + (" WHERE " + " AND ".join(where) if where else "")
            + " ORDER BY exchange_ts_ms ASC NULLS LAST, ingest_seq ASC "
            + f"LIMIT {limit}"
        )
        con = self._duck_con()
        try:
            cur = con.execute(sql, params)
            names = [d[0] for d in cur.description]
            out = []
            for row in cur.fetchall():
                d = dict(zip(names, row))
                d["bids"] = json.loads(d.pop("bids_json") or "[]")
                d["asks"] = json.loads(d.pop("asks_json") or "[]")
                out.append(d)
            return out
        except duckdb.Error:
            return []

    def replay_dataset(self, *, event_types: Iterable[str] | None = None,
                       symbols: Iterable[str] | None = None, start_ms: int | None = None,
                       end_ms: int | None = None, batch_size: int = 2000) -> Iterator[dict]:
        """Stream recorded events in deterministic timestamp order.

        Order: exchange_ts_ms ASC, ingest_seq ASC (recording order breaks ties).
        Rows are fetched in batches, so the full dataset is never loaded into RAM.
        """
        types = list(event_types) if event_types else None
        syms = [s.upper() for s in symbols] if symbols else None
        files: list[str] = []
        if types:
            for et in types:
                if syms:
                    for s in syms:
                        files += self._dataset_files("norm", event_type=et, symbol=s,
                                                     start_ms=start_ms, end_ms=end_ms)
                else:
                    files += self._dataset_files("norm", event_type=et, symbol=None,
                                                 start_ms=start_ms, end_ms=end_ms)
        else:
            if syms:
                for s in syms:
                    files += self._dataset_files("norm", event_type=None, symbol=s,
                                                 start_ms=start_ms, end_ms=end_ms)
            else:
                files += self._dataset_files("norm", event_type=None, symbol=None,
                                             start_ms=start_ms, end_ms=end_ms)
        files = sorted(set(files))
        if not files:
            return
        where = []
        params: list[Any] = []
        if types:
            where.append("event_type IN (" + ",".join("?" * len(types)) + ")")
            params.extend(types)
        if syms:
            where.append("symbol IN (" + ",".join("?" * len(syms)) + ")")
            params.extend(syms)
        if start_ms is not None:
            where.append("exchange_ts_ms >= ?")
            params.append(int(start_ms))
        if end_ms is not None:
            where.append("exchange_ts_ms <= ?")
            params.append(int(end_ms))
        sql = (
            "SELECT schema_version, event_id, event_type, venue, market_type, instrument_id, symbol, "
            "exchange_ts_ms, receive_ts_ms, ingest_ts_ms, sequence_id, prev_sequence_id, stream, source, "
            "quality_status, quality_flags, quality_confidence, payload_json, ingest_seq "
            f"FROM read_parquet({self._sql_files(files)}, union_by_name=true)"
            + (" WHERE " + " AND ".join(where) if where else "")
            + " ORDER BY exchange_ts_ms ASC NULLS LAST, ingest_seq ASC"
        )
        con = self._duck_con()
        try:
            cur = con.execute(sql, params)
        except duckdb.Error:
            return
        cols = [d[0] for d in cur.description]
        while True:
            rows = cur.fetchmany(max(1, int(batch_size)))
            if not rows:
                break
            for row in rows:
                yield _decode_event_row(dict(zip(cols, row)))

    # ------------------------------------------------------------- status
    def get_storage_status(self) -> dict:
        disk = self._disk()
        with self._lock:
            queue_depth = len(self._pending)
            raw_queue_depth = len(self._pending_raw)
            status = "HEALTHY"
            if self._stopping:
                status = "STOPPED"
            elif self._consecutive_errors > 0:
                status = "ERROR"
            elif disk.get("free_mb") is not None and disk["free_mb"] < self.min_free_disk_mb:
                status = "LOW_DISK"
            elif queue_depth >= int(self.queue_max * 0.9) or self._dropped > 0:
                status = "DEGRADED"
            files, size = self._file_count, self._dataset_bytes
            return {
                "status": status,
                "writer": {
                    "running": bool(self._thread and self._thread.is_alive()),
                    "single_writer": True,
                    "batches": self._batches,
                    "write_cycles": self._write_cycles,
                    "events_written": self._events_written,
                    "raw_written": self._raw_written,
                    "files_written": self._files_written,
                    "last_write_ts_ms": self._last_write_ts_ms,
                    "last_write_completed_ts_ms": self._last_write_completed_ts_ms,
                    "consecutive_errors": self._consecutive_errors,
                    "last_error": self._last_error,
                    "last_error_ts_ms": self._last_error_ts_ms,
                },
                "schema_version": STORAGE_SCHEMA_VERSION,
                "writer_version": WRITER_VERSION,
                "root": str(self.root),
                "datasets": {"norm": "norm/event_type=*/venue=*/symbol=*/date=*/part-*.parquet",
                             "raw": "raw/venue=*/date=*/part-*.parquet"},
                "partitioning": ["event_type", "venue", "symbol", "date"],
                "queue": {"events_pending": queue_depth, "raw_pending": raw_queue_depth,
                          "maxsize": self.queue_max,
                          "depth_pct": round(queue_depth / self.queue_max * 100.0, 2)},
                "buffers": {"open_partitions": len(self._buffers), "events_buffered": self._buffered_events,
                            "estimated_bytes": self._buffered_bytes, "max_buffer_bytes": self.max_buffer_bytes,
                            "max_buffer_rows": self.max_buffer_rows},
                "batches": self._batches,
                "write_cycles": self._write_cycles,
                "events_written": self._events_written,
                "raw_written": self._raw_written,
                "files_written": self._files_written,
                "duplicates_ignored": self._duplicates,
                "dropped_events": self._dropped,
                "rejected_events": self._rejected,
                "errors": self._errors,
                "bytes_written": self._bytes_written,
                "files": files,
                "files_created_this_process": self._files_written,
                "dataset_bytes": size,
                "avg_file_bytes": round(size / files, 1) if files else None,
                "compression": self.compression,
                "batch_size": self.batch_size,
                "flush_interval_ms": round(self.flush_interval_s * 1000, 1),
                "file_rotation": {"min_file_bytes": self.min_file_bytes,
                                  "rotation_max_rows": self.rotation_max_rows,
                                  "rotation_max_age_ms": round(self.rotation_max_age_s * 1000, 1),
                                  "max_buffer_bytes": self.max_buffer_bytes,
                                  "max_buffer_rows": self.max_buffer_rows,
                                  "policy": "size_or_rows_or_age; bounded buffers; explicit flush/stop flushes all"},
                "write_latency_ms": self._write_latency.stats(),
                "event_to_write_latency_ms": self._event_to_write_latency.stats(),
                "disk": disk,
                "retention": {"retention_days": self.retention_days, "max_bytes": self.max_bytes,
                              "min_free_disk_mb": self.min_free_disk_mb,
                              "prune_interval_sec": self.prune_interval_s},
                "recovery": dict(self._recovered),
                "incidents": list(self._incidents)[:20],
            }
