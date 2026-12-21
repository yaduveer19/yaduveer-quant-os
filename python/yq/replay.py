"""Deterministic event replay for recorded market events (Phase 2).

Replays stored events in timestamp order through the same L2 order book,
trade window and microstructure functions used by the live pipeline.
Replay output is always labelled REPLAY and is never presented as live data.
The same input dataset produces the same feature digest on every run.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import deque
from typing import Any, Callable, Iterable

from .microstructure import (CALC_VERSION as MICRO_CALC_VERSION, compute_book_features, ofi_from_top,
                             update_rate)
from .orderbook import BOOK_VALID, LocalOrderBook
from .tradeflow import DEFAULT_WINDOWS_MS, TradeWindow

REPLAY_LABEL = "REPLAY - NOT LIVE"
REPLAY_MODE = "REPLAY"
VALID_EVENT_TYPES = ("BOOK_SNAPSHOT", "BOOK_DELTA", "TRADE", "MARK_PRICE", "BBO")


def _canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


class ReplayEngine:
    """Replays events from a MarketDataStore (or any iterable) deterministically."""

    def __init__(self, store: Any | None = None, *,
                 speed: float = 0.0,
                 book_max_levels: int = 2000,
                 view_depth: int = 20,
                 windows_ms: Iterable[int] = DEFAULT_WINDOWS_MS,
                 delta_buffer_max: int = 5000,
                 feature_sample_limit: int = 25,
                 sleep_fn: Callable[[float], None] | None = None) -> None:
        self.store = store
        self.speed = max(0.0, float(speed))
        self.book_max_levels = max(10, int(book_max_levels))
        self.view_depth = max(1, int(view_depth))
        self.windows_ms = tuple(windows_ms)
        self.delta_buffer_max = max(10, int(delta_buffer_max))
        self.feature_sample_limit = max(0, int(feature_sample_limit))
        self._sleep = sleep_fn or time.sleep

    # ------------------------------------------------------------- state helpers
    def _new_symbol_state(self, sym: str) -> dict:
        return {
            "book": LocalOrderBook(sym, max_levels=self.book_max_levels),
            "trades": TradeWindow(windows_ms=self.windows_ms),
            "buffer": deque(maxlen=self.delta_buffer_max),
            "mark": None, "bbo": None,
            "prev_top": None, "prev_levels": None,
            "ofi_steps": deque(maxlen=50),
            "ofi_cum": 0.0,
            "update_ts": deque(maxlen=2000),
            "last_features": None,
        }

    def _reset_path_state(self, st: dict) -> None:
        st["prev_top"] = None
        st["prev_levels"] = None
        st["ofi_steps"].clear()
        st["ofi_cum"] = 0.0

    def _book_delta_payload(self, ev: dict) -> dict:
        p = ev.get("payload") or {}
        return {
            "first_update_id": p.get("first_update_id"), "last_update_id": p.get("last_update_id"),
            "prev_update_id": p.get("prev_update_id"), "bids": p.get("bids"), "asks": p.get("asks"),
            "event_ts_ms": ev.get("exchange_ts_ms"), "receive_ts_ms": ev.get("receive_ts_ms"),
        }

    def _apply_snapshot(self, sym: str, st: dict, ev: dict) -> str:
        p = ev.get("payload") or {}
        book: LocalOrderBook = st["book"]
        res = book.apply_snapshot({
            "last_update_id": p.get("last_update_id"),
            "bids": p.get("bids") or [], "asks": p.get("asks") or [],
            "event_ts_ms": ev.get("exchange_ts_ms"), "receive_ts_ms": ev.get("receive_ts_ms"),
        })
        if not res.get("applied"):
            return "SNAPSHOT_REJECTED"
        self._reset_path_state(st)
        # Drain buffered deltas in recorded order. Stop on a gap; a later snapshot resyncs.
        buffer = list(st["buffer"])
        st["buffer"].clear()
        gap_detected = False
        for bev in buffer:
            r = book.apply_delta(self._book_delta_payload(bev))
            if r.get("applied"):
                continue
            if r.get("reason") in ("STALE_DELTA", "DUPLICATE_OR_STALE"):
                continue
            if r.get("need_snapshot"):
                gap_detected = True
                break
        return "GAP_AFTER_SNAPSHOT" if gap_detected else "SNAPSHOT_APPLIED"

    # ------------------------------------------------------------- features
    def _feature_snapshot(self, sym: str, st: dict, ev: dict) -> dict | None:
        book: LocalOrderBook = st["book"]
        if not book.is_valid():
            return None
        ets = ev.get("exchange_ts_ms")
        if ets is None:
            return None
        ob = book.get_order_book(self.view_depth)
        mf = compute_book_features(ob["bids"], ob["asks"], obi_levels=5, deep_levels=min(20, self.view_depth))
        top = book.get_top_of_book()
        ofi_step = None
        if top is not None and st["prev_top"] is not None:
            ofi_step = ofi_from_top(st["prev_top"], top)
            if ofi_step is not None:
                st["ofi_cum"] += ofi_step
                st["ofi_steps"].append(ofi_step)
        if top is not None:
            st["prev_top"] = top
        st["update_ts"].append(int(ets))
        rate = update_rate(list(st["update_ts"]), int(ets), window_ms=1000)
        flow = st["trades"].snapshot(int(ets))
        feats = {
            "mode": REPLAY_MODE, "source": "replay", "symbol": sym,
            "ts_ms": int(ets), "receive_ts_ms": ev.get("receive_ts_ms"),
            "calc_version": MICRO_CALC_VERSION,
            "book_status": mf["book_status"],
            "best_bid": mf["best_bid"], "best_bid_qty": mf["best_bid_qty"],
            "best_ask": mf["best_ask"], "best_ask_qty": mf["best_ask_qty"],
            "mid": mf["mid"], "spread": mf["spread"], "spread_bps": mf["spread_bps"],
            "microprice": mf["microprice"],
            "obi_5": mf["obi_5"], "obi_20": mf["obi_20"],
            "weighted_imbalance_20": mf["weighted_imbalance_20"],
            "ofi_last": ofi_step,
            "ofi_window": sum(st["ofi_steps"]),
            "ofi_cumulative": st["ofi_cum"],
            "update_rate_per_sec": rate["update_rate_per_sec"],
            "buy_volume": flow["buy_volume"], "sell_volume": flow["sell_volume"],
            "trade_delta": flow["delta"], "cvd": flow["cvd"],
            "trade_count": flow["trade_count"],
            "trade_intensity_per_sec": flow["trade_intensity_per_sec"],
            "last_update_id": book.last_update_id,
        }
        return feats

    # ------------------------------------------------------------- run
    def run(self, *, start_ms: int | None = None, end_ms: int | None = None,
            symbols: Iterable[str] | None = None, event_types: Iterable[str] | None = None,
            events: Iterable[dict] | None = None,
            dataset_label: str = "recorded") -> dict:
        """Replay the dataset and return a deterministic summary.

        events: optional pre-loaded iterable (tests). Otherwise store.replay_dataset().
        speed: 0 = as fast as possible, 1 = original wall-clock speed, >1 = accelerated.
        """
        if events is None:
            if self.store is None:
                raise ValueError("ReplayEngine needs a store or an events iterable")
            events = self.store.replay_dataset(event_types=event_types, symbols=symbols,
                                               start_ms=start_ms, end_ms=end_ms)
        t0 = time.perf_counter()
        states: dict[str, dict] = {}
        digest = hashlib.sha256()
        by_type: dict[str, int] = {}
        by_symbol: dict[str, int] = {}
        events_replayed = 0
        invalid_events = 0
        out_of_order = 0
        missing_ts = 0
        book_resync_requests = 0
        book_sequence_gaps = 0
        book_gaps_total = 0
        invalid_details: list[dict] = []
        gap_details: list[dict] = []
        feature_count = 0
        feature_samples: deque[dict] = deque(maxlen=max(1, self.feature_sample_limit))
        prev_ts: int | None = None
        prev_rx: int | None = None
        first_ts = last_ts = None
        trade_gaps_prev = 0
        missing_symbol_data: set[str] = set()
        sample_interval = 0
        if self.feature_sample_limit > 0:
            sample_interval = 1

        for ev in events:
            if not isinstance(ev, dict):
                invalid_events += 1
                continue
            et = ev.get("event_type")
            sym = str(ev.get("symbol") or "").upper()
            if et not in VALID_EVENT_TYPES or not sym:
                invalid_events += 1
                if len(invalid_details) < 25:
                    invalid_details.append({"event_id": ev.get("event_id"), "reason": "UNKNOWN_EVENT",
                                            "event_type": et, "symbol": sym})
                continue
            ex_ts = ev.get("exchange_ts_ms")
            if not isinstance(ex_ts, (int, float)):
                missing_ts += 1
                if len(invalid_details) < 25:
                    invalid_details.append({"event_id": ev.get("event_id"), "reason": "MISSING_TIMESTAMP",
                                            "event_type": et, "symbol": sym})
                continue
            ex_ts = int(ex_ts)
            rx_ts = ev.get("receive_ts_ms")
            rx_ts = int(rx_ts) if isinstance(rx_ts, (int, float)) else None
            if prev_ts is not None and ex_ts < prev_ts:
                out_of_order += 1
            if prev_rx is not None and rx_ts is not None and rx_ts < prev_rx:
                out_of_order += 1
            prev_ts = ex_ts
            if rx_ts is not None:
                prev_rx = rx_ts

            # optional replay speed (wall clock pacing, never affects outputs)
            if self.speed > 0 and last_ts is not None and ex_ts > last_ts:
                wait_s = (ex_ts - last_ts) / 1000.0 / self.speed
                if wait_s > 0:
                    self._sleep(wait_s)

            st = states.get(sym)
            if st is None:
                st = self._new_symbol_state(sym)
                states[sym] = st
            book: LocalOrderBook = st["book"]
            changed = False
            p = ev.get("payload") or {}

            if et == "BOOK_SNAPSHOT":
                reason = self._apply_snapshot(sym, st, ev)
                if reason == "GAP_AFTER_SNAPSHOT":
                    book_resync_requests += 1
                    gap_details.append({"symbol": sym, "ts_ms": ex_ts, "reason": reason})
                changed = book.is_valid()
            elif et == "BOOK_DELTA":
                delta = self._book_delta_payload(ev)
                if book.status in ("EMPTY",) or (book.status == "SYNCING" and book.snapshot_update_id is None):
                    if len(st["buffer"]) < st["buffer"].maxlen:
                        st["buffer"].append(ev)
                    changed = False
                elif book.status == "INVALID":
                    # ignore until a snapshot arrives (buffering more deltas is not useful)
                    changed = False
                else:
                    r = book.apply_delta(delta)
                    if r.get("applied"):
                        changed = True
                    elif r.get("need_snapshot"):
                        book_resync_requests += 1
                        if r.get("reason") in ("SEQUENCE_GAP", "GAP_AFTER_SNAPSHOT", "MISSING_PREV_ID"):
                            book_sequence_gaps += 1
                            if len(gap_details) < 50:
                                gap_details.append({"symbol": sym, "ts_ms": ex_ts,
                                                    "reason": r.get("reason"),
                                                    "expected_prev": r.get("expected_prev"),
                                                    "got_prev": r.get("got_prev")})
                        self._reset_path_state(st)
            elif et == "TRADE":
                tr = {
                    "trade_id": p.get("trade_id", p.get("agg_trade_id")),
                    "agg_trade_id": p.get("agg_trade_id", p.get("trade_id")),
                    "first_trade_id": p.get("first_trade_id"), "last_trade_id": p.get("last_trade_id"),
                    "px": p.get("px"), "qty": p.get("qty"), "quote_qty": p.get("quote_qty"),
                    "aggressor": p.get("aggressor"), "buyer_maker": p.get("buyer_maker"),
                    "exchange_ts_ms": ex_ts, "receive_ts_ms": rx_ts,
                }
                res = st["trades"].add_trade(tr)
                changed = bool(res.get("added"))
            elif et == "MARK_PRICE":
                st["mark"] = {"mark_px": p.get("mark_px"), "index_px": p.get("index_px"),
                              "funding_rate": p.get("funding_rate"),
                              "next_funding_ts_ms": p.get("next_funding_ts_ms"),
                              "exchange_ts_ms": ex_ts}
            elif et == "BBO":
                st["bbo"] = {"bid_px": p.get("bid_px"), "bid_qty": p.get("bid_qty"),
                             "ask_px": p.get("ask_px"), "ask_qty": p.get("ask_qty"),
                             "exchange_ts_ms": ex_ts}

            events_replayed += 1
            by_type[et] = by_type.get(et, 0) + 1
            by_symbol[sym] = by_symbol.get(sym, 0) + 1
            first_ts = ex_ts if first_ts is None else min(first_ts, ex_ts)
            last_ts = ex_ts
            if changed:
                feats = self._feature_snapshot(sym, st, ev)
                if feats is not None:
                    feature_count += 1
                    st["last_features"] = feats
                    digest.update(_canon(feats).encode("utf-8"))
                    if self.feature_sample_limit > 0:
                        if events_replayed % sample_interval == 0:
                            feature_samples.append(feats)
                            if len(feature_samples) == feature_samples.maxlen:
                                # keep the buffer bounded but continue updating digest
                                pass

        # final books and final state digest
        final_books: dict[str, dict] = {}
        for sym, st in sorted(states.items()):
            book: LocalOrderBook = st["book"]
            ob = book.get_order_book(self.view_depth)
            final_books[sym] = {
                **book.get_book_status(),
                "bids": ob["bids"], "asks": ob["asks"],
                "mark": st["mark"],
                "trades_total": st["trades"].trade_count_total,
                "trade_sequence_gaps": st["trades"].sequence_gaps,
                "last_features": st["last_features"],
            }
            digest.update(_canon({"symbol": sym, "final_book": ob, "trades": st["trades"].snapshot(last_ts or 0)}).encode("utf-8"))
        for st in states.values():
            trade_gaps_prev += st["trades"].sequence_gaps
        expected_symbols = [s.upper() for s in symbols] if symbols else []
        for s in expected_symbols:
            if s not in states:
                missing_symbol_data.add(s)
        wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        last_feats_by_sym = {sym: st["last_features"] for sym, st in states.items() if st["last_features"]}
        return {
            "ok": True,
            "label": REPLAY_LABEL,
            "mode": REPLAY_MODE,
            "source": "replay",
            "note": "Replay data is historical/recorded data. It is not live market data.",
            "dataset_label": dataset_label,
            "events_replayed": events_replayed,
            "by_type": by_type,
            "by_symbol": by_symbol,
            "symbols_seen": sorted(states.keys()),
            "missing_symbol_data": sorted(missing_symbol_data),
            "first_ts_ms": first_ts, "last_ts_ms": last_ts,
            "replay_speed": self.speed,
            "wall_duration_ms": wall_ms,
            "feature_snapshots": feature_count,
            "feature_digest_sha256": digest.hexdigest(),
            "feature_sample_interval": sample_interval,
            "features_sample": list(feature_samples) if self.feature_sample_limit > 0 else [],
            "last_features_by_symbol": last_feats_by_sym,
            "final_books": final_books,
            "book_resync_requests": book_resync_requests,
            "book_sequence_gaps": book_sequence_gaps,
            "trade_sequence_gaps": trade_gaps_prev,
            "invalid_events": invalid_events,
            "out_of_order_events": out_of_order,
            "missing_timestamp_events": missing_ts,
            "invalid_event_details": invalid_details,
            "sequence_gap_details": gap_details,
        }


def replay_dataset(store: Any, **kwargs: Any) -> dict:
    """Module-level convenience wrapper around ReplayEngine(store).run()."""
    engine_keys = {"speed", "book_max_levels", "view_depth", "windows_ms",
                   "delta_buffer_max", "feature_sample_limit", "sleep_fn"}
    engine_kwargs = {k: kwargs.pop(k) for k in list(kwargs) if k in engine_keys}
    return ReplayEngine(store, **engine_kwargs).run(**kwargs)
