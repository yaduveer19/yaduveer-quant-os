"""Phase 14.4 - Continuous multi-symbol market data acquisition and evidence factory.

Read-only public market data only. No API keys, no order endpoints, no exchange
write calls. LIVE_AUTHORIZED stays UNREACHABLE.

Components:
  - BoundedQueue: bounded in-memory queue with explicit drop counter.
  - L2BookSync: Binance USD-M depth snapshot sync + sequence-gap detection.
  - normalize_ws_payload(): flat evidence record from aggTrade/bookTicker/
    depthUpdate/markPriceUpdate/forceOrder payloads.
  - ParquetBatchWriter: partitioned Parquet (venue/event_type/symbol/date=),
    batch flush, size rotation, atomic manifest with SHA-256 per file.
  - DuckDBEvidenceCatalog: bounded-memory DuckDB point-in-time reads.
  - classify_symbol_readiness() / classify_strategy_readiness(): explicit
    quantitative data-readiness thresholds.
  - BinancePublicStreamCollector / BinanceRestBackfill / EvidenceCollector.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import queue
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import Counter, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from .. import paths as ypaths

EVIDENCE_FACTORY_VERSION = "evidence_factory_v1"
EVIDENCE_SCHEMA_VERSION = "phase14_4_evidence_v1"
READINESS_CLASSIFIER_VERSION = "phase14_4_readiness_v1"

DEFAULT_QUOTA: dict[str, Any] = {
    "batch_rows": 5000,
    "flush_interval_s": 1.5,
    "max_file_bytes": 16 * 1024 * 1024,
    "max_store_bytes": 12 * 1024 * 1024 * 1024,
    "min_free_disk_mb": 2048,
    "queue_maxsize": 20000,
    "ram_budget_mb": 512,
    "l2_buffer_max": 5000,
    "dedupe_max": 200000,
}

READINESS_STATUSES = (
    "INSUFFICIENT_DATA",
    "DATA_COLLECTION_IN_PROGRESS",
    "DATA_QUALITY_FAILED",
    "FEATURE_RESEARCH_READY",
    "BACKTEST_READY",
    "WALK_FORWARD_READY",
    "STATISTICAL_REVIEW_READY",
)

# Configurable defaults chosen for a conservative 8 GB RAM laptop. These are
# operational defaults, not proven laws.
DEFAULT_READINESS_THRESHOLDS: dict[str, Any] = {
    "feature_research_min_events": 100,
    "feature_research_min_days": 1.0,
    "backtest_min_events": 5000,
    "backtest_min_days": 7.0,
    "walk_forward_min_events": 20000,
    "walk_forward_min_days": 30.0,
    "statistical_review_min_events": 50000,
    "statistical_review_min_days": 90.0,
    "min_event_types": 3,
    "min_feature_coverage_pct": 80.0,
    "max_gap_ratio": 0.01,
    "max_staleness_ms": 30000,
}

RECORD_FIELDS = (
    "schema_version", "event_id", "event_type", "venue", "market_type",
    "instrument_id", "symbol", "exchange_ts_ms", "receive_ts_ms", "ingest_ts_ms",
    "sequence_id", "prev_sequence_id", "stream", "source", "data_mode",
    "quality_status", "quality_flags", "payload_json", "ingest_seq",
)

STRING_FIELDS = (
    "schema_version", "event_id", "event_type", "venue", "market_type",
    "instrument_id", "symbol", "stream", "source", "data_mode",
    "quality_status", "quality_flags", "payload_json",
)
INT_FIELDS = (
    "exchange_ts_ms", "receive_ts_ms", "ingest_ts_ms", "sequence_id",
    "prev_sequence_id", "ingest_seq",
)

DEFAULT_PUBLIC_WS = "wss://fstream.binance.com/public"
DEFAULT_MARKET_WS = "wss://fstream.binance.com/market"
DEFAULT_REST_BASE = "https://fapi.binance.com"
DEFAULT_MCP_ENDPOINT = "http://127.0.0.1:3333/mcp"


# --------------------------------------------------------------------- utils
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_date(ts_ms: int) -> str:
    return datetime.fromtimestamp(int(ts_ms) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = _mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True, default=str)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _mkstemp(**kwargs: Any) -> tuple[int, str]:
    import tempfile
    return tempfile.mkstemp(**kwargs)


def _int(v: Any) -> int | None:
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
    return x if x == x and x not in (float("inf"), float("-inf")) else None


def _payload(record: dict[str, Any]) -> dict[str, Any]:
    try:
        obj = json.loads(record.get("payload_json") or "{}")
        return obj if isinstance(obj, dict) else {}
    except (TypeError, ValueError):
        return {}


# ------------------------------------------------------------------ queue
class BoundedQueue:
    """Simple bounded FIFO with explicit drop counters (no silent loss)."""

    def __init__(self, maxsize: int = 20000) -> None:
        self.maxsize = max(1, int(maxsize))
        self._q: deque[Any] = deque()
        self.enqueued = 0
        self.dequeued = 0
        self.dropped = 0
        self.max_depth_seen = 0
        self._lock = threading.Lock()

    def put(self, item: Any) -> bool:
        with self._lock:
            if len(self._q) >= self.maxsize:
                self.dropped += 1
                return False
            self._q.append(item)
            self.enqueued += 1
            self.max_depth_seen = max(self.max_depth_seen, len(self._q))
            return True

    def get(self) -> Any:
        with self._lock:
            if not self._q:
                return None
            self.dequeued += 1
            return self._q.popleft()

    def drain(self) -> list[Any]:
        with self._lock:
            items = list(self._q)
            self._q.clear()
            self.dequeued += len(items)
            return items

    def clear(self) -> None:
        with self._lock:
            self._q.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._q)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "maxsize": self.maxsize, "depth": len(self._q),
                "enqueued": self.enqueued, "dequeued": self.dequeued,
                "dropped": self.dropped, "max_depth_seen": self.max_depth_seen,
            }


# -------------------------------------------------------------- L2 book sync
class L2BookSync:
    """Binance USD-M depth sequence tracker.

    Rules (official USD-M futures depth update):
      - Fetch a REST snapshot with lastUpdateId.
      - Buffer deltas until the snapshot is applied.
      - First processed delta: U <= lastUpdateId <= u.
      - Subsequent deltas: pu (prev update id) must equal current last_update_id.
      - u < last_update_id => stale event, drop.
      - Gap => mark unsynced, count gap, require a new snapshot (resync).
    """

    def __init__(self, symbol: str, *, buffer_limit: int = 5000) -> None:
        self.symbol = symbol.upper()
        self.buffer_limit = max(1, int(buffer_limit))
        self.synced = False
        self.last_update_id: int | None = None
        self.buffer: deque[dict[str, Any]] = deque()
        self.applied = 0
        self.stale_dropped = 0
        self.gap_count = 0
        self.resync_count = 0
        self.buffer_drops = 0
        self.snapshots_applied = 0

    def on_snapshot(self, last_update_id: int, bids: Any = None, asks: Any = None) -> dict[str, Any]:
        self.last_update_id = int(last_update_id)
        self.synced = False
        self.snapshots_applied += 1
        return {"action": "SNAPSHOT_SET", "last_update_id": self.last_update_id,
                "buffered": len(self.buffer)}

    def on_delta(self, U: int, u: int, pu: int | None = None,
                 bids: Any = None, asks: Any = None) -> dict[str, Any]:
        U, u = int(U), int(u)
        if u < U:
            return {"action": "INVALID_RANGE", "gap": False}
        if not self.synced:
            if len(self.buffer) >= self.buffer_limit:
                self.buffer.popleft()
                self.buffer_drops += 1
            self.buffer.append({"U": U, "u": u, "pu": pu, "bids": bids, "asks": asks})
            return {"action": "BUFFERED", "gap": False, "last_update_id": self.last_update_id}
        assert self.last_update_id is not None
        if u <= self.last_update_id:
            self.stale_dropped += 1
            return {"action": "STALE_DROPPED", "gap": False, "last_update_id": self.last_update_id}
        gap = False
        if pu is not None:
            # chained update: pu must equal the previous applied u
            gap = int(pu) != self.last_update_id
        elif U > self.last_update_id + 1:
            gap = True
        if gap:
            self.gap_count += 1
            self.synced = False
            return {"action": "GAP", "gap": True, "resync_required": True,
                    "last_update_id": self.last_update_id, "U": U, "u": u, "pu": pu}
        self.last_update_id = u
        self.applied += 1
        return {"action": "APPLIED", "gap": False, "last_update_id": self.last_update_id}

    def request_resync(self) -> None:
        """Mark unsynced and count a resync request."""
        self.synced = False
        self.resync_count += 1

    def apply_snapshot_with_buffer(self, last_update_id: int) -> dict[str, Any]:
        """Apply a REST snapshot, then replay buffered deltas in order."""
        self.last_update_id = int(last_update_id)
        self.synced = True
        self.snapshots_applied += 1
        applied = discarded = 0
        buffered = list(self.buffer)
        self.buffer.clear()
        first = True
        for d in buffered:
            U, u, pu = int(d["U"]), int(d["u"]), d.get("pu")
            if u < self.last_update_id:  # type: ignore[operator]
                discarded += 1
                continue
            if first:
                # First event after snapshot: U <= lastUpdateId <= u (pu may predate snapshot).
                ok = U <= self.last_update_id <= u
            else:
                # Subsequent events chain through pu == previous u.
                ok = ((pu is not None and int(pu) == self.last_update_id and u > self.last_update_id)
                      or (pu is None and U <= self.last_update_id + 1 <= u))
            if ok:
                self.last_update_id = u
                self.applied += 1
                applied += 1
                first = False
                continue
            # Gap in the buffered stream: stay unsynced and require a fresh snapshot.
            self.gap_count += 1
            self.synced = False
            self.resync_count += 1
            break
        return {"action": "RESYNC_APPLIED", "applied": applied, "discarded": discarded,
                "synced": self.synced, "last_update_id": self.last_update_id,
                "buffer_remaining": len(self.buffer)}

    def stats(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol, "synced": self.synced,
            "last_update_id": self.last_update_id, "applied": self.applied,
            "stale_dropped": self.stale_dropped, "gap_count": self.gap_count,
            "resync_count": self.resync_count, "buffer_drops": self.buffer_drops,
            "snapshots_applied": self.snapshots_applied, "buffered": len(self.buffer),
        }


# ------------------------------------------------------------ normalization
def _envelope(*, event_type: str, symbol: str, exchange_ts_ms: int | None,
              receive_ts_ms: int, sequence_id: int | None, prev_sequence_id: int | None,
              stream: str, source: str, data_mode: str, payload: dict[str, Any],
              quality_status: str = "OK", quality_flags: Sequence[str] = (),
              venue: str = "BINANCE", market_type: str = "PERP_USDT") -> dict[str, Any]:
    rx = int(receive_ts_ms)
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "event_id": uuid.uuid4().hex[:26].upper(),
        "event_type": event_type,
        "venue": venue,
        "market_type": market_type,
        "instrument_id": f"{venue}:{market_type}:{symbol}",
        "symbol": symbol,
        "exchange_ts_ms": _int(exchange_ts_ms),
        "receive_ts_ms": rx,
        "ingest_ts_ms": rx,
        "sequence_id": _int(sequence_id),
        "prev_sequence_id": _int(prev_sequence_id),
        "stream": stream,
        "source": source,
        "data_mode": data_mode,
        "quality_status": quality_status,
        "quality_flags": ",".join(quality_flags) if quality_flags else "",
        "payload_json": json.dumps(payload, separators=(",", ":"), default=str),
        "ingest_seq": None,
    }


def normalize_ws_payload(payload: dict[str, Any], *, receive_ts_ms: int | None = None,
                         stream: str | None = None, source: str = "binance_usdm_ws",
                         data_mode: str = "LIVE_PUBLIC",
                         quality_status: str = "OK",
                         quality_flags: Sequence[str] = ()) -> dict[str, Any] | None:
    """Normalize one Binance USD-M public WS payload. Returns None if unknown."""
    if not isinstance(payload, dict):
        return None
    if "stream" in payload and "data" in payload and isinstance(payload["data"], dict):
        stream = stream or str(payload.get("stream") or "")
        payload = payload["data"]
    etype = payload.get("e")
    sym_raw = payload.get("s")
    if etype == "forceOrder" and not isinstance(sym_raw, str):
        o = payload.get("o") if isinstance(payload.get("o"), dict) else {}
        sym_raw = o.get("s")
    if not isinstance(etype, str) or not isinstance(sym_raw, str):
        return None
    sym = sym_raw.strip().upper()
    if not sym:
        return None
    rx = int(receive_ts_ms if receive_ts_ms is not None else time.time() * 1000)
    ev_ts = _int(payload.get("E"))
    stream_name = stream or ""

    if etype == "aggTrade":
        m = payload.get("m")
        px, qty = _f(payload.get("p")), _f(payload.get("q"))
        if px is None or qty is None or px <= 0 or qty <= 0 or not isinstance(m, bool):
            return None
        p = {
            "trade_id": _int(payload.get("a")), "agg_trade_id": _int(payload.get("a")),
            "first_trade_id": _int(payload.get("f")), "last_trade_id": _int(payload.get("l")),
            "px": px, "qty": qty, "quote_qty": px * qty,
            "aggressor": "SELL" if m else "BUY", "buyer_maker": m,
            "transaction_ts_ms": _int(payload.get("T")), "event_ts_ms": ev_ts,
        }
        return _envelope(event_type="TRADE", symbol=sym, exchange_ts_ms=ev_ts,
                         receive_ts_ms=rx, sequence_id=_int(payload.get("a")),
                         prev_sequence_id=None, stream=stream_name, source=source,
                         data_mode=data_mode, payload=p, quality_status=quality_status,
                         quality_flags=quality_flags)

    if etype == "bookTicker":
        bp, bq = _f(payload.get("b")), _f(payload.get("B"))
        ap, aq = _f(payload.get("a")), _f(payload.get("A"))
        if None in (bp, bq, ap, aq) or bp <= 0 or ap <= 0 or bp >= ap or bq < 0 or aq < 0:
            return None
        p = {"bid_px": bp, "bid_qty": bq, "ask_px": ap, "ask_qty": aq,
             "update_id": _int(payload.get("u")), "transaction_ts_ms": _int(payload.get("T")),
             "event_ts_ms": ev_ts}
        return _envelope(event_type="BBO", symbol=sym, exchange_ts_ms=ev_ts,
                         receive_ts_ms=rx, sequence_id=_int(payload.get("u")),
                         prev_sequence_id=None, stream=stream_name, source=source,
                         data_mode=data_mode, payload=p, quality_status=quality_status,
                         quality_flags=quality_flags)

    if etype == "depthUpdate":
        U, u, pu = _int(payload.get("U")), _int(payload.get("u")), _int(payload.get("pu"))
        if U is None or u is None or u < U:
            return None
        bids = payload.get("b") or []
        asks = payload.get("a") or []
        p = {"first_update_id": U, "last_update_id": u, "prev_update_id": pu,
             "bids": bids, "asks": asks, "event_ts_ms": ev_ts,
             "transaction_ts_ms": _int(payload.get("T"))}
        return _envelope(event_type="BOOK_DELTA", symbol=sym, exchange_ts_ms=ev_ts,
                         receive_ts_ms=rx, sequence_id=u, prev_sequence_id=pu,
                         stream=stream_name, source=source, data_mode=data_mode,
                         payload=p, quality_status=quality_status,
                         quality_flags=quality_flags)

    if etype == "markPriceUpdate":
        p = {"mark_px": _f(payload.get("p")), "index_px": _f(payload.get("i")),
             "estimated_settle_px": _f(payload.get("P")), "funding_rate": _f(payload.get("r")),
             "mark_avg_px": _f(payload.get("ap")), "next_funding_ts_ms": _int(payload.get("T")),
             "event_ts_ms": ev_ts}
        return _envelope(event_type="MARK_PRICE", symbol=sym, exchange_ts_ms=ev_ts,
                         receive_ts_ms=rx, sequence_id=None, prev_sequence_id=None,
                         stream=stream_name, source=source, data_mode=data_mode,
                         payload=p, quality_status=quality_status, quality_flags=quality_flags)

    if etype == "forceOrder":
        o = payload.get("o") if isinstance(payload.get("o"), dict) else {}
        p = {"order": {k: o.get(k) for k in ("s", "S", "o", "f", "q", "p", "ap", "X", "l", "z", "T")},
             "event_ts_ms": ev_ts}
        return _envelope(event_type="LIQUIDATION", symbol=sym,
                         exchange_ts_ms=_int(o.get("T")) or ev_ts,
                         receive_ts_ms=rx, sequence_id=None, prev_sequence_id=None,
                         stream=stream_name, source=source, data_mode=data_mode,
                         payload=p, quality_status=quality_status, quality_flags=quality_flags)

    return None


def normalize_rest_kline(symbol: str, interval: str, k: Sequence[Any],
                         receive_ts_ms: int | None = None) -> dict[str, Any] | None:
    """Binance USD-M REST kline array -> KLINE evidence record (HISTORICAL)."""
    if not isinstance(k, (list, tuple)) or len(k) < 11:
        return None
    open_time = _int(k[0])
    close_time = _int(k[6])
    o, h, l, c, vol = _f(k[1]), _f(k[2]), _f(k[3]), _f(k[4]), _f(k[5])
    if open_time is None or close_time is None or None in (o, h, l, c, vol):
        return None
    sym = symbol.upper()
    payload = {
        "interval": interval, "open_time": open_time, "close_time": close_time,
        "open": o, "high": h, "low": l, "close": c, "volume": vol,
        "quote_volume": _f(k[7]), "trades": _int(k[8]),
        "taker_buy_base": _f(k[9]), "taker_buy_quote": _f(k[10]),
    }
    rec = _envelope(event_type="KLINE", symbol=sym, exchange_ts_ms=open_time,
                    receive_ts_ms=int(receive_ts_ms if receive_ts_ms is not None else time.time() * 1000),
                    sequence_id=None, prev_sequence_id=None,
                    stream=f"{sym.lower()}@{interval}", source="binance_usdm_rest",
                    data_mode="HISTORICAL", payload=payload)
    rec["event_id"] = "K" + hashlib.sha1(
        f"{sym}:{interval}:{open_time}".encode()).hexdigest()[:25].upper()
    return rec


def normalize_rest_funding(symbol: str, row: dict[str, Any],
                           receive_ts_ms: int | None = None) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    ts = _int(row.get("fundingTime"))
    rate = _f(row.get("fundingRate"))
    if ts is None or rate is None:
        return None
    sym = symbol.upper()
    payload = {"funding_rate": rate, "funding_time_ms": ts,
               "mark_price": _f(row.get("markPrice")),
               "rate_type": row.get("rateType")}
    rec = _envelope(event_type="FUNDING", symbol=sym, exchange_ts_ms=ts,
                    receive_ts_ms=int(receive_ts_ms if receive_ts_ms is not None else time.time() * 1000),
                    sequence_id=None, prev_sequence_id=None, stream=f"{sym.lower()}@funding",
                    source="binance_usdm_rest", data_mode="HISTORICAL", payload=payload)
    rec["event_id"] = "F" + hashlib.sha1(f"{sym}:{ts}".encode()).hexdigest()[:25].upper()
    return rec


def normalize_rest_open_interest(symbol: str, row: dict[str, Any],
                                 receive_ts_ms: int | None = None) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    ts = _int(row.get("timestamp"))
    if ts is None:
        return None
    sym = symbol.upper()
    payload = {"open_interest": _f(row.get("sumOpenInterest")),
               "sum_open_interest": _f(row.get("sumOpenInterest")),
               "sum_open_interest_value": _f(row.get("sumOpenInterestValue")),
               "period": row.get("period")}
    rec = _envelope(event_type="OPEN_INTEREST", symbol=sym, exchange_ts_ms=ts,
                    receive_ts_ms=int(receive_ts_ms if receive_ts_ms is not None else time.time() * 1000),
                    sequence_id=None, prev_sequence_id=None, stream=f"{sym.lower()}@openInterest",
                    source="binance_usdm_rest", data_mode="HISTORICAL", payload=payload)
    rec["event_id"] = "O" + hashlib.sha1(f"{sym}:{ts}".encode()).hexdigest()[:25].upper()
    return rec


# --------------------------------------------------------- parquet writer
class QuotaExceeded(RuntimeError):
    pass


class ParquetBatchWriter:
    """Partitioned Parquet writer with batch flush + atomic manifest + SHA-256."""

    def __init__(self, root: str | Path | None = None, *, quota: dict[str, Any] | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        self.root = Path(root) if root is not None else ypaths.EVIDENCE_ROOT
        self.root.mkdir(parents=True, exist_ok=True)
        self.quota = {**DEFAULT_QUOTA, **dict(quota or {})}
        self.clock = clock or time.monotonic
        self.manifest_path = self.root / "manifest.json"
        self.checkpoint_path = self.root / "checkpoint.json"
        self._lock = threading.RLock()
        self._pending: list[dict[str, Any]] = []
        self._pending_bytes = 0
        self._group_rows: dict[tuple, int] = {}
        self._group_bytes: dict[tuple, int] = {}
        self._ready_groups: set[tuple] = set()
        self._last_flush = self.clock()
        self._seq = 0
        self._seen_ids: set[str] = set()
        self._seen_order: deque[str] = deque()
        self.stats = {
            "rows_buffered": 0, "rows_written": 0, "files_written": 0, "batches_written": 0,
            "bytes_written": 0, "duplicates_skipped": 0, "flush_count": 0,
            "flush_errors": 0, "quota_rejections": 0, "last_flush_error": None,
        }
        self.manifest = self._load_manifest()
        self._load_checkpoint()

    # ---- manifest / checkpoint
    def _empty_manifest(self) -> dict[str, Any]:
        return {
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "writer_version": EVIDENCE_FACTORY_VERSION,
            "partition_layout": "venue={venue}/event_type={event_type}/symbol={symbol}/date={date}/part-*.parquet",
            "created_at_utc": utc_now_iso(), "updated_at_utc": utc_now_iso(),
            "quota": self.quota, "files": {},
            "counts": {"rows": 0, "files": 0, "by_symbol": {}, "by_event_type": {}},
        }

    def _load_manifest(self) -> dict[str, Any]:
        if self.manifest_path.exists():
            try:
                m = json.loads(self.manifest_path.read_text(encoding="utf-8"))
                if isinstance(m, dict) and isinstance(m.get("files"), dict):
                    m["quota"] = self.quota
                    m.setdefault("schema_version", EVIDENCE_SCHEMA_VERSION)
                    m.setdefault("counts", {})
                    self._recompute_counts(m)
                    return m
            except (OSError, ValueError):
                pass
        m = self._empty_manifest()
        write_json_atomic(self.manifest_path, m)
        return m

    @staticmethod
    def _recompute_counts(manifest: dict[str, Any]) -> None:
        by_symbol: dict[str, int] = {}
        by_type: dict[str, int] = {}
        total = 0
        for info in manifest.get("files", {}).values():
            rows = int(info.get("rows") or 0)
            total += rows
            sym = info.get("symbol") or "UNKNOWN"
            et = info.get("event_type") or "UNKNOWN"
            by_symbol[sym] = by_symbol.get(sym, 0) + rows
            by_type[et] = by_type.get(et, 0) + rows
        manifest["counts"] = {
            "rows": total, "files": len(manifest.get("files", {})),
            "by_symbol": dict(sorted(by_symbol.items())),
            "by_event_type": dict(sorted(by_type.items())),
        }

    def _load_checkpoint(self) -> None:
        if self.checkpoint_path.exists():
            try:
                cp = json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
                if isinstance(cp, dict):
                    self._seq = int(cp.get("ingest_seq") or 0)
                    st = cp.get("stats") or {}
                    for k in ("rows_written", "files_written", "batches_written", "bytes_written"):
                        if k in st:
                            self.stats[k] = int(st[k])
            except (OSError, ValueError):
                pass

    def save_checkpoint(self, extra: dict[str, Any] | None = None) -> None:
        with self._lock:
            data = {"schema_version": EVIDENCE_SCHEMA_VERSION,
                    "updated_at_utc": utc_now_iso(), "ingest_seq": self._seq,
                    "stats": dict(self.stats)}
            if extra:
                data.update(extra)
            write_json_atomic(self.checkpoint_path, data)

    # ---- quota
    def check_quota(self) -> None:
        try:
            usage = shutil.disk_usage(str(self.root))
            free_mb = usage.free / (1024 * 1024)
        except OSError:
            return
        if free_mb < float(self.quota["min_free_disk_mb"]):
            self.stats["quota_rejections"] += 1
            raise QuotaExceeded(f"LOW_DISK_SPACE free_mb={free_mb:.1f} "
                                f"min={self.quota['min_free_disk_mb']}")
        used = self.manifest.get("file_bytes_total", 0) + self.stats.get("bytes_written", 0)
        if used > float(self.quota["max_store_bytes"]):
            self.stats["quota_rejections"] += 1
            raise QuotaExceeded("STORE_BYTES_QUOTA_EXCEEDED")

    # ---- write path
    def add_record(self, record: dict[str, Any]) -> bool:
        with self._lock:
            eid = str(record.get("event_id") or "")
            if eid and eid in self._seen_ids:
                self.stats["duplicates_skipped"] += 1
                return False
            if eid:
                self._seen_ids.add(eid)
                self._seen_order.append(eid)
                if len(self._seen_order) > int(self.quota["dedupe_max"]):
                    for old in [self._seen_order.popleft() for _ in range(len(self._seen_order) // 5)]:
                        self._seen_ids.discard(old)
            rec = dict(record)
            self._pending.append(rec)
            rec_bytes = len(str(rec.get("payload_json") or "")) + 256
            self._pending_bytes += rec_bytes
            self.stats["rows_buffered"] += 1
            key = self._group_key(rec)
            cnt = self._group_rows.get(key, 0) + 1
            gb = self._group_bytes.get(key, 0) + rec_bytes
            self._group_rows[key] = cnt
            self._group_bytes[key] = gb
            if cnt >= int(self.quota["batch_rows"]) or gb >= int(self.quota["max_file_bytes"]):
                self._ready_groups.add(key)
            should = bool(self._ready_groups)
        if should:
            self.flush(force=False)
        return True

    @staticmethod
    def _group_key(record: dict[str, Any]) -> tuple[str, str, str, str]:
        ts = _int(record.get("exchange_ts_ms")) or _int(record.get("receive_ts_ms")) or 0
        return (str(record.get("venue") or "BINANCE"), str(record.get("event_type") or "UNKNOWN"),
                str(record.get("symbol") or "UNKNOWN"), utc_date(ts))

    def maybe_flush(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if not self._pending:
                return {"flushed": False, "rows": 0}
            due = force or (self.clock() - self._last_flush >= float(self.quota["flush_interval_s"]))
        if due:
            return self.flush(force=force)
        return {"flushed": False, "rows": 0}

    def _flush_groups(self, records: list[dict[str, Any]]) -> dict[str, Any]:
        import pyarrow as pa
        import pyarrow.parquet as pq

        fields = ([pa.field(f, pa.string()) for f in STRING_FIELDS] +
                  [pa.field(f, pa.int64()) for f in INT_FIELDS])
        schema = pa.schema(fields)
        field_names = [f.name for f in fields]

        groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
        for rec in records:
            ts = _int(rec.get("exchange_ts_ms")) or _int(rec.get("receive_ts_ms")) or int(time.time() * 1000)
            date = utc_date(ts)
            key = (str(rec.get("venue") or "BINANCE"), str(rec.get("event_type") or "UNKNOWN"),
                   str(rec.get("symbol") or "UNKNOWN"), date)
            groups.setdefault(key, []).append(rec)

        written_files: list[dict[str, Any]] = []
        written_rows = 0
        max_bytes = int(self.quota["max_file_bytes"])
        for (venue, etype, sym, date), rows in groups.items():
            # Split oversized groups into parts (file-size rotation).
            chunks: list[list[dict[str, Any]]] = []
            cur: list[dict[str, Any]] = []
            cur_est = 0
            for r in rows:
                est = len(str(r.get("payload_json") or "")) + 300
                if cur and cur_est + est > max_bytes:
                    chunks.append(cur)
                    cur, cur_est = [], 0
                cur.append(r)
                cur_est += est
            if cur:
                chunks.append(cur)
            part_dir = (self.root / f"venue={venue}" / f"event_type={etype}" /
                        f"symbol={sym}" / f"date={date}")
            part_dir.mkdir(parents=True, exist_ok=True)
            for chunk in chunks:
                seqs = []
                out: list[dict[str, Any]] = []
                for r in chunk:
                    self._seq += 1
                    rr = {k: r.get(k) for k in field_names}
                    rr["ingest_seq"] = self._seq
                    for k in STRING_FIELDS:
                        if k in rr and rr[k] is not None and not isinstance(rr[k], str):
                            rr[k] = str(rr[k])
                    for k in INT_FIELDS:
                        if k in rr:
                            rr[k] = _int(rr[k])
                    seqs.append(self._seq)
                    out.append(rr)
                table = pa.Table.from_pylist(out, schema=schema)
                est_bytes = int(table.nbytes)
                fname = (f"part-{min(seqs):012d}-{max(seqs):012d}-"
                         f"{uuid.uuid4().hex[:6]}.parquet")
                final_path = part_dir / fname
                tmp_path = part_dir / (fname + ".tmp")
                pq.write_table(table, str(tmp_path), compression="snappy")
                os.replace(tmp_path, final_path)
                sha = _sha256_file(final_path)
                size = final_path.stat().st_size
                rel = str(final_path.relative_to(self.root)).replace("\\", "/")
                ts_vals = [int(x) for x in (_int(r.get("exchange_ts_ms")) for r in chunk) if x is not None]
                info = {
                    "sha256": sha, "bytes": size, "rows": len(chunk),
                    "venue": venue, "event_type": etype, "symbol": sym, "date": date,
                    "min_ts_ms": min(ts_vals) if ts_vals else None,
                    "max_ts_ms": max(ts_vals) if ts_vals else None,
                    "written_at_utc": utc_now_iso(),
                }
                self.manifest["files"][rel] = info
                written_files.append({"path": rel, **info})
                written_rows += len(chunk)
                self.stats["files_written"] += 1
                self.stats["bytes_written"] += size
                self.manifest["file_bytes_total"] = (self.manifest.get("file_bytes_total", 0) + size)
        return {"files": written_files, "rows": written_rows, "file_bytes_total": self.manifest.get("file_bytes_total", 0)}

    def flush(self, force: bool = True) -> dict[str, Any]:
        """Flush buffered records.

        force=True (default for direct calls/shutdown) writes all partitions.
        force=False writes only partitions whose buffered row count reached
        batch_rows (or whose byte estimate reached max_file_bytes); partial
        partitions stay buffered so small batches do not create tiny files.
        """
        import pyarrow  # noqa: F401  (ensure dependency present before lock work)
        with self._lock:
            if not self._pending:
                return {"flushed": False, "rows": 0, "files": 0}
            try:
                self.check_quota()
            except QuotaExceeded as exc:
                self.stats["flush_errors"] += 1
                self.stats["last_flush_error"] = str(exc)
                raise
            batch_min = int(self.quota["batch_rows"])
            max_bytes = int(self.quota["max_file_bytes"])
            if force:
                records = self._pending
                self._pending = []
                self._pending_bytes = 0
                self._group_rows = {}
                self._group_bytes = {}
                self._ready_groups = set()
            else:
                mature = set(self._ready_groups) | {
                    k for k, c in self._group_rows.items()
                    if c >= batch_min or self._group_bytes.get(k, 0) >= max_bytes}
                if not mature:
                    self._ready_groups = set()
                    return {"flushed": False, "rows": 0, "files": 0}
                records, keep = [], []
                for r in self._pending:
                    (records if self._group_key(r) in mature else keep).append(r)
                self._pending = keep
                self._pending_bytes = 0
                self._group_rows = {}
                self._group_bytes = {}
                self._ready_groups = set()
                for r in keep:
                    rb = len(str(r.get("payload_json") or "")) + 256
                    self._pending_bytes += rb
                    key = self._group_key(r)
                    cnt = self._group_rows.get(key, 0) + 1
                    gb = self._group_bytes.get(key, 0) + rb
                    self._group_rows[key] = cnt
                    self._group_bytes[key] = gb
                    if cnt >= batch_min or gb >= max_bytes:
                        self._ready_groups.add(key)
            try:
                res = self._flush_groups(records)
            except Exception as exc:  # noqa: BLE001
                self.stats["flush_errors"] += 1
                self.stats["last_flush_error"] = f"{type(exc).__name__}: {exc}"
                # Re-buffer so data is not silently lost.
                self._pending = records + self._pending
                self._pending_bytes = 0
                self._group_rows = {}
                self._group_bytes = {}
                self._ready_groups = set()
                for r in self._pending:
                    rb = len(str(r.get("payload_json") or "")) + 256
                    self._pending_bytes += rb
                    key = self._group_key(r)
                    cnt = self._group_rows.get(key, 0) + 1
                    gb = self._group_bytes.get(key, 0) + rb
                    self._group_rows[key] = cnt
                    self._group_bytes[key] = gb
                raise
            self.stats["rows_written"] += res["rows"]
            self.stats["batches_written"] += 1
            self.stats["flush_count"] += 1
            self._last_flush = self.clock()
            self._recompute_counts(self.manifest)
            self.manifest["updated_at_utc"] = utc_now_iso()
            self.manifest["quota"] = self.quota
            self.manifest["writer_stats"] = dict(self.stats)
            write_json_atomic(self.manifest_path, self.manifest)
            self.save_checkpoint()
            return {"flushed": True, "rows": res["rows"], "files": len(res["files"]),
                    "file_list": res["files"]}

    def verify_manifest(self) -> dict[str, Any]:
        failures: list[dict[str, Any]] = []
        checked = 0
        with self._lock:
            for rel, info in self.manifest.get("files", {}).items():
                checked += 1
                fp = self.root / rel
                if not fp.exists():
                    failures.append({"path": rel, "reason": "MISSING_FILE"})
                    continue
                if fp.stat().st_size != int(info.get("bytes") or -1):
                    failures.append({"path": rel, "reason": "SIZE_MISMATCH",
                                     "expected": info.get("bytes"), "actual": fp.stat().st_size})
                    continue
                actual = _sha256_file(fp)
                if actual != info.get("sha256"):
                    failures.append({"path": rel, "reason": "SHA256_MISMATCH",
                                     "expected": info.get("sha256"), "actual": actual})
        return {"ok": not failures, "checked": checked, "failures": failures,
                "manifest_path": str(self.manifest_path)}

    def dataset_summary(self) -> dict[str, Any]:
        with self._lock:
            self._recompute_counts(self.manifest)
            return {
                "root": str(self.root), "schema_version": EVIDENCE_SCHEMA_VERSION,
                "files": len(self.manifest.get("files", {})),
                "rows": int(self.manifest.get("counts", {}).get("rows", 0)),
                "by_symbol": self.manifest.get("counts", {}).get("by_symbol", {}),
                "by_event_type": self.manifest.get("counts", {}).get("by_event_type", {}),
                "bytes": int(self.manifest.get("file_bytes_total", 0)),
                "stats": dict(self.stats),
                "manifest_updated_at_utc": self.manifest.get("updated_at_utc"),
            }

    def flush_pending_rows(self) -> int:
        with self._lock:
            return len(self._pending)


# ---------------------------------------------------------- duckdb catalog
class DuckDBEvidenceCatalog:
    """Read-only DuckDB queries over the evidence Parquet store (bounded memory)."""

    def __init__(self, root: str | Path | None = None, *, memory_limit_mb: int = 256) -> None:
        self.root = Path(root) if root is not None else ypaths.EVIDENCE_ROOT
        self.memory_limit_mb = int(memory_limit_mb)

    def _connect(self):
        import duckdb
        con = duckdb.connect(":memory:")
        con.execute(f"SET memory_limit='{self.memory_limit_mb}MB'")
        con.execute("SET threads=2")
        return con

    def _files(self, *, event_type: str | None = None, symbol: str | None = None) -> list[str]:
        if not self.root.exists():
            return []
        out: list[str] = []
        for p in sorted(self.root.rglob("*.parquet")):
            parts = p.parts
            if event_type and f"event_type={event_type}" not in parts:
                continue
            if symbol and f"symbol={symbol.upper()}" not in parts:
                continue
            out.append(str(p))
        return out

    def query(self, sql: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
        con = self._connect()
        try:
            cur = con.execute(sql, list(params or []))
            cols = [d[0] for d in (cur.description or [])]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
        finally:
            con.close()

    def _read_expr(self, files: list[str]) -> str:
        quoted = "[" + ",".join("'" + f.replace("'", "''") + "'" for f in files) + "]"
        return f"read_parquet({quoted}, union_by_name=true)"

    def count_by_event_type(self) -> dict[str, int]:
        files = self._files()
        if not files:
            return {}
        rows = self.query(f"SELECT event_type, COUNT(*) AS n FROM {self._read_expr(files)} GROUP BY event_type")
        return {str(r["event_type"]): int(r["n"]) for r in rows}

    def count_by_symbol(self) -> dict[str, int]:
        files = self._files()
        if not files:
            return {}
        rows = self.query(f"SELECT symbol, COUNT(*) AS n FROM {self._read_expr(files)} GROUP BY symbol")
        return {str(r["symbol"]): int(r["n"]) for r in rows}

    def recent(self, *, symbol: str | None = None, event_type: str | None = None,
               limit: int = 100) -> list[dict[str, Any]]:
        files = self._files(event_type=event_type, symbol=symbol)
        if not files:
            return []
        where = []
        params: list[Any] = []
        if symbol:
            where.append("symbol = ?")
            params.append(symbol.upper())
        if event_type:
            where.append("event_type = ?")
            params.append(event_type)
        w = (" WHERE " + " AND ".join(where)) if where else ""
        params.append(max(1, min(int(limit), 10000)))
        sql = (f"SELECT * FROM {self._read_expr(files)}{w} "
               f"ORDER BY COALESCE(exchange_ts_ms, receive_ts_ms) DESC LIMIT ?")
        return self.query(sql, params)

    def point_in_time_asof(self, symbol: str, event_type: str, as_of_ms: int,
                           limit: int = 500) -> list[dict[str, Any]]:
        files = self._files(event_type=event_type, symbol=symbol)
        if not files:
            return []
        sql = (f"SELECT * FROM {self._read_expr(files)} "
               f"WHERE symbol = ? AND event_type = ? AND exchange_ts_ms <= ? "
               f"ORDER BY exchange_ts_ms DESC LIMIT ?")
        return self.query(sql, [symbol.upper(), event_type, int(as_of_ms), max(1, int(limit))])


# ----------------------------------------------------- readiness classifier
def _num(v: Any, default: float = 0.0) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return x if x == x else default


def classify_symbol_readiness(stats: dict[str, Any],
                              thresholds: dict[str, Any] | None = None) -> dict[str, Any]:
    """Classify one symbol's collected data readiness with explicit thresholds."""
    th = {**DEFAULT_READINESS_THRESHOLDS, **dict(thresholds or {})}
    events = int(_num(stats.get("events"), 0))
    days = _num(stats.get("days_covered"), 0.0)
    event_types = stats.get("event_types") or {}
    if isinstance(event_types, dict):
        n_types = sum(1 for v in event_types.values() if _num(v, 0) > 0)
    elif isinstance(event_types, (list, tuple, set)):
        n_types = len(event_types)
    else:
        n_types = int(_num(event_types, 0))
    reasons: list[str] = []
    out = {"classifier_version": READINESS_CLASSIFIER_VERSION, "thresholds": th,
           "events": events, "days_covered": days, "event_type_count": n_types,
           "reasons": reasons}

    if events <= 0:
        out.update(status="INSUFFICIENT_DATA", reasons=["NO_EVENTS"])
        return out

    quality_ok = stats.get("quality_ok", True)
    if quality_ok is False:
        reasons.append("QUALITY_FLAG_FAILED")
    gap_count = _num(stats.get("gap_count"), 0.0)
    deltas = max(1.0, _num(stats.get("depth_deltas"), _num(stats.get("total_deltas"), 0.0)))
    gap_ratio = gap_count / deltas if deltas else 0.0
    if gap_ratio > float(th["max_gap_ratio"]):
        reasons.append(f"SEQUENCE_GAP_RATIO_HIGH:{gap_ratio:.4f}>{th['max_gap_ratio']}")
    cov = _num(stats.get("feature_coverage_pct"), 100.0)
    if cov < float(th["min_feature_coverage_pct"]):
        reasons.append(f"FEATURE_COVERAGE_LOW:{cov}<{th['min_feature_coverage_pct']}")
    freshness = stats.get("freshness_ms")
    if stats.get("collection_active") and freshness is not None:
        if _num(freshness, 0.0) > float(th["max_staleness_ms"]):
            reasons.append(f"STALE_DATA:{_num(freshness)}>{th['max_staleness_ms']}")
    if reasons:
        out.update(status="DATA_QUALITY_FAILED", gap_ratio=round(gap_ratio, 6))
        return out
    out["gap_ratio"] = round(gap_ratio, 6)

    tiers = (
        ("STATISTICAL_REVIEW_READY", "statistical_review_min_events", "statistical_review_min_days"),
        ("WALK_FORWARD_READY", "walk_forward_min_events", "walk_forward_min_days"),
        ("BACKTEST_READY", "backtest_min_events", "backtest_min_days"),
        ("FEATURE_RESEARCH_READY", "feature_research_min_events", "feature_research_min_days"),
    )
    if n_types < int(th["min_event_types"]):
        reasons.append(f"EVENT_TYPES_LOW:{n_types}<{th['min_event_types']}")
        out.update(status="DATA_COLLECTION_IN_PROGRESS")
        return out
    for status, ev_key, day_key in tiers:
        if events >= int(th[ev_key]) and days >= float(th[day_key]):
            out.update(status=status,
                       reasons=[f"MEETS:{ev_key}>={th[ev_key]},DAYS>={th[day_key]}"])
            return out
    out.update(status="DATA_COLLECTION_IN_PROGRESS",
               reasons=["BELOW_FEATURE_RESEARCH_THRESHOLDS"])
    return out


def classify_strategy_readiness(required_event_types: Iterable[str],
                                symbol_stats: dict[str, Any],
                                thresholds: dict[str, Any] | None = None) -> dict[str, Any]:
    """Per-strategy readiness: required event types must be present, then tier rules."""
    required = sorted({str(e).upper() for e in required_event_types})
    present = symbol_stats.get("event_types") or {}
    if isinstance(present, dict):
        counts = {str(k).upper(): int(_num(v)) for k, v in present.items()}
    else:
        counts = {str(k).upper(): 1 for k in (present or [])}
    missing = [e for e in required if counts.get(e, 0) <= 0]
    base = classify_symbol_readiness(symbol_stats, thresholds)
    if missing:
        return {**base, "status": "INSUFFICIENT_DATA",
                "missing_event_types": missing,
                "reasons": [f"MISSING_REQUIRED_EVENT_TYPES:{','.join(missing)}"]}
    return {**base, "required_event_types": required, "missing_event_types": []}


def build_symbol_stats_from_summary(summary: dict[str, Any], *, freshness_ms: int | None = None,
                                    days_covered: float | None = None,
                                    gap_count: int = 0, depth_deltas: int = 0,
                                    collection_active: bool = False,
                                    symbol: str | None = None) -> dict[str, Any]:
    """Helper: derive classifier stats for a symbol from writer summary counts."""
    by_symbol = summary.get("by_symbol") or {}
    by_type = summary.get("by_event_type") or {}
    events = int(by_symbol.get(symbol) or 0) if symbol else int(sum(by_symbol.values()))
    return {
        "symbol": symbol, "events": events,
        "event_types": by_type if not symbol else {k: v for k, v in by_type.items()},
        "days_covered": days_covered or 0.0,
        "freshness_ms": freshness_ms,
        "gap_count": gap_count, "depth_deltas": depth_deltas,
        "collection_active": collection_active,
    }


# ------------------------------------------------------------- resources
def resource_snapshot(root: str | Path | None = None) -> dict[str, Any]:
    """Measured process/system CPU, RAM and disk for the local laptop."""
    try:
        import psutil
        proc = psutil.Process()
        vm = psutil.virtual_memory()
        disk = psutil.disk_usage(str(root if root is not None else ypaths.REPO_ROOT))
        cpu = psutil.cpu_percent(interval=0.1)
        return {
            "measured_at_utc": utc_now_iso(),
            "cpu_percent_system": cpu,
            "cpu_percent_process": proc.cpu_percent(interval=None),
            "process_rss_mb": round(proc.memory_info().rss / (1024 * 1024), 2),
            "system_ram_total_mb": round(vm.total / (1024 * 1024), 2),
            "system_ram_used_pct": round(vm.percent, 2),
            "system_ram_available_mb": round(vm.available / (1024 * 1024), 2),
            "disk_total_gb": round(disk.total / (1024 ** 3), 2),
            "disk_free_gb": round(disk.free / (1024 ** 3), 2),
            "disk_used_pct": round(disk.percent, 2),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}", "measured_at_utc": utc_now_iso()}


# ------------------------------------------------------------- MCP probe
def probe_mcp(endpoint: str | None = None, *, timeout: float = 2.0) -> dict[str, Any]:
    """Read-only MCP reachability probe (initialize request). Never raises."""
    ep = endpoint or os.environ.get("ORDERFLOW_MCP_URL") or DEFAULT_MCP_ENDPOINT
    body = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                   "clientInfo": {"name": "yq-evidence-factory", "version": "1.0"}},
    }).encode("utf-8")
    req = urllib.request.Request(ep, data=body, headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return {"available": 200 <= resp.status < 300,
                    "status": "AVAILABLE" if 200 <= resp.status < 300 else "MCP_UNAVAILABLE",
                    "http_status": resp.status, "endpoint": ep, "checked_at_utc": utc_now_iso()}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "status": "MCP_UNAVAILABLE", "endpoint": ep,
                "error": f"{type(exc).__name__}: {exc}", "checked_at_utc": utc_now_iso()}


# ------------------------------------------------------- REST helpers
def _http_get_json(url: str, *, timeout: float = 10.0) -> tuple[int, Any, dict[str, str]]:
    req = urllib.request.Request(url, headers={
        "User-Agent": "yq-evidence-factory/1.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers or {})
    except urllib.error.HTTPError as exc:
        return exc.code, None, dict(exc.headers or {})
    except urllib.error.URLError:
        raise


def fetch_depth_snapshot(symbol: str, *, limit: int = 1000, timeout: float = 15.0,
                         rest_base: str = DEFAULT_REST_BASE) -> dict[str, Any]:
    q = urllib.parse.urlencode({"symbol": symbol.upper(), "limit": int(limit)})
    status, data, _ = _http_get_json(f"{rest_base}/fapi/v1/depth?{q}", timeout=timeout)
    if status != 200 or not isinstance(data, dict):
        raise RuntimeError(f"DEPTH_SNAPSHOT_FAILED http={status}")
    return data


# ------------------------------------------------------ WS collector
class BinancePublicStreamCollector:
    """Async read-only Binance USD-M public WS collector with L2 gap recovery."""

    def __init__(self, symbols: Sequence[str], writer: ParquetBatchWriter, *,
                 stream_events: Sequence[str] | None = None,
                 endpoint_public: str | None = None, endpoint_market: str | None = None,
                 rest_base: str = DEFAULT_REST_BASE,
                 reconnect_base_s: float = 0.5, reconnect_max_s: float = 30.0,
                 ws_connect: Any | None = None,
                 ws_open_timeout: float = 30.0,
                 ws_close_timeout: float = 5.0,
                 depth_snapshot_timeout: float = 15.0,
                 connect_stagger_s: tuple[float, float] = (0.5, 1.5)) -> None:
        self.symbols = [str(s).upper() for s in symbols]
        self.writer = writer
        # event groups: aggTrade, bookTicker, depth@100ms, markPrice@1s, forceOrder
        events = [str(e) for e in (stream_events or ("aggTrade", "bookTicker", "depth@100ms",
                                                     "markPrice@1s", "forceOrder"))]
        self.stream_events = events
        self.endpoint_public = (endpoint_public or os.environ.get("BINANCE_WS_PUBLIC")
                                or DEFAULT_PUBLIC_WS).rstrip("/")
        self.endpoint_market = (endpoint_market or os.environ.get("BINANCE_WS_MARKET")
                                or DEFAULT_MARKET_WS).rstrip("/")
        self.rest_base = rest_base
        self.reconnect_base_s = reconnect_base_s
        self.reconnect_max_s = reconnect_max_s
        self.ws_connect = ws_connect
        self.ws_open_timeout = float(ws_open_timeout)
        self.ws_close_timeout = float(ws_close_timeout)
        self.depth_snapshot_timeout = float(depth_snapshot_timeout)
        self.connect_stagger_s = (float(connect_stagger_s[0]), float(connect_stagger_s[1]))
        self.stop_event = threading.Event()
        self.queue = BoundedQueue(int(writer.quota.get("queue_maxsize", 20000)))
        self.l2 = {s: L2BookSync(s, buffer_limit=int(writer.quota.get("l2_buffer_max", 5000)))
                   for s in self.symbols}
        self._resync_tasks: dict[str, Any] = {}
        self.stats: dict[str, Any] = {
            "symbols": list(self.symbols), "stream_events": list(events),
            "connections": 0, "connects_by_endpoint": {}, "reconnects": 0,
            "messages": 0, "events_written": 0, "parse_errors": 0,
            "unknown_events": 0, "malformed_events": 0, "queue_drops": 0,
            "depth_gaps": 0, "depth_resyncs": 0, "depth_snapshots_fetched": 0,
            "depth_snapshot_errors": 0,
            "per_symbol_events": {}, "per_event_type_events": {},
            "last_message_ts_ms": {}, "last_exchange_ts_ms": {},
            "endpoint_status": {}, "last_error": None, "started_at_utc": utc_now_iso(),
        }

    def _plan(self) -> dict[str, dict[str, Any]]:
        public: list[str] = []
        market: list[str] = []
        for sym in self.symbols:
            low = sym.lower()
            for ev in self.stream_events:
                if ev.startswith("depth") or ev == "bookTicker":
                    public.append(f"{low}@{ev}")
                else:
                    market.append(f"{low}@{ev}")
        plan: dict[str, dict[str, Any]] = {}
        if public:
            plan["public"] = {"url": f"{self.endpoint_public}/stream?streams=" + "/".join(public),
                              "streams": public}
        if market:
            plan["market"] = {"url": f"{self.endpoint_market}/stream?streams=" + "/".join(market),
                              "streams": market}
        return plan

    def _count(self, sym: str, etype: str) -> None:
        ps = self.stats["per_symbol_events"]
        pt = self.stats["per_event_type_events"]
        ps[sym] = ps.get(sym, 0) + 1
        pt[etype] = pt.get(etype, 0) + 1

    def _write(self, rec: dict[str, Any] | None) -> None:
        if rec is None:
            return
        if not self.queue.put(rec):
            self.stats["queue_drops"] += 1
            return
        while True:
            item = self.queue.get()
            if item is None:
                return
            try:
                ok = self.writer.add_record(item)
                if ok:
                    self.stats["events_written"] += 1
                    self._count(str(item.get("symbol")), str(item.get("event_type")))
                    ets = item.get("exchange_ts_ms")
                    if ets is not None:
                        sym = str(item.get("symbol"))
                        prev = self.stats["last_exchange_ts_ms"].get(sym)
                        self.stats["last_exchange_ts_ms"][sym] = max(int(ets), int(prev or 0))
            except Exception as exc:  # noqa: BLE001
                self.stats["parse_errors"] += 1
                self.stats["last_error"] = f"writer: {type(exc).__name__}: {exc}"
            if len(self.queue) == 0:
                return

    async def _resync(self, sym: str) -> None:
        try:
            snap = await asyncio.to_thread(fetch_depth_snapshot, sym, rest_base=self.rest_base,
                                          timeout=self.depth_snapshot_timeout)
            last_id = int(snap.get("lastUpdateId"))
            self.stats["depth_snapshots_fetched"] += 1
            tracker = self.l2[sym]
            res = tracker.apply_snapshot_with_buffer(last_id)
            self.stats["depth_resyncs"] += 1
            if not res.get("synced"):
                tracker.request_resync()
                self.stats["depth_gaps"] += 1
        except Exception as exc:  # noqa: BLE001
            self.stats["depth_snapshot_errors"] += 1
            self.stats["last_error"] = f"depth_resync: {type(exc).__name__}: {exc}"
            self.l2[sym].request_resync()
        finally:
            self._resync_tasks.pop(sym, None)

    def _schedule_resync(self, sym: str) -> None:
        if sym in self._resync_tasks:
            return
        try:
            task = asyncio.get_running_loop().create_task(self._resync(sym))
            self._resync_tasks[sym] = task
            self.l2[sym].request_resync()
        except RuntimeError:
            pass

    def handle_message(self, raw: str | bytes, *, stream: str | None = None,
                       receive_ts_ms: int | None = None) -> dict[str, Any] | None:
        """Parse one WS frame synchronously (testable; no network)."""
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        try:
            obj = json.loads(raw)
        except (TypeError, ValueError):
            self.stats["parse_errors"] += 1
            return None
        if not isinstance(obj, dict):
            self.stats["parse_errors"] += 1
            return None
        stream_name = stream or ""
        if "stream" in obj and "data" in obj and isinstance(obj["data"], dict):
            stream_name = str(obj.get("stream") or stream_name)
            obj = obj["data"]
        if obj.get("__ack__") or ("result" in obj and "id" in obj and "e" not in obj):
            return None
        rx = int(receive_ts_ms if receive_ts_ms is not None else time.time() * 1000)
        self.stats["messages"] += 1
        et = obj.get("e")
        sym_raw = obj.get("s")
        if et == "depthUpdate" and isinstance(sym_raw, str):
            sym = sym_raw.upper()
            tracker = self.l2.get(sym)
            U, u = _int(obj.get("U")), _int(obj.get("u"))
            pu = _int(obj.get("pu"))
            if tracker is None or U is None or u is None:
                self.stats["malformed_events"] += 1
                return None
            res = tracker.on_delta(U, u, pu, bids=obj.get("b"), asks=obj.get("a"))
            action = res.get("action")
            qflags: list[str] = []
            qstatus = "OK"
            if action == "BUFFERED":
                qflags = ["BUFFERED_DURING_RESYNC"]
                self._schedule_resync(sym)
            elif action == "GAP" or res.get("resync_required"):
                self.stats["depth_gaps"] += 1
                qflags = ["SEQUENCE_GAP"]
                qstatus = "DEGRADED"
                self._schedule_resync(sym)
            elif action == "STALE_DROPPED":
                qflags = ["STALE_SEQUENCE"]
                qstatus = "DEGRADED"
            rec = normalize_ws_payload(obj, receive_ts_ms=rx, stream=stream_name,
                                       quality_status=qstatus, quality_flags=qflags)
            if rec is None:
                self.stats["malformed_events"] += 1
                return None
            self._write(rec)
            return rec
        rec = normalize_ws_payload(obj, receive_ts_ms=rx, stream=stream_name)
        if rec is None:
            if et:
                self.stats["unknown_events"] += 1
            else:
                self.stats["parse_errors"] += 1
            return None
        self._write(rec)
        self.stats["last_message_ts_ms"]["GLOBAL"] = rx
        return rec

    async def _stream_endpoint(self, name: str, url: str, deadline: float) -> None:
        import random
        attempt = 0
        while not self.stop_event.is_set() and time.monotonic() < deadline:
            try:
                if self.ws_connect is not None:
                    cm = self.ws_connect(url)
                else:
                    import websockets
                    # Relax client ping timeouts and enlarge max_queue so heavy
                    # bursts or background disk flushes on 8 GB Windows laptops
                    # do not trigger false-positive client disconnects.
                    cm = websockets.connect(
                        url,
                        open_timeout=self.ws_open_timeout,
                        close_timeout=self.ws_close_timeout,
                        ping_interval=60,
                        ping_timeout=45,
                        max_queue=8192,
                    )
                async with cm as ws:
                    self.stats["connections"] += 1
                    cbe = self.stats["connects_by_endpoint"]
                    cbe[name] = cbe.get(name, 0) + 1
                    self.stats["endpoint_status"][name] = "CONNECTED"
                    attempt = 0
                    while not self.stop_event.is_set() and time.monotonic() < deadline:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                        except asyncio.TimeoutError:
                            continue
                        except Exception as exc:  # connection closed
                            reason = f"recv[{name}]: {type(exc).__name__}: {exc}"
                            self.stats["last_error"] = reason
                            self.stats.setdefault("reconnect_reasons", []).append(reason)
                            if len(self.stats["reconnect_reasons"]) > 20:
                                self.stats["reconnect_reasons"] = self.stats["reconnect_reasons"][-20:]
                            break
                        # Keep recv loop non-blocking; _flush_loop handles periodic disk flushes.
                        self.handle_message(raw)
                    self.stats["endpoint_status"][name] = "DISCONNECTED"
                    if not self.stop_event.is_set() and time.monotonic() < deadline:
                        self.stats["reconnects"] += 1
                        delay = min(self.reconnect_max_s, self.reconnect_base_s * (2 ** min(attempt, 6)))
                        delay *= random.uniform(0.8, 1.2)
                        await asyncio.sleep(delay)
            except Exception as exc:  # noqa: BLE001
                reason = f"connect[{name}]: {type(exc).__name__}: {exc}"
                self.stats["last_error"] = reason
                self.stats.setdefault("reconnect_reasons", []).append(reason)
                if len(self.stats["reconnect_reasons"]) > 20:
                    self.stats["reconnect_reasons"] = self.stats["reconnect_reasons"][-20:]
                self.stats["endpoint_status"][name] = "RETRYING"
                if time.monotonic() < deadline:
                    self.stats["reconnects"] += 1
                attempt += 1
                delay = min(self.reconnect_max_s, self.reconnect_base_s * (2 ** min(attempt, 6)))
                delay *= random.uniform(0.8, 1.2)
                await asyncio.sleep(delay)

    async def run_async(self, duration_sec: float | None = None) -> dict[str, Any]:
        deadline = time.monotonic() + float(duration_sec if duration_sec is not None else 3600)
        plan = self._plan()
        import random
        tasks = []
        for i, (name, p) in enumerate(plan.items()):
            if i > 0:
                await asyncio.sleep(random.uniform(self.connect_stagger_s[0], self.connect_stagger_s[1]))
            tasks.append(asyncio.create_task(self._stream_endpoint(name, p["url"], deadline)))
        flusher = asyncio.create_task(self._flush_loop(deadline))
        while tasks and time.monotonic() < deadline and not self.stop_event.is_set():
            await asyncio.sleep(0.1)
            tasks = [t for t in tasks if not t.done()]
        for t in tasks + [flusher]:
            t.cancel()
        await asyncio.gather(*tasks, flusher, return_exceptions=True)
        self.stats["finished_at_utc"] = utc_now_iso()
        self.stats["per_symbol_events"] = dict(sorted(self.stats["per_symbol_events"].items()))
        self.stats["per_event_type_events"] = dict(sorted(self.stats["per_event_type_events"].items()))
        self.stats["l2_stats"] = {s: t.stats() for s, t in self.l2.items()}
        return dict(self.stats)

    async def _flush_loop(self, deadline: float) -> None:
        while not self.stop_event.is_set() and time.monotonic() < deadline:
            try:
                await asyncio.to_thread(self.writer.maybe_flush)
            except Exception as exc:  # noqa: BLE001
                self.stats["last_error"] = f"flush: {type(exc).__name__}: {exc}"
            await asyncio.sleep(0.5)

    def run(self, duration_sec: float | None = None) -> dict[str, Any]:
        return asyncio.run(self.run_async(duration_sec))

    def stop(self) -> None:
        self.stop_event.set()


# ----------------------------------------------------------- REST backfill
class BinanceRestBackfill:
    """Read-only Binance USD-M REST backfill: klines, funding, open interest."""

    def __init__(self, writer: ParquetBatchWriter, *, rest_base: str = DEFAULT_REST_BASE,
                 intervals: Sequence[str] | None = None, min_interval_s: float = 0.25,
                 timeout: float = 10.0, state: dict[str, Any] | None = None) -> None:
        self.writer = writer
        self.rest_base = rest_base.rstrip("/")
        self.intervals = list(intervals or ("1m", "5m", "15m", "1h"))
        self.min_interval_s = min_interval_s
        self.timeout = timeout
        self.state: dict[str, Any] = state or {}
        self.state.setdefault("kline_last_ms", {})
        self.state.setdefault("funding_last_ms", {})
        self.state.setdefault("oi_last_ms", {})
        self.stats: dict[str, Any] = {
            "requests": 0, "errors": 0, "retries": 0, "rate_limit_sleeps": 0,
            "klines_written": 0, "funding_written": 0, "oi_written": 0,
            "per_symbol_interval": {}, "last_error": None,
            "started_at_utc": utc_now_iso(),
        }
        self._last_req = 0.0

    def _request(self, path: str, params: dict[str, Any], *,
                 stop_event: threading.Event | None = None) -> Any:
        q = urllib.parse.urlencode(params)
        url = f"{self.rest_base}{path}?{q}"
        backoff = 1.0
        for attempt in range(5):
            if stop_event is not None and stop_event.is_set():
                return None
            wait = self.min_interval_s - (time.monotonic() - self._last_req)
            if wait > 0:
                time.sleep(wait)
            self._last_req = time.monotonic()
            self.stats["requests"] += 1
            try:
                status, data, headers = _http_get_json(url, timeout=self.timeout)
            except Exception as exc:  # noqa: BLE001
                self.stats["errors"] += 1
                self.stats["last_error"] = f"request: {type(exc).__name__}: {exc}"
                time.sleep(backoff)
                self.stats["retries"] += 1
                backoff = min(30.0, backoff * 2)
                continue
            if status == 200:
                return data
            if status in (418, 429):
                self.stats["rate_limit_sleeps"] += 1
                retry_after = headers.get("Retry-After") or headers.get("retry-after")
                try:
                    sleep_s = float(retry_after) if retry_after else backoff
                except ValueError:
                    sleep_s = backoff
                sleep_s = min(60.0, max(0.5, sleep_s))
                self.stats["last_error"] = f"rate_limited_http_{status}"
                time.sleep(sleep_s)
                self.stats["retries"] += 1
                backoff = min(30.0, backoff * 2)
                continue
            self.stats["errors"] += 1
            self.stats["last_error"] = f"http_{status}"
            return None
        return None

    def backfill_klines(self, symbol: str, interval: str, *, lookback_ms: int = 2 * 86400000,
                        stop_event: threading.Event | None = None, now_ms: int | None = None) -> int:
        sym = symbol.upper()
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        key = f"{sym}:{interval}"
        start = int(self.state["kline_last_ms"].get(key) or (now - lookback_ms)) + 1
        written = 0
        while start < now and not (stop_event is not None and stop_event.is_set()):
            data = self._request("/fapi/v1/klines",
                                 {"symbol": sym, "interval": interval, "startTime": start,
                                  "limit": 1500}, stop_event=stop_event)
            if not isinstance(data, list) or not data:
                break
            last_open = None
            for k in data:
                rec = normalize_rest_kline(sym, interval, k)
                if rec and self.writer.add_record(rec):
                    written += 1
                last_open = _int(k[0]) if isinstance(k, (list, tuple)) and k else last_open
            if last_open is not None:
                self.state["kline_last_ms"][key] = last_open
                start = last_open + 1
            if len(data) < 1500:
                break
        self.stats["klines_written"] += written
        self.stats["per_symbol_interval"][key] = written
        return written

    def backfill_funding(self, symbol: str, *, lookback_ms: int = 30 * 86400000,
                         stop_event: threading.Event | None = None, now_ms: int | None = None) -> int:
        sym = symbol.upper()
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        start = int(self.state["funding_last_ms"].get(sym) or (now - lookback_ms)) + 1
        written = 0
        while start < now and not (stop_event is not None and stop_event.is_set()):
            data = self._request("/fapi/v1/fundingRate",
                                 {"symbol": sym, "startTime": start, "limit": 1000},
                                 stop_event=stop_event)
            if not isinstance(data, list) or not data:
                break
            last_ts = None
            for row in data:
                rec = normalize_rest_funding(sym, row)
                if rec and self.writer.add_record(rec):
                    written += 1
                last_ts = _int(row.get("fundingTime")) if isinstance(row, dict) else last_ts
            if last_ts is not None:
                self.state["funding_last_ms"][sym] = last_ts
                start = last_ts + 1
            if len(data) < 1000:
                break
        self.stats["funding_written"] += written
        return written

    def backfill_open_interest(self, symbol: str, *, period: str = "5m", limit: int = 500,
                               stop_event: threading.Event | None = None) -> int:
        sym = symbol.upper()
        data = self._request("/futures/data/openInterestHist",
                             {"symbol": sym, "period": period, "limit": int(limit)},
                             stop_event=stop_event)
        written = 0
        last_ts = _int(self.state["oi_last_ms"].get(sym)) or 0
        if isinstance(data, list):
            for row in data:
                ts = _int(row.get("timestamp")) if isinstance(row, dict) else None
                if ts is None or ts <= last_ts:
                    continue
                rec = normalize_rest_open_interest(sym, row)
                if rec and self.writer.add_record(rec):
                    written += 1
                last_ts = max(last_ts, ts)
            if last_ts:
                self.state["oi_last_ms"][sym] = last_ts
        self.stats["oi_written"] += written
        return written

    def backfill_all(self, *, lookback_ms: int = 2 * 86400000,
                     stop_event: threading.Event | None = None,
                     now_ms: int | None = None) -> dict[str, Any]:
        for sym in self.writer_symbols:
            for interval in self.intervals:
                if stop_event is not None and stop_event.is_set():
                    break
                self.backfill_klines(sym, interval, lookback_ms=lookback_ms,
                                     stop_event=stop_event, now_ms=now_ms)
            if stop_event is not None and stop_event.is_set():
                break
            self.backfill_funding(sym, stop_event=stop_event, now_ms=now_ms)
            self.backfill_open_interest(sym, stop_event=stop_event)
        self.stats["finished_at_utc"] = utc_now_iso()
        return dict(self.stats)

    writer_symbols: list[str] = []


# ---------------------------------------------------------- orchestrator
class EvidenceCollector:
    """Unified read-only collector: Binance WS + REST backfill + optional MCP."""

    def __init__(self, symbols: Sequence[str] | None = None, *,
                 root: str | Path | None = None,
                 quota: dict[str, Any] | None = None,
                 intervals: Sequence[str] | None = None,
                 rest_lookback_ms: int = 2 * 86400000,
                 enable_ws: bool = True, enable_rest: bool = True,
                 enable_mcp: bool = False, mcp_endpoint: str | None = None,
                 stream_events: Sequence[str] | None = None,
                 rest_base: str = DEFAULT_REST_BASE) -> None:
        self.symbols = [str(s).upper() for s in (symbols or ypaths.resolve_symbols())]
        if not self.symbols:
            raise ValueError("No symbols: canonical symbol config is empty")
        self.root = Path(root) if root is not None else ypaths.EVIDENCE_ROOT
        self.root.mkdir(parents=True, exist_ok=True)
        self.writer = ParquetBatchWriter(self.root, quota=quota)
        self.intervals = list(intervals or ("1m", "5m", "15m", "1h"))
        self.rest_lookback_ms = int(rest_lookback_ms)
        self.rest_base = rest_base
        self.enable_ws = enable_ws
        self.enable_rest = enable_rest
        self.enable_mcp = enable_mcp
        self.mcp_endpoint = mcp_endpoint or os.environ.get("ORDERFLOW_MCP_URL") or DEFAULT_MCP_ENDPOINT
        self.stream_events = list(stream_events) if stream_events else None
        self.stop_event = threading.Event()
        self.state_path = self.root / "state.json"
        self.ws: BinancePublicStreamCollector | None = None
        self.rest: BinanceRestBackfill | None = None
        self.mcp_probe: dict[str, Any] = {"available": False, "status": "NOT_PROBED"}
        self.mcp_summary: dict[str, Any] | None = None
        self.state: dict[str, Any] = {
            "collector_version": EVIDENCE_FACTORY_VERSION,
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "started_at_utc": None, "finished_at_utc": None, "status": "NEW",
            "symbols": list(self.symbols), "intervals": self.intervals,
            "enable_ws": enable_ws, "enable_rest": enable_rest, "enable_mcp": enable_mcp,
        }

    def _save_state(self, **extra: Any) -> None:
        self.state.update(extra)
        self.state["updated_at_utc"] = utc_now_iso()
        self.state["writer"] = self.writer.dataset_summary()
        self.state["ws"] = self.ws.stats if self.ws is not None else None
        self.state["rest"] = self.rest.stats if self.rest is not None else None
        self.state["mcp"] = self.mcp_probe
        self.state["mcp_summary"] = self.mcp_summary
        self.state["resources"] = resource_snapshot(self.root)
        write_json_atomic(self.state_path, self.state)

    def _mcp_loop(self, duration_sec: float) -> None:
        from ..research.mcp_collector import MCPCollector
        mcp_dir = self.root / "mcp"
        self.mcp_probe = probe_mcp(self.mcp_endpoint)
        if not self.mcp_probe.get("available"):
            self.mcp_probe["status"] = "MCP_UNAVAILABLE"
            return
        try:
            symbols_cfg = [{"symbol": s, "mcp_symbol": s.replace("USDT", "")} for s in self.symbols]
            col = MCPCollector(mcp_dir, symbols=symbols_cfg,
                               cfg={"endpoint": self.mcp_endpoint,
                                    "health_endpoint": self.mcp_endpoint.replace("/mcp", "/health")},
                               max_requests_per_sec=2.0, max_events=50000)
            col.run(max(1.0, duration_sec), stop_event=self.stop_event)
            self.mcp_summary = col.summary()
        except Exception as exc:  # noqa: BLE001
            self.mcp_probe = {**self.mcp_probe, "status": "MCP_ERROR",
                              "error": f"{type(exc).__name__}: {exc}"}

    def run(self, duration_sec: float = 300.0, *, run_rest: bool | None = None) -> dict[str, Any]:
        t0 = time.monotonic()
        deadline = t0 + max(0.0, float(duration_sec))
        self._save_state(started_at_utc=utc_now_iso(), status="RUNNING")
        threads: list[threading.Thread] = []
        if self.enable_ws:
            self.ws = BinancePublicStreamCollector(
                self.symbols, self.writer, stream_events=self.stream_events,
                rest_base=self.rest_base)
            self.ws.stop_event = self.stop_event
        if self.enable_rest and (run_rest is None or run_rest):
            self.rest = BinanceRestBackfill(self.writer, rest_base=self.rest_base,
                                            intervals=self.intervals)
            self.rest.writer_symbols = list(self.symbols)

            def _rest_job() -> None:
                try:
                    self.rest.backfill_all(lookback_ms=self.rest_lookback_ms,
                                           stop_event=self.stop_event)
                except Exception as exc:  # noqa: BLE001
                    if self.rest is not None:
                        self.rest.stats["errors"] += 1
                        self.rest.stats["last_error"] = f"backfill_all: {type(exc).__name__}: {exc}"

            th = threading.Thread(target=_rest_job, name="rest-backfill", daemon=True)
            th.start()
            threads.append(th)
        if self.enable_mcp:
            mth = threading.Thread(target=self._mcp_loop, args=(duration_sec,),
                                   name="mcp-poller", daemon=True)
            mth.start()
            threads.append(mth)
        try:
            if self.ws is not None:
                self.ws.run(max(0.0, deadline - time.monotonic()))
            else:
                while time.monotonic() < deadline and not self.stop_event.is_set():
                    time.sleep(0.2)
        finally:
            self.stop_event.set()
            for th in threads:
                th.join(timeout=10.0)
            try:
                self.writer.flush()
            except Exception as exc:  # noqa: BLE001
                self.writer.stats["last_flush_error"] = f"{type(exc).__name__}: {exc}"
            elapsed = round(time.monotonic() - t0, 3)
            self.writer.manifest["writer_stats"] = dict(self.writer.stats)
            write_json_atomic(self.writer.manifest_path, self.writer.manifest)
            self.writer.save_checkpoint(extra={"collector_state": "finished"})
            manifest_check = self.writer.verify_manifest()
            completed = elapsed >= 0.95 * float(duration_sec)
            status = "COMPLETE" if completed else "INCOMPLETE"
            self._save_state(finished_at_utc=utc_now_iso(), status=status,
                             elapsed_s=elapsed, manifest_check=manifest_check)
        result = {
            "status": self.state["status"],
            "duration_requested_s": duration_sec,
            "elapsed_s": elapsed,
            "symbols": self.symbols,
            "root": str(self.root),
            "ws": self.ws.stats if self.ws is not None else None,
            "rest": self.rest.stats if self.rest is not None else None,
            "mcp": self.mcp_probe,
            "writer": self.writer.dataset_summary(),
            "manifest_check": manifest_check,
            "resources": resource_snapshot(self.root),
            "state_path": str(self.state_path),
            "live_authorized": "UNREACHABLE",
            "order_execution": False,
        }
        write_json_atomic(self.root / "last_run.json", result)
        return result


# ------------------------------------------------------- Ops status payload
def collect_ops_status(root: str | Path | None = None) -> dict[str, Any]:
    """Read-only Ops payload from the evidence store. Never fabricates numbers."""
    base = Path(root) if root is not None else ypaths.EVIDENCE_ROOT
    state_path = base / "state.json"
    manifest_path = base / "manifest.json"
    out: dict[str, Any] = {
        "ok": False, "evidence_root": str(base), "status": "NOT_AVAILABLE",
        "provider_health": {}, "per_symbol": {}, "readiness": {},
        "resources": resource_snapshot(base if base.exists() else ypaths.REPO_ROOT),
        "sequence_gaps": None, "queue_drops": None,
        "dataset": {"files": 0, "rows": 0, "bytes": 0, "by_symbol": {}, "by_event_type": {}},
        "mcp": {"status": "NOT_PROBED"},
        "data_mode": "LIVE_PUBLIC/HISTORICAL",
        "research_only": True, "live_authorized": "UNREACHABLE",
        "note": "All values come from measured collector state files; missing data is NOT_AVAILABLE.",
    }
    if not manifest_path.exists() and not state_path.exists():
        out["reason"] = "NO_EVIDENCE_STORE"
        return out
    state: dict[str, Any] = {}
    manifest: dict[str, Any] = {}
    try:
        if state_path.exists():
            state = json.loads(state_path.read_text(encoding="utf-8"))
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        out["reason"] = f"UNREADABLE_STATE: {type(exc).__name__}"
        return out
    out["ok"] = True
    out["status"] = state.get("status", "UNKNOWN")
    counts = manifest.get("counts") or {}
    out["dataset"] = {
        "files": len(manifest.get("files") or {}),
        "rows": int(counts.get("rows") or 0),
        "bytes": int(manifest.get("file_bytes_total") or 0),
        "by_symbol": counts.get("by_symbol") or {},
        "by_event_type": counts.get("by_event_type") or {},
        "updated_at_utc": manifest.get("updated_at_utc"),
    }
    ws = state.get("ws") or {}
    rest = state.get("rest") or {}
    out["provider_health"] = {
        "binance_usdm_ws": {
            "connections": ws.get("connections"),
            "reconnects": ws.get("reconnects"),
            "endpoint_status": ws.get("endpoint_status") or {},
            "messages": ws.get("messages"),
            "events_written": ws.get("events_written"),
            "parse_errors": ws.get("parse_errors"),
            "unknown_events": ws.get("unknown_events"),
            "last_error": ws.get("last_error"),
        },
        "binance_usdm_rest": {
            "requests": rest.get("requests"),
            "errors": rest.get("errors"),
            "retries": rest.get("retries"),
            "rate_limit_sleeps": rest.get("rate_limit_sleeps"),
            "last_error": rest.get("last_error"),
        },
        "orderflow_mcp": state.get("mcp") or {"status": "NOT_PROBED"},
    }
    out["sequence_gaps"] = ws.get("depth_gaps")
    out["resyncs"] = ws.get("depth_resyncs")
    out["queue_drops"] = ws.get("queue_drops")
    out["mcp"] = state.get("mcp") or {"status": "NOT_PROBED"}
    now_ms = int(time.time() * 1000)
    last_rx = ws.get("last_exchange_ts_ms") or {}
    per_symbol: dict[str, Any] = {}
    files = manifest.get("files") or {}
    stream_types = {"TRADE", "BBO", "BOOK_DELTA", "MARK_PRICE", "LIQUIDATION"}
    day_ms = 86400000.0
    # Per-symbol spans split by data family. Stream (order-flow) evidence must not
    # borrow the 30-day span of REST funding history to look "backtest ready".
    spans: dict[str, dict[str, Any]] = {}
    for info in files.values():
        sym = info.get("symbol")
        if not sym:
            continue
        bucket = spans.setdefault(sym, {"stream_events": 0, "hist_events": 0,
                                        "stream_min": None, "stream_max": None,
                                        "hist_min": None, "hist_max": None,
                                        "stream_types": {}, "hist_types": {}})
        et = str(info.get("event_type") or "UNKNOWN")
        rows = int(info.get("rows") or 0)
        is_stream = et in stream_types
        if is_stream:
            bucket["stream_events"] += rows
            bucket["stream_types"][et] = bucket["stream_types"].get(et, 0) + rows
            lo, hi = info.get("min_ts_ms"), info.get("max_ts_ms")
            if lo is not None:
                bucket["stream_min"] = lo if bucket["stream_min"] is None else min(bucket["stream_min"], lo)
            if hi is not None:
                bucket["stream_max"] = hi if bucket["stream_max"] is None else max(bucket["stream_max"], hi)
        else:
            bucket["hist_events"] += rows
            bucket["hist_types"][et] = bucket["hist_types"].get(et, 0) + rows
            lo, hi = info.get("min_ts_ms"), info.get("max_ts_ms")
            if lo is not None:
                bucket["hist_min"] = lo if bucket["hist_min"] is None else min(bucket["hist_min"], lo)
            if hi is not None:
                bucket["hist_max"] = hi if bucket["hist_max"] is None else max(bucket["hist_max"], hi)
    out["span_split_note"] = ("Order-flow readiness uses stream event counts and stream day span only. "
                              "REST klines/funding/open interest spans are reported separately.")
    by_symbol_events = out["dataset"]["by_symbol"]
    for sym in sorted(set(state.get("symbols") or []) | set(by_symbol_events) | set(spans)):
        last_ts = last_rx.get(sym)
        fresh = (now_ms - int(last_ts)) if last_ts else None
        l2_stats = (ws.get("l2_stats") or {}).get(sym) or {}
        b = spans.get(sym) or {}
        s_days = (round(max(0, (b["stream_max"] - b["stream_min"])) / day_ms, 5)
                  if b.get("stream_min") is not None and b.get("stream_max") is not None else 0.0)
        h_days = (round(max(0, (b["hist_max"] - b["hist_min"])) / day_ms, 4)
                  if b.get("hist_min") is not None and b.get("hist_max") is not None else 0.0)
        per_symbol[sym] = {
            "events": int(by_symbol_events.get(sym) or 0),
            "stream_events": int(b.get("stream_events") or 0),
            "historical_events": int(b.get("hist_events") or 0),
            "stream_event_types": b.get("stream_types") or {},
            "historical_event_types": b.get("hist_types") or {},
            "days_covered_stream": s_days,
            "days_covered_historical": h_days,
            "last_exchange_ts_ms": last_ts,
            "freshness_ms": fresh,
            "stale": (fresh is not None and fresh > 30000),
            "depth_gaps": l2_stats.get("gap_count"),
            "depth_resyncs": l2_stats.get("resync_count"),
            "synced": l2_stats.get("synced"),
            "queue_drops": ws.get("queue_drops"),
        }
        stats = {
            "events": int(b.get("stream_events") or 0),
            "event_types": b.get("stream_types") or {},
            "days_covered": s_days,
            "freshness_ms": fresh,
            "gap_count": int(l2_stats.get("gap_count") or 0),
            "depth_deltas": int(l2_stats.get("applied") or 0) + int(l2_stats.get("stale_dropped") or 0),
            "collection_active": state.get("status") == "RUNNING",
        }
        per_symbol[sym]["readiness"] = classify_symbol_readiness(stats)
    out["per_symbol"] = per_symbol
    out["readiness"] = {s: v["readiness"]["status"] for s, v in per_symbol.items()}
    if state.get("resources"):
        out["resources"] = state.get("resources")
    return out
