"""Phase 5 reliability, observability and data-integrity layer.

This module answers three questions for every research/strategy consumer:

1. Is the infrastructure healthy? (connections, queue, storage, clock)
2. Is the data trustworthy? (order-book validity, data-quality gate)
3. Did we lose any events? (explicit received/queued/processed/persisted ledger)

It is deterministic, bounded in memory, and side-effect free apart from the
counters/rolling windows it owns. It never places orders and never relaxes an
existing Phase 4 safety gate.

Health vocabulary is deliberately small:
  HEALTHY   - required measurements are present and within thresholds
  DEGRADED  - working, but at least one measurement is out of its normal band
  UNHEALTHY - a required capability is failing or data cannot be trusted
  UNKNOWN   - not enough information to judge (never reported as HEALTHY)
"""
from __future__ import annotations

import math
import shutil
import threading
import time
from collections import deque
from typing import Any, Iterable

RELIABILITY_VERSION = "reliability_v1"
LEDGER_VERSION = "event_ledger_v1"

HEALTH_HEALTHY = "HEALTHY"
HEALTH_DEGRADED = "DEGRADED"
HEALTH_UNHEALTHY = "UNHEALTHY"
HEALTH_UNKNOWN = "UNKNOWN"
ALL_HEALTH = (HEALTH_HEALTHY, HEALTH_DEGRADED, HEALTH_UNHEALTHY, HEALTH_UNKNOWN)

_RANK = {HEALTH_UNHEALTHY: 3, HEALTH_DEGRADED: 2, HEALTH_HEALTHY: 1, HEALTH_UNKNOWN: 0}

# ---------------------------------------------------------------------------
# Default thresholds. Every value is configurable through stream.reliability.
# ---------------------------------------------------------------------------
DEFAULT_THRESHOLDS: dict[str, Any] = {
    # A socket is not "healthy" just because it is open: a message must have
    # arrived within this window, otherwise the connection is DEGRADED.
    "connection_message_age_ms": 15_000,
    "queue_warn_pct": 50.0,
    "queue_critical_pct": 80.0,
    "queue_delay_p95_ms": 500.0,
    "queue_delay_p99_ms": 1_500.0,
    "slow_consumer_p95_ms": 750.0,
    "clock_uncertainty_warn_ms": 50.0,
    "clock_uncertainty_block_ms": 250.0,
    "clock_age_warn_ms": 900_000,
    "clock_jump_ms": 250.0,
    "storage_pending_warn_pct": 50.0,
    "storage_write_p95_warn_ms": 2_500.0,
    "disk_free_warn_mb": 2048.0,
    "cpu_warn_pct": 90.0,
    "ram_warn_pct": 90.0,
    "resource_sample_cache_ms": 2_000,
}

DQ_TO_HEALTH = {
    "HEALTHY": HEALTH_HEALTHY,
    "DEGRADED": HEALTH_DEGRADED,
    "STALE": HEALTH_DEGRADED,
    "CONNECTING": HEALTH_DEGRADED,
    "INVALID": HEALTH_UNHEALTHY,
    "DISCONNECTED": HEALTH_UNHEALTHY,
    "STOPPED": HEALTH_UNHEALTHY,
}

BOOK_TO_HEALTH = {
    "VALID": HEALTH_HEALTHY,
    "SYNCING": HEALTH_DEGRADED,
    "EMPTY": HEALTH_DEGRADED,
    "STALE": HEALTH_DEGRADED,
    "INVALID": HEALTH_UNHEALTHY,
}

# Explicit feature dependencies. The gate uses this map so a feature can never
# be produced (or silently zero-filled) when its required source is unhealthy.
FEATURE_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "simple_returns": ("trades",),
    "log_returns": ("trades",),
    "realized_volatility": ("trades",),
    "atr": ("trades",),
    "parkinson_volatility": ("trades",),
    "garman_klass_volatility": ("trades",),
    "vwap": ("trades",),
    "volume_profile": ("trades",),
    "trade_delta": ("trades",),
    "trade_intensity": ("trades",),
    "cvd": ("trades",),
    "spread": ("depth",),
    "spread_bps": ("depth",),
    "microprice": ("depth",),
    "obi_5": ("depth",),
    "obi_20": ("depth",),
    "depth_imbalance": ("depth",),
    "ofi": ("depth",),
    "book_update_rate": ("depth",),
    "liquidity_gaps": ("depth",),
    "best_bid": ("depth",),
    "best_ask": ("depth",),
    "mark_price": ("mark_price",),
    "funding_rate": ("mark_price",),
    "funding_basis": ("mark_price", "depth"),
}



def health_rank(value: str | None) -> int:
    return _RANK.get(str(value or "").upper(), 0)


def worst_health(values: Iterable[str | None]) -> str:
    """Return the most severe health value. All-unknown stays UNKNOWN."""
    seen = [str(v).upper() for v in values if v]
    if not seen:
        return HEALTH_UNKNOWN
    known = [v for v in seen if v in _RANK]
    if not known:
        return HEALTH_UNKNOWN
    return max(known, key=health_rank)


def health_from(value: Any, mapping: dict[str, str], default: str = HEALTH_UNKNOWN) -> str:
    if value is None:
        return default
    return mapping.get(str(value).upper(), default)


def _age_ms(ts: int | float | None, now: int) -> int | None:
    if ts is None:
        return None
    try:
        return max(0, int(now - int(ts)))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Event accounting ledger
# ---------------------------------------------------------------------------
class EventLedger:
    """Tracks the full lifecycle of events: received → queued → processed → persisted.

    Dropped and rejected events are recorded with reason, count, event type,
    symbol and the observed time range, so loss is never silent. Aggregation is
    bounded: at most ``max_reasons`` distinct (reason, event_type, symbol) rows.
    """

    STAGES = ("received", "queued", "processed", "persisted", "rejected", "dropped")

    def __init__(self, *, max_reasons: int = 200, clock: Any = None) -> None:
        self._lock = threading.Lock()
        self._clock = clock or (lambda: int(time.time() * 1000))
        self._counts: dict[str, int] = {k: 0 for k in self.STAGES}
        self._by_type: dict[str, dict[str, int]] = {}
        self._by_symbol: dict[str, dict[str, int]] = {}
        self._max_reasons = max(10, int(max_reasons))
        self._reasons: dict[tuple[str, str, str], dict] = {}
        self._reason_order: list[tuple[str, str, str]] = []

    def _bump(self, stage: str, n: int, event_type: str | None, symbol: str | None) -> None:
        self._counts[stage] = self._counts.get(stage, 0) + int(n)
        if event_type:
            row = self._by_type.setdefault(event_type, {k: 0 for k in self.STAGES})
            row[stage] += int(n)
        if symbol:
            row = self._by_symbol.setdefault(symbol, {k: 0 for k in self.STAGES})
            row[stage] += int(n)

    def received(self, n: int = 1, *, event_type: str | None = None, symbol: str | None = None) -> None:
        with self._lock:
            self._bump("received", n, event_type, symbol)

    def queued(self, n: int = 1, *, event_type: str | None = None, symbol: str | None = None) -> None:
        with self._lock:
            self._bump("queued", n, event_type, symbol)

    def processed(self, n: int = 1, *, event_type: str | None = None, symbol: str | None = None) -> None:
        with self._lock:
            self._bump("processed", n, event_type, symbol)

    def persisted(self, n: int = 1, *, event_type: str | None = None, symbol: str | None = None) -> None:
        """Call only after a write is confirmed (file finalized), never on enqueue."""
        with self._lock:
            self._bump("persisted", n, event_type, symbol)

    def rejected(self, reason: str, n: int = 1, *, event_type: str | None = None,
                 symbol: str | None = None, detail: Any = None) -> None:
        with self._lock:
            self._bump("rejected", n, event_type, symbol)
            self._record_reason("REJECTED", reason, n, event_type, symbol, detail)

    def dropped(self, reason: str, n: int = 1, *, event_type: str | None = None,
                symbol: str | None = None, detail: Any = None) -> None:
        with self._lock:
            self._bump("dropped", n, event_type, symbol)
            self._record_reason("DROPPED", reason, n, event_type, symbol, detail)

    def _record_reason(self, stage: str, reason: str, n: int, event_type: str | None,
                       symbol: str | None, detail: Any) -> None:
        key = (stage, str(reason or "UNKNOWN"), str(symbol or "*"))
        now = self._clock()
        row = self._reasons.get(key)
        if row is None:
            row = {"stage": stage, "reason": str(reason or "UNKNOWN"), "event_type": event_type or "*",
                   "symbol": symbol or "*", "count": 0, "first_ts_ms": now, "last_ts_ms": now,
                   "detail": detail}
            self._reasons[key] = row
            self._reason_order.append(key)
            while len(self._reason_order) > self._max_reasons:
                old = self._reason_order.pop(0)
                self._reasons.pop(old, None)
        row["count"] += int(n)
        row["last_ts_ms"] = now
        if detail is not None:
            row["detail"] = detail

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "version": LEDGER_VERSION,
                "counts": dict(self._counts),
                "by_event_type": {k: dict(v) for k, v in sorted(self._by_type.items())},
                "by_symbol": {k: dict(v) for k, v in sorted(self._by_symbol.items())},
                "loss_reasons": [dict(r) for r in self._reasons.values()],
                "boundary": ("received = normalized events handed to the runtime; queued = accepted "
                             "into the bounded queue; processed = feature/book stage completed; "
                             "persisted = storage confirmed the Parquet file write; rejected = failed "
                             "validation; dropped = discarded (queue overflow, storage write failure)."),
            }


# ---------------------------------------------------------------------------
# Rolling throughput meter (bounded memory)
# ---------------------------------------------------------------------------
class RateMeter:
    """Rolling event/message rate over a fixed window using buckets."""

    def __init__(self, *, window_s: float = 60.0, buckets: int = 60, mono: Any = None) -> None:
        self.window_s = max(1.0, float(window_s))
        self._bucket_s = self.window_s / max(1, int(buckets))
        self._mono = mono or time.monotonic
        self._lock = threading.Lock()
        self._start = self._mono()
        self._counts: deque[list[float]] = deque(maxlen=max(4, int(buckets)))

    def _roll(self, now: float) -> None:
        idx = int((now - self._start) / self._bucket_s)
        while self._counts and self._counts[0][0] < idx - (self._counts.maxlen or 60):
            self._counts.popleft()
        if not self._counts or self._counts[-1][0] != idx:
            # fill holes so the rate denominator stays honest
            if self._counts:
                last = int(self._counts[-1][0])
                for gap in range(last + 1, idx):
                    self._counts.append([float(gap), 0.0])
            self._counts.append([float(idx), 0.0])

    def tick(self, n: int = 1) -> None:
        with self._lock:
            now = self._mono()
            self._roll(now)
            self._counts[-1][1] += float(n)

    def rate(self, window_s: float | None = None) -> float | None:
        win = float(window_s or self.window_s)
        with self._lock:
            now = self._mono()
            self._roll(now)
            if not self._counts:
                return None
            cutoff = now - win
            total = 0.0
            for idx, count in self._counts:
                if self._start + idx * self._bucket_s >= cutoff:
                    total += count
            return round(total / win, 3)

    def snapshot(self, window_s: float | None = None) -> dict:
        return {"window_s": float(window_s or self.window_s), "per_sec": self.rate(window_s)}


# ---------------------------------------------------------------------------
# Queue backpressure / slow-consumer monitor
# ---------------------------------------------------------------------------
class QueueMonitor:
    """Bounded-queue occupancy + delay classification with explicit overload state."""

    def __init__(self, capacity: int, *, warn_pct: float = 50.0, critical_pct: float = 80.0,
                 slow_consumer_p95_ms: float = 750.0, clock: Any = None) -> None:
        self.capacity = max(1, int(capacity))
        self.warn_pct = float(warn_pct)
        self.critical_pct = float(critical_pct)
        self.slow_consumer_p95_ms = float(slow_consumer_p95_ms)
        self._clock = clock or (lambda: int(time.time() * 1000))
        self._overload_events = 0
        self._recoveries = 0
        self._slow_consumer_events = 0
        self._was_overloaded = False
        self._was_slow = False
        self._last_overload_ts_ms: int | None = None

    def observe(self, depth: int | None, delay_stats: dict | None = None) -> dict:
        depth = max(0, int(depth or 0))
        pct = min(100.0, depth / self.capacity * 100.0)
        p95 = (delay_stats or {}).get("p95_ms")
        overloaded = pct >= self.critical_pct
        slow = bool(p95 is not None and p95 >= self.slow_consumer_p95_ms and pct >= self.warn_pct)
        now = self._clock()
        if overloaded and not self._was_overloaded:
            self._overload_events += 1
            self._last_overload_ts_ms = now
        if slow and not self._was_slow:
            self._slow_consumer_events += 1
        if self._was_overloaded and not overloaded:
            self._recoveries += 1
        self._was_overloaded = overloaded
        self._was_slow = slow
        if overloaded:
            health = HEALTH_UNHEALTHY
        elif slow or pct >= self.warn_pct:
            health = HEALTH_DEGRADED
        else:
            health = HEALTH_HEALTHY
        return {
            "health": health,
            "depth": depth,
            "capacity": self.capacity,
            "occupancy_pct": round(pct, 2),
            "p95_delay_ms": p95,
            "overloaded": overloaded,
            "slow_consumer": slow,
            "overload_events": self._overload_events,
            "slow_consumer_events": self._slow_consumer_events,
            "recoveries": self._recoveries,
            "last_overload_ts_ms": self._last_overload_ts_ms,
        }


# ---------------------------------------------------------------------------
# Clock quality (offset jumps and uncertainty)
# ---------------------------------------------------------------------------
class ClockJumpDetector:
    """Detects sudden local-clock jumps between consecutive sync estimates."""

    def __init__(self, *, jump_ms: float = 250.0, clock: Any = None, max_events: int = 50) -> None:
        self.jump_ms = float(jump_ms)
        self._clock = clock or (lambda: int(time.time() * 1000))
        self._prev_offset: float | None = None
        self._events: deque[dict] = deque(maxlen=max(5, int(max_events)))
        self.jumps = 0

    def observe(self, offset_ms: float | None) -> dict | None:
        if offset_ms is None:
            return None
        try:
            val = float(offset_ms)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(val):
            return None
        prev = self._prev_offset
        self._prev_offset = val
        if prev is None:
            return None
        delta = val - prev
        if abs(delta) >= self.jump_ms:
            self.jumps += 1
            ev = {"ts_ms": self._clock(), "kind": "CLOCK_JUMP", "delta_ms": round(delta, 3),
                  "from_ms": round(prev, 3), "to_ms": round(val, 3)}
            self._events.appendleft(ev)
            return ev
        return None

    def snapshot(self) -> dict:
        return {"jumps": self.jumps, "jump_ms": self.jump_ms,
                "events": list(self._events)}


def clock_health(clock: dict | None, thresholds: dict | None = None) -> dict:
    th = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    if not clock:
        return {"health": HEALTH_UNKNOWN, "reason": "CLOCK_SYNC_NOT_REPORTED"}
    if not clock.get("ok"):
        return {"health": HEALTH_UNKNOWN, "reason": clock.get("error") or "CLOCK_SYNC_UNAVAILABLE",
                "offset_ms": clock.get("offset_ms"), "uncertainty_ms": clock.get("uncertainty_ms"),
                "age_ms": clock.get("age_ms"), "rtt_min_ms": clock.get("rtt_min_ms")}
    unc = clock.get("uncertainty_ms")
    age = clock.get("age_ms")
    health = HEALTH_HEALTHY
    reasons: list[str] = []
    if isinstance(unc, (int, float)):
        if unc >= th["clock_uncertainty_block_ms"]:
            health = HEALTH_UNHEALTHY
            reasons.append("CLOCK_UNCERTAINTY_HIGH")
        elif unc >= th["clock_uncertainty_warn_ms"]:
            health = HEALTH_DEGRADED
            reasons.append("CLOCK_UNCERTAINTY_ELEVATED")
    else:
        health = HEALTH_UNKNOWN
        reasons.append("CLOCK_UNCERTAINTY_MISSING")
    if isinstance(age, (int, float)) and age > th["clock_age_warn_ms"]:
        health = worst_health([health, HEALTH_DEGRADED])
        reasons.append("CLOCK_SYNC_AGED")
    return {
        "health": health,
        "reasons": reasons,
        "offset_ms": clock.get("offset_ms"),
        "uncertainty_ms": unc,
        "rtt_min_ms": clock.get("rtt_min_ms"),
        "rtt_median_ms": clock.get("rtt_median_ms"),
        "age_ms": age,
        "updated_at_ms": clock.get("updated_at_ms"),
        "last_error": clock.get("error"),
        "note": ("offset is an estimate (exchange clock - local clock); one-way delay is never "
                 "reported as a direct network measurement"),
    }


# ---------------------------------------------------------------------------
# Data-quality gate
# ---------------------------------------------------------------------------
GATE_ALLOW = "ALLOW"
GATE_ABSTAIN = "ABSTAIN"
GATE_NO_TRADE = "NO_TRADE"


def evaluate_data_quality_gate(symbol_status: dict | None, *, required_sources: Iterable[str] = ("depth", "trades"),
                               features: Iterable[str] | None = None,
                               now_ms: int | None = None) -> dict:
    """Deterministic gate: unhealthy sources force ABSTAIN / NO_TRADE.

    `symbol_status` is a DataQualityMonitor.symbol_status() dict. Missing
    information is never converted into a zero value: the dependent features are
    reported as blocked and no candidate is emitted.
    """
    if not symbol_status:
        return {"allowed": False, "decision": GATE_ABSTAIN, "status": "UNKNOWN",
                "reasons": ["NO_DATA_QUALITY_STATUS"], "blocked_features": [], "evidence": {}}
    status = str(symbol_status.get("status") or "UNKNOWN")
    reasons = list(symbol_status.get("reasons") or [])
    streams = symbol_status.get("streams") or {}
    missing: list[str] = []
    stale: list[str] = []
    stale_ms = symbol_status.get("stale_ms") or {}
    for src in required_sources:
        s = streams.get(src) or {}
        age = s.get("age_ms")
        if age is None:
            missing.append(src)
        else:
            limit = stale_ms.get(src)
            if isinstance(limit, (int, float)) and age > limit:
                stale.append(src)
    book_status = str(symbol_status.get("book_status") or "EMPTY")
    blocked_features: list[str] = []
    if features:
        for name in features:
            deps = FEATURE_DEPENDENCIES.get(name, ())
            if any(d in missing or d in stale for d in deps) or (book_status != "VALID" and "depth" in deps):
                blocked_features.append(name)
    allowed = status == "HEALTHY" and not missing and not stale and book_status == "VALID"
    if allowed:
        decision = GATE_ALLOW
    elif status in ("INVALID", "DISCONNECTED"):
        decision = GATE_NO_TRADE
    else:
        decision = GATE_ABSTAIN
    block_reasons = sorted(set(reasons + [f"SOURCE_MISSING:{s}" for s in missing]
                               + [f"SOURCE_STALE:{s}" for s in stale]
                               + ([f"BOOK_{book_status}"] if book_status != "VALID" else [])))
    return {
        "allowed": allowed,
        "decision": decision,
        "status": status,
        "book_status": book_status,
        "reasons": block_reasons,
        "blocked_features": blocked_features,
        "required_sources": list(required_sources),
        "evidence": {
            "symbol": symbol_status.get("symbol"),
            "feed_age_ms": symbol_status.get("feed_age_ms"),
            "depth_age_ms": symbol_status.get("depth_age_ms"),
            "trades_age_ms": symbol_status.get("trades_age_ms"),
            "counts": symbol_status.get("counts") or {},
            "checked_at_ms": now_ms if now_ms is not None else symbol_status.get("checked_at_ms"),
        },
        "gate_version": RELIABILITY_VERSION,
    }


# ---------------------------------------------------------------------------
# Resource sampling (cached; monitoring must not become a CPU source)
# ---------------------------------------------------------------------------
_RESOURCE_LOCK = threading.Lock()
_RESOURCE_CACHE: dict[str, Any] = {"ts_ms": 0, "value": None}


def resource_snapshot(*, cache_ms: int = 2_000, disk_path: str | None = None) -> dict:
    now = int(time.time() * 1000)
    with _RESOURCE_LOCK:
        if _RESOURCE_CACHE["value"] is not None and now - int(_RESOURCE_CACHE["ts_ms"]) < cache_ms:
            return dict(_RESOURCE_CACHE["value"])
    out: dict[str, Any] = {"ok": False, "cpu_pct": None, "ram_pct": None, "rss_mb": None,
                            "disk_free_mb": None, "sampled_at_ms": now}
    try:
        import psutil  # local dependency used by the smoke/soak tooling

        proc = psutil.Process()
        out["cpu_pct"] = round(psutil.cpu_percent(interval=None), 2)
        out["ram_pct"] = round(psutil.virtual_memory().percent, 2)
        out["rss_mb"] = round(proc.memory_info().rss / (1024 * 1024), 2)
        out["ok"] = True
    except Exception as exc:  # pragma: no cover - psutil is installed in this project
        out["error"] = f"{type(exc).__name__}: {exc}"[:160]
    try:
        target = disk_path or "."
        usage = shutil.disk_usage(target)
        out["disk_free_mb"] = round(usage.free / (1024 * 1024), 1)
        out["ok"] = True
    except Exception as exc:
        out.setdefault("error", f"{type(exc).__name__}: {exc}"[:160])
    with _RESOURCE_LOCK:
        _RESOURCE_CACHE["ts_ms"] = now
        _RESOURCE_CACHE["value"] = dict(out)
    return out


# ---------------------------------------------------------------------------
# Aggregated report
# ---------------------------------------------------------------------------
def _connection_health(stream: dict | None, dq: dict | None, th: dict, now: int) -> dict:
    if not stream or not stream.get("enabled", False):
        return {"health": HEALTH_UNKNOWN, "state": "DISABLED",
                "reason": "STREAM_DISABLED" if stream else "STREAM_NOT_REPORTED",
                "connections": {}, "reconnects": 0, "downtime_ms": None}
    connector = stream.get("connector") or {}
    state = str(connector.get("state") or "UNKNOWN")
    conns = connector.get("connections") or {}
    if state in ("DISABLED_NO_CONNECTOR", "DISABLED", "NOT_STARTED"):
        return {"health": HEALTH_UNKNOWN, "state": state, "reason": "CONNECTOR_DISABLED",
                "connections": conns, "reconnects": connector.get("reconnects"),
                "downtime_ms": connector.get("downtime_ms")}
    last_msg_age = _age_ms(connector.get("last_message_ts_ms"), now)
    running = bool(stream.get("running"))
    if not running:
        return {"health": HEALTH_UNHEALTHY, "state": state, "reason": "RUNTIME_NOT_RUNNING",
                "connections": conns, "reconnects": connector.get("reconnects"),
                "downtime_ms": connector.get("downtime_ms"), "last_message_age_ms": last_msg_age}
    if state != "CONNECTED":
        return {"health": HEALTH_UNHEALTHY, "state": state, "reason": f"CONNECTION_{state}",
                "connections": conns, "reconnects": connector.get("reconnects"),
                "downtime_ms": connector.get("downtime_ms"), "last_message_age_ms": last_msg_age}
    if not connector.get("events_emitted"):
        return {"health": HEALTH_DEGRADED, "state": state, "reason": "NO_EVENTS_EMITTED_YET",
                "connections": conns, "reconnects": connector.get("reconnects"),
                "downtime_ms": connector.get("downtime_ms"), "last_message_age_ms": last_msg_age}
    if last_msg_age is None or last_msg_age > th["connection_message_age_ms"]:
        return {"health": HEALTH_DEGRADED, "state": state, "reason": "NO_RECENT_MESSAGES",
                "connections": conns, "reconnects": connector.get("reconnects"),
                "downtime_ms": connector.get("downtime_ms"), "last_message_age_ms": last_msg_age}
    degraded_conns = [n for n, c in conns.items() if str(c.get("state")) not in ("CONNECTED", "")]
    return {
        "health": HEALTH_DEGRADED if degraded_conns else HEALTH_HEALTHY,
        "state": state,
        "reason": "PARTIAL_CONNECTION_LOSS" if degraded_conns else "MESSAGES_FLOWING",
        "connections": conns,
        "degraded_connections": degraded_conns,
        "reconnects": connector.get("reconnects"),
        "connection_errors": connector.get("connection_errors"),
        "downtime_ms": connector.get("downtime_ms"),
        "last_message_age_ms": last_msg_age,
        "messages_received": connector.get("messages_received"),
        "events_emitted": connector.get("events_emitted"),
        "ack_received": connector.get("acks_received"),
        "lifecycle": connector.get("lifecycle") or [],
    }


def _orderbook_health(dq: dict | None) -> dict:
    symbols = (dq or {}).get("symbols") or {}
    if not symbols:
        return {"health": HEALTH_UNKNOWN, "reason": "NO_SYMBOL_STATUS", "per_symbol": {}}
    per: dict[str, dict] = {}
    for sym, s in symbols.items():
        book = str(s.get("book_status") or "EMPTY")
        per[sym] = {"book_status": book, "health": BOOK_TO_HEALTH.get(book, HEALTH_UNKNOWN),
                    "reason": s.get("book_reason"),
                    "sequence_gaps": (s.get("counts") or {}).get("sequence_gaps"),
                    "resyncs": (s.get("counts") or {}).get("book_resyncs"),
                    "last_event_ts_ms": s.get("last_event_ts_ms"),
                    "depth_age_ms": s.get("depth_age_ms")}
    valid = sum(1 for v in per.values() if v["book_status"] == "VALID")
    health = HEALTH_HEALTHY if valid == len(per) else (
        HEALTH_UNHEALTHY if any(v["book_status"] == "INVALID" for v in per.values()) else HEALTH_DEGRADED)
    return {"health": health, "valid_symbols": valid, "symbols": len(per), "per_symbol": per}


def _storage_health(storage: dict | None, stream: dict | None, th: dict) -> dict:
    if not storage or storage.get("status") in (None, "DISABLED"):
        enabled = bool((stream or {}).get("storage", {}).get("enabled")) if stream else False
        return {"health": HEALTH_UNKNOWN, "status": (storage or {}).get("status", "DISABLED"),
                "reason": "STORAGE_DISABLED" if not enabled else "STORAGE_NOT_REPORTED"}
    status = str(storage.get("status") or "UNKNOWN")
    queue = storage.get("queue") or {}
    writer = storage.get("writer") or {}
    latency = storage.get("write_latency_ms") or {}
    pending_pct = queue.get("depth_pct")
    p95 = latency.get("p95_ms")
    reasons: list[str] = []
    if status == "HEALTHY":
        health = HEALTH_HEALTHY
    elif status == "DEGRADED":
        health = HEALTH_DEGRADED
        reasons.append("STORAGE_DEGRADED")
    elif status in ("ERROR", "LOW_DISK"):
        health = HEALTH_UNHEALTHY
        reasons.append(f"STORAGE_{status}")
    elif status == "STOPPED":
        health = HEALTH_DEGRADED
        reasons.append("STORAGE_STOPPED")
    else:
        health = HEALTH_UNKNOWN
        reasons.append("STORAGE_STATUS_UNKNOWN")
    if isinstance(pending_pct, (int, float)) and pending_pct >= th["storage_pending_warn_pct"]:
        health = worst_health([health, HEALTH_DEGRADED])
        reasons.append("STORAGE_BACKLOG")
    if isinstance(p95, (int, float)) and p95 >= th["storage_write_p95_warn_ms"]:
        health = worst_health([health, HEALTH_DEGRADED])
        reasons.append("STORAGE_WRITE_SLOW")
    disk_free = (storage.get("disk") or {}).get("free_mb")
    if isinstance(disk_free, (int, float)) and disk_free < th["disk_free_warn_mb"] and health == HEALTH_HEALTHY:
        health = HEALTH_DEGRADED
        reasons.append("DISK_FREE_LOW")
    return {
        "health": health, "status": status, "reasons": reasons,
        "pending_events": queue.get("events_pending"),
        "pending_pct": pending_pct,
        "events_written": storage.get("events_written"),
        "rejected_events": storage.get("rejected_events"),
        "dropped_events": storage.get("dropped_events"),
        "files": storage.get("files"),
        "avg_file_bytes": storage.get("avg_file_bytes"),
        "write_latency_ms": latency,
        "writer_running": writer.get("running"),
        "consecutive_errors": writer.get("consecutive_errors"),
        "last_error": writer.get("last_error"),
        "disk_free_mb": disk_free,
        "confirm_on_write": True,
    }


def _replay_health(replay: dict | None) -> dict:
    if not replay:
        return {"health": HEALTH_UNKNOWN, "status": "NOT_RUN",
                "reason": "NO_REPLAY_IN_THIS_SESSION"}
    status = str(replay.get("status") or "UNKNOWN")
    if status in ("COMPLETE", "OK", "DETERMINISTIC"):
        return {"health": HEALTH_HEALTHY, "status": status,
                "digest": replay.get("digest"), "events": replay.get("events"),
                "mode": replay.get("mode", "REPLAY")}
    if status in ("MISMATCH", "FAILED", "ERROR"):
        return {"health": HEALTH_UNHEALTHY, "status": status,
                "digest": replay.get("digest"), "reason": replay.get("error") or status}
    return {"health": HEALTH_UNKNOWN, "status": status, "digest": replay.get("digest")}


def build_reliability_report(*, stream: dict | None, dq: dict | None = None,
                             storage: dict | None = None, clock: dict | None = None,
                             replay: dict | None = None, ledger: dict | None = None,
                             resources: dict | None = None, thresholds: dict | None = None,
                             storage_enabled: bool | None = None,
                             now_ms: int | None = None) -> dict:
    """Assemble the Phase 5 operational report from existing component payloads."""
    th = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    now = int(now_ms if now_ms is not None else time.time() * 1000)
    dq = dq or ((stream or {}).get("dq") or {})
    storage = storage if storage is not None else (stream or {}).get("storage")
    queue_cfg = (stream or {}).get("queue") or {}
    latency = (dq or {}).get("latency_ms") or (stream or {}).get("latency_ms") or {}
    queue_delay = latency.get("queue_delay") or {}

    connection = _connection_health(stream, dq, th, now)
    dq_status = (dq or {}).get("overall_status")
    data_quality = {
        "health": health_from(dq_status, DQ_TO_HEALTH),
        "status": dq_status or "UNKNOWN",
        "totals": (dq or {}).get("totals") or {},
        "clock": None,
    }
    orderbook = _orderbook_health(dq)
    storage_h = _storage_health(storage, stream, th)
    clock_h = clock_health(clock or (dq or {}).get("clock"), th)
    data_quality["clock"] = clock_h["health"]

    qm = QueueMonitor(int(queue_cfg.get("maxsize") or 1),
                      warn_pct=th["queue_warn_pct"], critical_pct=th["queue_critical_pct"],
                      slow_consumer_p95_ms=th["slow_consumer_p95_ms"], clock=lambda: now)
    queue = qm.observe(queue_cfg.get("depth"), queue_delay)
    if queue_delay.get("p95_ms") is None:
        queue["health"] = HEALTH_UNKNOWN if queue["health"] == HEALTH_HEALTHY else queue["health"]
        queue["reason"] = "NO_DELAY_SAMPLES"
    elif queue_delay.get("p95_ms") is not None and queue_delay["p95_ms"] >= th["queue_delay_p95_ms"]:
        queue["health"] = worst_health([queue["health"], HEALTH_DEGRADED])
        queue["reason"] = "QUEUE_DELAY_ELEVATED"
    if queue.get("overloaded"):
        queue["reason"] = "QUEUE_OVERLOADED"

    resources = resources if resources is not None else resource_snapshot(cache_ms=int(th["resource_sample_cache_ms"]))
    res_health = HEALTH_UNKNOWN
    res_reasons: list[str] = []
    if resources.get("ok"):
        res_health = HEALTH_HEALTHY
        if isinstance(resources.get("cpu_pct"), (int, float)) and resources["cpu_pct"] >= th["cpu_warn_pct"]:
            res_health = HEALTH_DEGRADED
            res_reasons.append("CPU_HIGH")
        if isinstance(resources.get("ram_pct"), (int, float)) and resources["ram_pct"] >= th["ram_warn_pct"]:
            res_health = HEALTH_DEGRADED
            res_reasons.append("RAM_HIGH")
        if isinstance(resources.get("disk_free_mb"), (int, float)) and resources["disk_free_mb"] < th["disk_free_warn_mb"]:
            res_health = worst_health([res_health, HEALTH_DEGRADED])
            res_reasons.append("DISK_FREE_LOW")

    replay_h = _replay_health(replay)
    throughput = (stream or {}).get("throughput") or {}
    required = [connection["health"], data_quality["health"], orderbook["health"]]
    if storage_enabled is True:
        required.append(storage_h["health"])
    if clock or dq:
        required.append(clock_h["health"])
    overall = worst_health(required)
    # A missing required measurement is never presented as HEALTHY.
    if overall == HEALTH_HEALTHY and any(h == HEALTH_UNKNOWN for h in required):
        overall = HEALTH_DEGRADED

    subsystems = {
        "connection": connection,
        "data_quality": data_quality,
        "orderbook": orderbook,
        "queue": queue,
        "storage": storage_h,
        "clock": clock_h,
        "replay": replay_h,
        "resources": {"health": res_health, "reasons": res_reasons, **(resources or {})},
        "latency": {
            "feed_ms": latency.get("feed_exchange_to_receive"),
            "corrected_one_way_ms": latency.get("clock_corrected_one_way_delay"),
            "queue_delay_ms": queue_delay,
            "processing_ms": latency.get("processing"),
            "storage_write_ms": latency.get("storage_write"),
            "event_to_storage_ms": latency.get("event_to_storage_write"),
        },
        "throughput": throughput,
    }
    blockers = [k for k, v in subsystems.items()
                if isinstance(v, dict) and v.get("health") in (HEALTH_UNHEALTHY, HEALTH_UNKNOWN)
                and k in ("connection", "data_quality", "orderbook", "storage", "clock")]
    return {
        "version": RELIABILITY_VERSION,
        "overall": overall,
        "label": {"HEALTHY": "SYSTEM HEALTHY", "DEGRADED": "SYSTEM DEGRADED",
                  "UNHEALTHY": "SYSTEM UNHEALTHY", "UNKNOWN": "SYSTEM UNKNOWN"}[overall],
        "subsystems": subsystems,
        "blockers": blockers,
        "accounting": ledger or {},
        "thresholds": th,
        "data_modes": {
            "stream": (stream or {}).get("data_mode"),
            "declared": "LIVE_PUBLIC_STREAM / HISTORICAL / REPLAY / PAPER only; LIVE_AUTHORIZED is unreachable",
        },
        "evaluated_at_ms": now,
        "definitions": {
            "connection.health": "CONNECTED socket + recent messages; an open socket alone is DEGRADED/UNHEALTHY",
            "queue.occupancy_pct": "queue depth / capacity at sample time",
            "queue_delay_ms": "processing_start_mono_ns - receive_mono_ns (local monotonic, no clock offset)",
            "processing_ms": "processing_done_mono_ns - processing_start_mono_ns",
            "feed_ms": "receive_ts_ms - exchange_ts_ms (includes local clock offset)",
            "corrected_one_way_ms": "feed delay minus estimated clock offset (estimate, not a measurement)",
            "storage_write_ms": "batch Parquet write duration measured after the file rename completes",
            "accounting": "received/queued/processed/persisted/rejected/dropped counters (bounded, since process start)",
        },
    }
