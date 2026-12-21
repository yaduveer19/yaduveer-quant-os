"""Data Quality monitoring with explicit source states (Phase 2).

States: CONNECTING, HEALTHY, DEGRADED, STALE, DISCONNECTED, INVALID.
Downstream agents may use streaming features as trusted evidence only while the
symbol status is HEALTHY. STALE / INVALID / DISCONNECTED / CONNECTING block the
Signal Council and the Risk Engine (fail-closed).
"""
from __future__ import annotations

import math
import threading
from collections import deque
from typing import Any, Callable, Iterable

from .core import now_ms

STATUS_CONNECTING = "CONNECTING"
STATUS_HEALTHY = "HEALTHY"
STATUS_DEGRADED = "DEGRADED"
STATUS_STALE = "STALE"
STATUS_DISCONNECTED = "DISCONNECTED"
STATUS_INVALID = "INVALID"
ALL_STATUSES = (STATUS_CONNECTING, STATUS_HEALTHY, STATUS_DEGRADED, STATUS_STALE,
                STATUS_DISCONNECTED, STATUS_INVALID)

STREAM_KINDS = ("depth", "trades", "mark_price", "book_ticker")
DEFAULT_STALE_MS = {"depth": 5000, "trades": 10000, "mark_price": 12000, "book_ticker": 5000}
DEFAULT_FLAG_TTL_MS = 15000

# Flags that make a symbol DEGRADED while active (book gap is handled separately).
_DEGRADING_FLAGS = {"QUEUE_OVERFLOW", "DROPPED_EVENTS", "MALFORMED_MESSAGE", "PARSE_ERROR",
                    "STORAGE_WRITE_FAILURE", "OUT_OF_ORDER"}


def percentile(sorted_values: list[float], p: float) -> float | None:
    """Nearest-rank percentile on an already sorted list. None when empty."""
    n = len(sorted_values)
    if n == 0:
        return None
    if p <= 0:
        return sorted_values[0]
    if p >= 100:
        return sorted_values[-1]
    idx = max(0, min(n - 1, int(math.ceil(p / 100.0 * n)) - 1))
    return sorted_values[idx]


class LatencyTracker:
    """Bounded latency observations (milliseconds) with p50 / p95 / p99."""

    def __init__(self, max_samples: int = 20000, min_samples: int = 1) -> None:
        self._samples: deque[float] = deque(maxlen=max(100, int(max_samples)))
        self._lock = threading.Lock()
        self.count = 0
        self.min_samples = max(1, int(min_samples))
        self._cache: dict | None = None

    def add(self, value_ms: float | None) -> None:
        if value_ms is None or not isinstance(value_ms, (int, float)) or not math.isfinite(value_ms):
            return
        with self._lock:
            self._samples.append(float(value_ms))
            self.count += 1
            self._cache = None

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()
            self.count = 0
            self._cache = None

    def stats(self) -> dict:
        with self._lock:
            if self._cache is not None:
                return dict(self._cache)
            vals = sorted(self._samples)
            n = len(vals)
            sufficient = n >= self.min_samples
            if not n:
                out = {"count": 0, "p50_ms": None, "p95_ms": None, "p99_ms": None,
                       "min_ms": None, "max_ms": None, "mean_ms": None,
                       "sufficient": False, "min_samples": self.min_samples}
            else:
                out = {
                    "count": n,
                    "p50_ms": round(percentile(vals, 50), 3) if sufficient else None,
                    "p95_ms": round(percentile(vals, 95), 3) if sufficient else None,
                    "p99_ms": round(percentile(vals, 99), 3) if sufficient else None,
                    "min_ms": round(vals[0], 3),
                    "max_ms": round(vals[-1], 3),
                    "mean_ms": round(sum(vals) / n, 3),
                    "sufficient": sufficient, "min_samples": self.min_samples,
                }
            self._cache = out
            return dict(out)


class DataQualityMonitor:
    """Tracks connection state, feed freshness, delays, gaps and error counters."""

    def __init__(self, symbols: Iterable[str], *,
                 stale_ms: dict[str, int] | None = None,
                 flag_ttl_ms: int = DEFAULT_FLAG_TTL_MS,
                 clock: Callable[[], int] | None = None,
                 latency_max_samples: int = 20000,
                 latency_min_samples: int = 1,
                 incident_limit: int = 100) -> None:
        self.symbols = [s.upper() for s in symbols]
        self.stale_ms = {**DEFAULT_STALE_MS, **(stale_ms or {})}
        self.flag_ttl_ms = int(flag_ttl_ms)
        self.clock = clock or now_ms
        self._lock = threading.RLock()
        self.connection = STATUS_CONNECTING
        self.connection_since_ms = self.clock()
        self.connection_reason: str | None = None
        self.connections: dict[str, dict] = {}
        self.feed_latency = LatencyTracker(latency_max_samples, latency_min_samples)
        self.clock_corrected_latency = LatencyTracker(latency_max_samples, latency_min_samples)
        self.processing_latency = LatencyTracker(latency_max_samples, latency_min_samples)
        self.queue_latency = LatencyTracker(latency_max_samples, latency_min_samples)
        self.storage_write_latency = LatencyTracker(latency_max_samples, latency_min_samples)
        self.storage_event_latency = LatencyTracker(latency_max_samples, latency_min_samples)
        self.exchange_delay = LatencyTracker(latency_max_samples, latency_min_samples)
        self._clock_sync: dict | None = None
        self._clock_offset_ms = 0.0
        self._clock_synced = False
        self._incidents: deque[dict] = deque(maxlen=max(10, int(incident_limit)))
        self._global_malformed = 0  # malformed frames with no resolvable symbol
        self._state: dict[str, dict] = {}
        for sym in self.symbols:
            self._state[sym] = {
                "streams": {k: {"last_event_ts_ms": None, "last_receive_ts_ms": None, "count": 0,
                                "gaps": 0, "malformed": 0, "duplicates": 0} for k in STREAM_KINDS},
                "book_status": "EMPTY",
                "book_reason": None,
                "running": False,
                "active_flags": {},
                "counts": {"events": 0, "sequence_gaps": 0, "malformed_messages": 0,
                           "duplicate_messages": 0, "queue_overflow": 0, "dropped_events": 0,
                           "book_resyncs": 0, "storage_write_failures": 0},
                "last_event_ts_ms": None,
                "last_receive_ts_ms": None,
            }

    # ------------------------------------------------------------- state changes
    def note_connection(self, state: str, detail: str | None = None) -> None:
        with self._lock:
            if state != self.connection:
                self.connection = state
                self.connection_since_ms = self.clock()
            self.connection_reason = detail
            if state == "CONNECTED":
                # Streams keep their previous freshness; evaluation detects STALE if they stop.
                pass

    def note_connection_instance(self, name: str, state: str, **extra: Any) -> None:
        """Record per-connection state for UI (public / market connections)."""
        with self._lock:
            cur = self.connections.get(name, {})
            cur.update({"name": name, "state": state, "updated_at_ms": self.clock(), **extra})
            self.connections[name] = cur

    def set_running(self, running: bool) -> None:
        with self._lock:
            for st in self._state.values():
                st["running"] = running

    def record_incident(self, kind: str, symbol: str | None = None, detail: Any = None) -> None:
        with self._lock:
            self._incidents.appendleft({"ts_ms": self.clock(), "kind": kind,
                                        "symbol": symbol, "detail": detail})
            if symbol and symbol.upper() in self._state:
                st = self._state[symbol.upper()]
                if kind in ("MALFORMED_MESSAGE", "PARSE_ERROR"):
                    st["counts"]["malformed_messages"] += 1
                    st["active_flags"]["MALFORMED_MESSAGE"] = self.clock()

    def set_clock_sync(self, estimate: dict | None) -> None:
        """Attach the latest exchange-vs-local clock offset estimate."""
        with self._lock:
            if not isinstance(estimate, dict):
                return
            self._clock_sync = dict(estimate)
            off = estimate.get("offset_ms")
            if isinstance(off, (int, float)) and math.isfinite(float(off)):
                # Keep applying the last good offset if a later refresh attempt fails.
                self._clock_offset_ms = float(off)
                self._clock_synced = True

    # ------------------------------------------------------------- event notes
    def note_event(self, symbol: str, kind: str, *, exchange_ts_ms: int | None,
                   receive_ts_ms: int | None, now_ms: int | None = None) -> None:
        sym = symbol.upper()
        now = now_ms if now_ms is not None else self.clock()
        with self._lock:
            st = self._state.get(sym)
            if st is None:
                return
            s = st["streams"].setdefault(kind, {"last_event_ts_ms": None, "last_receive_ts_ms": None,
                                                "count": 0, "gaps": 0, "malformed": 0, "duplicates": 0})
            s["count"] += 1
            if exchange_ts_ms is not None:
                s["last_event_ts_ms"] = int(exchange_ts_ms)
            rx = int(receive_ts_ms) if receive_ts_ms is not None else now
            s["last_receive_ts_ms"] = rx
            st["counts"]["events"] += 1
            st["last_receive_ts_ms"] = max(st["last_receive_ts_ms"] or 0, rx)
            if exchange_ts_ms is not None:
                st["last_event_ts_ms"] = max(st["last_event_ts_ms"] or 0, int(exchange_ts_ms))
                delay = rx - int(exchange_ts_ms)
                self.feed_latency.add(delay)
                self.exchange_delay.add(now - int(exchange_ts_ms))
                if self._clock_synced:
                    # offset = exchange clock - local clock. Corrected local receive time
                    # is rx - offset, so corrected delay = observed delay - offset.
                    self.clock_corrected_latency.add(delay - self._clock_offset_ms)
            else:
                self.feed_latency.add(now - rx)

    def note_processing(self, latency_ms: float | None, queue_ms: float | None = None) -> None:
        self.processing_latency.add(latency_ms)
        self.queue_latency.add(queue_ms)

    def note_storage_write(self, duration_ms: float | None, event_to_write_ms: list[float] | None = None) -> None:
        self.storage_write_latency.add(duration_ms)
        for v in event_to_write_ms or []:
            self.storage_event_latency.add(v)

    def note_malformed(self, symbol: str | None, detail: str) -> None:
        sym = symbol.upper() if symbol else None
        with self._lock:
            self._incidents.appendleft({"ts_ms": self.clock(), "kind": "MALFORMED_MESSAGE",
                                        "symbol": sym, "detail": detail[:240]})
            if sym and sym in self._state:
                st = self._state[sym]
                st["counts"]["malformed_messages"] += 1
                st["active_flags"]["MALFORMED_MESSAGE"] = self.clock()
            elif sym is None:
                # message without a resolvable symbol: still counts globally
                self._global_malformed += 1
                for st in self._state.values():
                    st["active_flags"].setdefault("MALFORMED_MESSAGE", self.clock())

    def note_duplicate(self, symbol: str | None, kind: str) -> None:
        sym = symbol.upper() if symbol else None
        with self._lock:
            if sym and sym in self._state:
                st = self._state[sym]
                st["counts"]["duplicate_messages"] += 1
                s = st["streams"].get(kind)
                if s is not None:
                    s["duplicates"] += 1

    def note_gap(self, symbol: str, expected: Any, got: Any, detail: str | None = None) -> None:
        sym = symbol.upper()
        with self._lock:
            st = self._state.get(sym)
            if st is None:
                return
            st["counts"]["sequence_gaps"] += 1
            for s in st["streams"].values():
                s["gaps"] += 0  # per-stream gap attributed by caller where known
            st["active_flags"]["SEQUENCE_GAP"] = self.clock()
            self._incidents.appendleft({"ts_ms": self.clock(), "kind": "SEQUENCE_GAP", "symbol": sym,
                                        "detail": {"expected": expected, "got": got, "note": detail}})

    def note_book(self, symbol: str, status: str, reason: str | None = None) -> None:
        sym = symbol.upper()
        with self._lock:
            st = self._state.get(sym)
            if st is None:
                return
            prev = st["book_status"]
            st["book_status"] = status
            st["book_reason"] = reason
            if status == "VALID":
                st["active_flags"].pop("BOOK_INVALID", None)
                st["active_flags"].pop("SEQUENCE_GAP", None)
            elif status == "INVALID":
                st["active_flags"]["BOOK_INVALID"] = self.clock()
                if prev == "VALID":
                    st["counts"]["book_resyncs"] += 1

    def note_overflow(self, symbol: str | None, dropped: int = 1) -> None:
        sym = symbol.upper() if symbol else None
        with self._lock:
            self._incidents.appendleft({"ts_ms": self.clock(), "kind": "QUEUE_OVERFLOW",
                                        "symbol": sym, "detail": {"dropped": int(dropped)}})
            targets = [self._state[sym]] if sym and sym in self._state else list(self._state.values())
            for st in targets:
                st["counts"]["queue_overflow"] += int(dropped)
                st["counts"]["dropped_events"] += int(dropped)
                st["active_flags"]["QUEUE_OVERFLOW"] = self.clock()
                st["active_flags"]["DROPPED_EVENTS"] = self.clock()

    def note_storage(self, ok: bool, error: str | None = None, symbol: str | None = None) -> None:
        with self._lock:
            if ok:
                return
            self._incidents.appendleft({"ts_ms": self.clock(), "kind": "STORAGE_WRITE_FAILURE",
                                        "symbol": symbol, "detail": (error or "write failed")[:240]})
            targets = [self._state[symbol.upper()]] if symbol and symbol.upper() in self._state else list(self._state.values())
            for st in targets:
                st["counts"]["storage_write_failures"] += 1
                st["active_flags"]["STORAGE_WRITE_FAILURE"] = self.clock()

    # ------------------------------------------------------------- evaluation
    def _age(self, ts: int | None, now: int) -> int | None:
        if ts is None:
            return None
        return max(0, now - int(ts))

    def _active_flags(self, st: dict, now: int) -> list[str]:
        flags = []
        for f, ts in list(st["active_flags"].items()):
            if now - int(ts) <= self.flag_ttl_ms:
                flags.append(f)
            else:
                st["active_flags"].pop(f, None)
        return sorted(flags)

    def symbol_status(self, symbol: str, now: int | None = None) -> dict:
        sym = symbol.upper()
        now = now if now is not None else self.clock()
        with self._lock:
            st = self._state.get(sym)
            if st is None:
                return {"symbol": sym, "status": STATUS_INVALID, "reasons": ["UNKNOWN_SYMBOL"],
                        "flags": ["UNKNOWN_SYMBOL"], "feed_age_ms": None, "book_status": "EMPTY",
                        "counts": {}, "streams": {}, "latency": {}}
            conn = self.connection
            flags = self._active_flags(st, now)
            reasons: list[str] = []
            streams = {}
            ages: dict[str, int | None] = {}
            for kind, s in st["streams"].items():
                receive_age = self._age(s["last_receive_ts_ms"], now)
                event_age = self._age(s["last_event_ts_ms"], now) if s["last_event_ts_ms"] is not None else receive_age
                ages[kind] = event_age
                streams[kind] = {
                    "last_event_ts_ms": s["last_event_ts_ms"],
                    "last_receive_ts_ms": s["last_receive_ts_ms"],
                    "age_ms": event_age,
                    "count": s["count"],
                    "gaps": s["gaps"],
                    "malformed": s["malformed"],
                    "duplicates": s["duplicates"],
                }
            book_status = st["book_status"]
            depth_age = ages.get("depth")
            trades_age = ages.get("trades")
            feed_age = depth_age if depth_age is not None else trades_age

            # --- decide status (most severe first)
            status = STATUS_HEALTHY
            if conn in (STATUS_DISCONNECTED, "STOPPED"):
                status = STATUS_DISCONNECTED
                reasons.append(f"WS_{conn}")
            elif book_status == "INVALID":
                status = STATUS_INVALID
                reasons.append("BOOK_INVALID")
            elif any(f in flags for f in ("SEQUENCE_GAP", "BOOK_INVALID")):
                status = STATUS_INVALID
                reasons.extend(f for f in flags if f in ("SEQUENCE_GAP", "BOOK_INVALID"))
            elif conn == "CONNECTING" and not any(s["count"] for s in st["streams"].values()):
                status = STATUS_CONNECTING
                reasons.append("NO_EVENTS_YET")
            elif book_status in ("EMPTY", "SYNCING"):
                status = STATUS_CONNECTING
                reasons.append("BOOK_SYNCING" if book_status == "SYNCING" else "BOOK_EMPTY")
            elif depth_age is None or trades_age is None or depth_age > self.stale_ms["depth"] \
                    or trades_age > self.stale_ms["trades"]:
                status = STATUS_STALE
                if depth_age is None:
                    reasons.append("NO_DEPTH_DATA")
                elif depth_age > self.stale_ms["depth"]:
                    reasons.append("DEPTH_STALE")
                if trades_age is None:
                    reasons.append("NO_TRADE_DATA")
                elif trades_age > self.stale_ms["trades"]:
                    reasons.append("TRADES_STALE")
            else:
                degraded: list[str] = []
                for kind in ("mark_price", "book_ticker"):
                    age = ages.get(kind)
                    if age is not None and age > self.stale_ms.get(kind, 10000):
                        degraded.append(f"{kind.upper()}_STALE")
                degraded.extend(f for f in flags if f in _DEGRADING_FLAGS)
                if st["counts"]["sequence_gaps"] > 0 and "SEQUENCE_GAP" in flags:
                    degraded.append("TRADE_SEQUENCE_GAP")
                if degraded:
                    status = STATUS_DEGRADED
                    reasons.extend(sorted(set(degraded)))
                elif st["streams"].get("trades", {}).get("gaps", 0) > 0 and flags:
                    status = STATUS_DEGRADED
                    reasons.append("STREAM_FLAGS")

            return {
                "symbol": sym,
                "status": status,
                "reasons": sorted(set(reasons)),
                "flags": flags,
                "feed_age_ms": feed_age,
                "depth_age_ms": depth_age,
                "trades_age_ms": trades_age,
                "mark_age_ms": ages.get("mark_price"),
                "book_ticker_age_ms": ages.get("book_ticker"),
                "book_status": book_status,
                "book_reason": st["book_reason"],
                "counts": dict(st["counts"]),
                "streams": streams,
                "last_event_ts_ms": st["last_event_ts_ms"],
                "last_receive_ts_ms": st["last_receive_ts_ms"],
                "checked_at_ms": now,
                "stale_ms": dict(self.stale_ms),
            }

    def overall_status(self, now: int | None = None) -> str:
        now = now if now is not None else self.clock()
        with self._lock:
            conn = self.connection
        if conn in (STATUS_DISCONNECTED, "STOPPED"):
            return STATUS_DISCONNECTED
        if not self.symbols:
            return STATUS_CONNECTING
        states = [self.symbol_status(s, now)["status"] for s in self.symbols]
        if all(s == STATUS_HEALTHY for s in states):
            return STATUS_HEALTHY
        if any(s in (STATUS_INVALID,) for s in states):
            return STATUS_INVALID
        if any(s == STATUS_STALE for s in states):
            return STATUS_STALE
        if any(s in (STATUS_DEGRADED,) for s in states):
            return STATUS_DEGRADED
        if all(s == STATUS_CONNECTING for s in states):
            return STATUS_CONNECTING
        if conn != "CONNECTED":
            return STATUS_DISCONNECTED
        return STATUS_DEGRADED

    def to_agent_dq(self, symbol: str, now: int | None = None) -> dict:
        """Map streaming status to the existing agent/risk DQ contract.

        Only HEALTHY maps to status "OK". Everything else blocks the council
        and the risk engine with explicit flags.
        """
        s = self.symbol_status(symbol, now)
        st = s["status"]
        if st == STATUS_HEALTHY:
            return {"status": "OK", "flags": [], "confidence": 1.0,
                    "age_ms": s["depth_age_ms"], "stream_status": st, "reasons": s["reasons"]}
        if st == STATUS_DEGRADED:
            agent_status, conf = "DEGRADED", 0.6
        else:
            agent_status, conf = "INVALID", 0.0
        flags = [f"STREAM_{st}"] + [f"STREAM_{r}" for r in s["reasons"]][:4]
        return {"status": agent_status, "flags": flags, "confidence": conf,
                "age_ms": s["depth_age_ms"], "stream_status": st, "reasons": s["reasons"]}

    def snapshot(self, now: int | None = None) -> dict:
        now = now if now is not None else self.clock()
        with self._lock:
            symbols = {s: self.symbol_status(s, now) for s in self.symbols}
            incidents = list(self._incidents)[:40]
            conn_info = {"state": self.connection, "since_ms": self.connection_since_ms,
                         "reason": self.connection_reason,
                         "connections": {k: dict(v) for k, v in self.connections.items()}}
            totals = {"events": 0, "sequence_gaps": 0, "malformed_messages": 0,
                      "duplicate_messages": 0, "queue_overflow": 0, "dropped_events": 0,
                      "book_resyncs": 0, "storage_write_failures": 0}
            for st in self._state.values():
                for k, v in st["counts"].items():
                    totals[k] = totals.get(k, 0) + int(v)
            totals["malformed_messages"] += self._global_malformed
        return {
            "overall_status": self.overall_status(now),
            "connection": conn_info,
            "symbols": symbols,
            "incidents": incidents,
            "totals": totals,
            "latency_ms": {
                # Observed age: receive_wall - exchange_ts. Includes local clock offset.
                "observed_event_age": self.feed_latency.stats(),
                "feed_exchange_to_receive": self.feed_latency.stats(),
                # Estimated one-way delay after subtracting the estimated clock offset.
                "clock_corrected_one_way_delay": self.clock_corrected_latency.stats(),
                # Local monotonic stages (no clock-offset dependence).
                "queue_delay": self.queue_latency.stats(),
                "processing": self.processing_latency.stats(),
                "storage_write": self.storage_write_latency.stats(),
                "event_to_storage_write": self.storage_event_latency.stats(),
                # Legacy alias used by the Phase 2 UI/smoke script.
                "exchange_ts_delay": self.exchange_delay.stats(),
            },
            "clock": dict(self._clock_sync) if self._clock_sync else {
                "ok": False, "offset_ms": None, "uncertainty_ms": None,
                "note": "no clock sync yet; corrected one-way delay is not reported"},
            "stale_ms": dict(self.stale_ms),
            "evaluated_at_ms": now,
        }
