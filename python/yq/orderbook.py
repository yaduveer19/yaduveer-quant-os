"""Local aggregated L2 order book with Binance USD-M futures snapshot/diff sync.

Official rules (verified 2026-12-21, docs referenced in
docs/PHASE2_DATA_SOURCE_RESEARCH.md):
  1. Buffer diff-depth events while a REST snapshot is requested.
  2. Drop any event with u < snapshot.lastUpdateId.
  3. The first processed event must satisfy U <= lastUpdateId <= u.
  4. Every later event must have pu == previous event's u; otherwise resync.
  5. Diff quantities are absolute; quantity 0 removes the price level.
  6. Removing a level that is not present locally is normal and is ignored.

This book is *aggregated L2* (market by price). It is never L3. When sequence
synchronization fails the book becomes INVALID, all trusted derived getters
return None / empty and the caller must apply a fresh snapshot.
"""
from __future__ import annotations

import heapq
import threading
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

BOOK_EMPTY = "EMPTY"
BOOK_SYNCING = "SYNCING"
BOOK_VALID = "VALID"
BOOK_INVALID = "INVALID"
BOOK_STALE = "STALE"  # explicit: sequence may be intact but data is too old to trade

_MAX_LEVELS_DEFAULT = 2000
_VIEW_DEFAULT = 20


def _dec(value: Any) -> Decimal | None:
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    try:
        if value is None or isinstance(value, bool):
            return None
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def parse_levels(levels: Iterable[Any] | None) -> list[tuple[Decimal, Decimal]]:
    """Validate and parse [[price, qty], ...] into positive-price Decimal pairs.

    Raises ValueError on any malformed level so a partial update is never applied.
    Levels with quantity <= 0 are kept (qty 0 means remove level in a delta) only
    when called for deltas; snapshots filter them out in apply_snapshot.
    """
    out: list[tuple[Decimal, Decimal]] = []
    if levels is None:
        return out
    if not isinstance(levels, (list, tuple)):
        raise ValueError("levels must be a list")
    for lvl in levels:
        if not isinstance(lvl, (list, tuple)) or len(lvl) < 2:
            raise ValueError("bad price level")
        px = _dec(lvl[0])
        qty = _dec(lvl[1])
        if px is None or qty is None or px <= 0 or qty < 0:
            raise ValueError("bad price level value")
        out.append((px, qty))
    return out


class LocalOrderBook:
    """Aggregated L2 order book for one symbol on one venue."""

    def __init__(self, symbol: str, *, venue: str = "BINANCE", market_type: str = "PERP_USDT",
                 max_levels: int = _MAX_LEVELS_DEFAULT) -> None:
        self.symbol = symbol.upper()
        self.venue = venue
        self.market_type = market_type
        self.max_levels = max(10, int(max_levels))
        self.bids: dict[Decimal, Decimal] = {}
        self.asks: dict[Decimal, Decimal] = {}
        self.status: str = BOOK_EMPTY
        self.last_update_id: int | None = None
        self.snapshot_update_id: int | None = None
        self.last_event_ts_ms: int | None = None
        self.last_receive_ts_ms: int | None = None
        self.last_snapshot_ts_ms: int | None = None
        self.gap_count = 0
        self.resync_count = 0
        self.duplicate_count = 0
        self.stale_count = 0
        self.applied_updates = 0
        self.last_reason: str | None = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------- snapshot
    def apply_snapshot(self, snapshot: dict) -> dict:
        """Load a REST depth snapshot. Book becomes SYNCING until a delta bridges it."""
        last_id = snapshot.get("last_update_id")
        if isinstance(last_id, bool) or not isinstance(last_id, int) or last_id < 0:
            try:
                if isinstance(last_id, bool):
                    raise TypeError("bool")
                last_id = int(last_id)
                if last_id < 0:
                    raise ValueError("negative")
            except (TypeError, ValueError):
                return {"applied": False, "status": self.status, "reason": "BAD_SNAPSHOT_ID", "need_snapshot": False}
        try:
            bids = parse_levels(snapshot.get("bids") or [])
            asks = parse_levels(snapshot.get("asks") or [])
        except (ValueError, TypeError) as exc:
            return {"applied": False, "status": self.status, "reason": "MALFORMED_LEVELS",
                    "detail": str(exc)[:120], "need_snapshot": False}
        with self._lock:
            self.bids = {px: qty for px, qty in bids if qty > 0}
            self.asks = {px: qty for px, qty in asks if qty > 0}
            self._prune_locked()
            self.snapshot_update_id = last_id
            self.last_update_id = last_id
            self.last_snapshot_ts_ms = snapshot.get("receive_ts_ms") or snapshot.get("time_ms")
            if snapshot.get("event_ts_ms") is not None:
                self.last_event_ts_ms = int(snapshot["event_ts_ms"])
            shape = self._structure_reason_locked()
            if shape is None:
                self.status = BOOK_SYNCING
                self.last_reason = "SNAPSHOT_LOADED"
            else:
                self.status = BOOK_INVALID
                self.last_reason = {"EMPTY_BID_SIDE": "EMPTY_SNAPSHOT",
                                    "EMPTY_ASK_SIDE": "EMPTY_SNAPSHOT"}.get(shape, shape)
                self.resync_count += 1
            return {"applied": True, "status": self.status, "last_update_id": last_id,
                    "reason": self.last_reason}

    # ------------------------------------------------------------- delta
    def apply_delta(self, delta: dict) -> dict:
        """Apply one diff-depth update using official USD-M sequence rules.

        delta: {first_update_id (U), last_update_id (u), prev_update_id (pu),
                bids, asks, event_ts_ms, receive_ts_ms}
        Returns {applied, status, reason, need_snapshot, gap?}.
        """
        try:
            first_id = int(delta.get("first_update_id"))
            last_id = int(delta.get("last_update_id"))
            pu_raw = delta.get("prev_update_id")
            pu = int(pu_raw) if pu_raw is not None else None
        except (TypeError, ValueError):
            return {"applied": False, "status": self.status, "reason": "MALFORMED_IDS", "need_snapshot": False}
        if first_id < 0 or last_id < first_id:
            return {"applied": False, "status": self.status, "reason": "MALFORMED_IDS", "need_snapshot": False}
        try:
            bid_updates = parse_levels(delta.get("bids") or [])
            ask_updates = parse_levels(delta.get("asks") or [])
        except ValueError:
            return {"applied": False, "status": self.status, "reason": "MALFORMED_LEVELS", "need_snapshot": False}

        with self._lock:
            if self.status == BOOK_EMPTY or self.last_update_id is None:
                return {"applied": False, "status": self.status, "reason": "NO_SNAPSHOT", "need_snapshot": True}

            if self.status == BOOK_SYNCING:
                snap_id = self.snapshot_update_id if self.snapshot_update_id is not None else self.last_update_id
                if last_id < snap_id:
                    self.duplicate_count += 1
                    return {"applied": False, "status": self.status, "reason": "STALE_DELTA", "need_snapshot": False}
                if first_id <= snap_id <= last_id:
                    self._apply_levels_locked(bid_updates, ask_updates)
                    self.last_update_id = last_id
                    self._touch_timestamps(delta)
                    shape = self._structure_reason_locked()
                    if shape is not None:
                        self._invalidate_locked(shape)
                        return {"applied": False, "status": self.status, "reason": shape, "need_snapshot": True}
                    self.status = BOOK_VALID
                    self.applied_updates += 1
                    self.last_reason = "BRIDGED_SNAPSHOT"
                    return {"applied": True, "status": self.status, "reason": "BRIDGED_SNAPSHOT", "need_snapshot": False}
                # first_id > snap_id: updates between snapshot and stream are missing
                self._invalidate_locked("GAP_AFTER_SNAPSHOT")
                return {"applied": False, "status": self.status, "reason": "GAP_AFTER_SNAPSHOT",
                        "need_snapshot": True, "expected_prev": snap_id, "got_first": first_id}

            if self.status == BOOK_INVALID:
                return {"applied": False, "status": self.status, "reason": "BOOK_INVALID", "need_snapshot": True}

            # status == VALID
            if last_id <= (self.last_update_id or -1):
                self.duplicate_count += 1
                return {"applied": False, "status": self.status, "reason": "DUPLICATE_OR_STALE", "need_snapshot": False}
            if pu is None:
                self._invalidate_locked("MISSING_PREV_ID")
                return {"applied": False, "status": self.status, "reason": "MISSING_PREV_ID", "need_snapshot": True}
            if pu != self.last_update_id:
                expected = self.last_update_id
                self._invalidate_locked("SEQUENCE_GAP")
                return {"applied": False, "status": self.status, "reason": "SEQUENCE_GAP", "need_snapshot": True,
                        "expected_prev": expected, "got_prev": pu, "first_update_id": first_id, "last_update_id": last_id}
            # Official USD-M rule: pu must equal previous u. first_id must also
            # connect (U <= prev_u + 1) in practice; pu is the authoritative check.
            self._apply_levels_locked(bid_updates, ask_updates)
            self.last_update_id = last_id
            self._touch_timestamps(delta)
            shape = self._structure_reason_locked()
            if shape is not None:
                # A diff can remove the last level of a side or cross the book. Never
                # leave status=VALID for an invalid shape; force a fresh snapshot.
                self._invalidate_locked(shape)
                return {"applied": False, "status": self.status, "reason": shape, "need_snapshot": True}
            self.applied_updates += 1
            self.last_reason = "OK"
            return {"applied": True, "status": self.status, "reason": "OK", "need_snapshot": False}

    def mark_invalid(self, reason: str = "RESYNC_REQUESTED") -> dict:
        with self._lock:
            self._invalidate_locked(reason)
            return self.get_book_status()

    def mark_stale(self, reason: str = "STALE_FEED") -> dict:
        """Mark the book STALE without destroying levels; no derived value is published."""
        with self._lock:
            if self.status != BOOK_STALE:
                self.stale_count += 1
            self.status = BOOK_STALE
            self.last_reason = reason
            return self.get_book_status()

    def is_stale(self, now_ms: int, max_age_ms: int) -> bool:
        """True when the last applied book update is older than max_age_ms."""
        with self._lock:
            if self.last_event_ts_ms is None:
                return True
            return (int(now_ms) - int(self.last_event_ts_ms)) > int(max_age_ms)

    def reset(self) -> None:
        with self._lock:
            self.bids.clear()
            self.asks.clear()
            self.status = BOOK_EMPTY
            self.last_update_id = None
            self.snapshot_update_id = None
            self.last_reason = "RESET"

    # ------------------------------------------------------------- internals
    def _invalidate_locked(self, reason: str) -> None:
        if self.status != BOOK_INVALID:
            self.gap_count += 1
        self.status = BOOK_INVALID
        self.resync_count += 1
        self.last_reason = reason
        # Keep levels for diagnostics, but nothing derived is published while INVALID.

    def _touch_timestamps(self, delta: dict) -> None:
        if delta.get("event_ts_ms") is not None:
            self.last_event_ts_ms = int(delta["event_ts_ms"])
        if delta.get("receive_ts_ms") is not None:
            self.last_receive_ts_ms = int(delta["receive_ts_ms"])

    def _apply_levels_locked(self, bid_updates: list[tuple[Decimal, Decimal]],
                             ask_updates: list[tuple[Decimal, Decimal]]) -> None:
        for px, qty in bid_updates:
            if qty == 0:
                self.bids.pop(px, None)  # removing an absent level is normal
            else:
                self.bids[px] = qty
        for px, qty in ask_updates:
            if qty == 0:
                self.asks.pop(px, None)
            else:
                self.asks[px] = qty
        self._prune_locked()

    def _prune_locked(self) -> None:
        if len(self.bids) > self.max_levels:
            keep = sorted(self.bids.keys(), reverse=True)[: self.max_levels]
            self.bids = {px: self.bids[px] for px in keep}
        if len(self.asks) > self.max_levels:
            keep = sorted(self.asks.keys())[: self.max_levels]
            self.asks = {px: self.asks[px] for px in keep}

    def _sorted_bids(self, depth: int | None = None) -> list[tuple[Decimal, Decimal]]:
        # Top-N only: avoid sorting ~1000-2000 levels on every tick (Phase 3 optimization).
        if depth is None or depth >= len(self.bids):
            return sorted(self.bids.items(), key=lambda kv: kv[0], reverse=True)
        if depth <= 0:
            return []
        return heapq.nlargest(depth, self.bids.items(), key=lambda kv: kv[0])

    def _sorted_asks(self, depth: int | None = None) -> list[tuple[Decimal, Decimal]]:
        if depth is None or depth >= len(self.asks):
            return sorted(self.asks.items(), key=lambda kv: kv[0])
        if depth <= 0:
            return []
        return heapq.nsmallest(depth, self.asks.items(), key=lambda kv: kv[0])

    def _structure_reason_locked(self) -> str | None:
        """Return a structural invalidity reason, or None when book shape is valid."""
        if not self.bids:
            return "EMPTY_BID_SIDE"
        if not self.asks:
            return "EMPTY_ASK_SIDE"
        if max(self.bids) >= min(self.asks):
            return "CROSSED_BOOK"
        return None

    # ------------------------------------------------------------- public interface
    def is_valid(self) -> bool:
        with self._lock:
            return self.status == BOOK_VALID and self._structure_reason_locked() is None

    def status_label(self) -> str:
        """Explicit lifecycle label for the UI/API: EMPTY/SYNCING/VALID/INVALID/STALE."""
        return self.get_book_status()["status"]

    def get_best_bid(self) -> tuple[float, float] | None:
        """(best bid price, best bid quantity) or None when the book is not VALID."""
        with self._lock:
            if not self.is_valid():
                return None
            px, qty = self._sorted_bids(1)[0]
            return float(px), float(qty)

    def get_best_ask(self) -> tuple[float, float] | None:
        """(best ask price, best ask quantity) or None when the book is not VALID."""
        with self._lock:
            if not self.is_valid():
                return None
            px, qty = self._sorted_asks(1)[0]
            return float(px), float(qty)

    def get_mid_price(self) -> float | None:
        with self._lock:
            bb, ba = self.get_best_bid(), self.get_best_ask()
            if bb is None or ba is None:
                return None
            return (bb[0] + ba[0]) / 2.0

    def get_spread(self) -> float | None:
        with self._lock:
            bb, ba = self.get_best_bid(), self.get_best_ask()
            if bb is None or ba is None or ba[0] <= bb[0]:
                return None
            return ba[0] - bb[0]

    def get_order_book(self, depth: int = _VIEW_DEFAULT) -> dict:
        """Top-N book view. Empty bids/asks and status INVALID when not synchronized."""
        depth = max(1, int(depth))
        with self._lock:
            status = self.get_book_status()
            if status["status"] != BOOK_VALID:
                return {"symbol": self.symbol, "venue": self.venue, "market_type": self.market_type,
                        "status": status["status"], "valid": False,
                        "last_update_id": self.last_update_id, "ts_ms": self.last_event_ts_ms,
                        "bids": [], "asks": [], "mid": None, "spread": None, "reason": self.last_reason}
            bids = [[float(p), float(q)] for p, q in self._sorted_bids(depth)]
            asks = [[float(p), float(q)] for p, q in self._sorted_asks(depth)]
            best_bid, best_ask = bids[0][0], asks[0][0]
            mid = (best_bid + best_ask) / 2.0
            return {"symbol": self.symbol, "venue": self.venue, "market_type": self.market_type,
                    "status": BOOK_VALID, "valid": True,
                    "last_update_id": self.last_update_id, "ts_ms": self.last_event_ts_ms,
                    "receive_ts_ms": self.last_receive_ts_ms,
                    "bids": bids, "asks": asks, "mid": mid, "spread": best_ask - best_bid,
                    "spread_bps": (best_ask - best_bid) / mid * 10_000.0 if mid else None,
                    "level_count_bid": len(self.bids), "level_count_ask": len(self.asks)}

    def get_order_book_imbalance(self, levels: int = 5) -> float | None:
        """(bid_depth - ask_depth) / (bid_depth + ask_depth) over top N levels."""
        with self._lock:
            if not self.is_valid():
                return None
            b = sum(float(q) for _, q in self._sorted_bids(levels))
            a = sum(float(q) for _, q in self._sorted_asks(levels))
            tot = b + a
            if tot <= 0:
                return None
            return (b - a) / tot

    def get_microprice(self) -> float | None:
        with self._lock:
            bb, ba = self.get_best_bid(), self.get_best_ask()
            if bb is None or ba is None:
                return None
            bid, bid_q = bb
            ask, ask_q = ba
            if bid_q <= 0 or ask_q <= 0 or ask <= bid:
                return None
            return (ask * bid_q + bid * ask_q) / (bid_q + ask_q)

    def get_top_of_book(self) -> dict | None:
        with self._lock:
            bb, ba = self.get_best_bid(), self.get_best_ask()
            if bb is None or ba is None:
                return None
            return {"bid": bb[0], "bid_qty": bb[1], "ask": ba[0], "ask_qty": ba[1]}

    def get_book_imbalance(self, levels: int = 5) -> float | None:
        return self.get_order_book_imbalance(levels)

    def get_book_status(self) -> dict:
        with self._lock:
            shape = self._structure_reason_locked()
            valid = self.status == BOOK_VALID and shape is None
            display_status = self.status
            if not valid and display_status == BOOK_VALID:
                display_status = BOOK_INVALID  # defensive: never publish an invalid shape as VALID
                self.last_reason = shape or "INVALID_BOOK_SHAPE"
                self.status = BOOK_INVALID
            return {
                "symbol": self.symbol,
                "venue": self.venue,
                "market_type": self.market_type,
                "status": display_status,
                "valid": valid,
                "data_level": "L2_AGGREGATED",
                "last_update_id": self.last_update_id,
                "snapshot_update_id": self.snapshot_update_id,
                "last_event_ts_ms": self.last_event_ts_ms,
                "last_receive_ts_ms": self.last_receive_ts_ms,
                "last_snapshot_ts_ms": self.last_snapshot_ts_ms,
                "applied_updates": self.applied_updates,
                "sequence_gaps": self.gap_count,
                "resync_requests": self.resync_count,
                "duplicates_ignored": self.duplicate_count,
                "stale_transitions": self.stale_count,
                "levels_bid": len(self.bids),
                "levels_ask": len(self.asks),
                "reason": self.last_reason,
            }
