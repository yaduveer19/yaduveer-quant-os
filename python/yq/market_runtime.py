"""Market data runtime: WebSocket connector -> bounded queue -> L2 book + trade
window + microstructure -> Parquet/DuckDB store + Data Quality monitor.

The runtime is independent of strategy/risk code. It never places orders and
only consumes official public market data. Downstream agents read its state via
symbol_snapshot()/enrich_snapshot(); they trust it only when the DQ status is
HEALTHY.
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from typing import Any, Callable

from .clock import ClockSync
from .core import log, make_event, now_ms
from .dataquality import DataQualityMonitor
from .exchange import MarketDataClient
from .microstructure import (CALC_VERSION as MICRO_CALC_VERSION, compute_book_features, depth_changes,
                             ofi_from_top, update_rate)
from .orderbook import LocalOrderBook
from .reliability import (ClockJumpDetector, EventLedger, build_reliability_report,
                          resource_snapshot)
from .storage import MarketDataStore
from .tradeflow import TradeWindow
from .ws_connector import BinanceFuturesWSConnector

EVENT_KIND = {
    "BOOK_DELTA": "depth", "BOOK_SNAPSHOT": "depth", "TRADE": "trades",
    "MARK_PRICE": "mark_price", "BBO": "book_ticker",
}
DEFAULT_WINDOWS_MS = (1000, 5000, 60000)


def _empty_features() -> dict:
    return compute_book_features([], [])


class MarketDataRuntime:
    def __init__(self, cfg: dict, *, store: MarketDataStore | None = None,
                 dq: DataQualityMonitor | None = None, client: MarketDataClient | None = None,
                 connector: BinanceFuturesWSConnector | None = None,
                 connect_factory: Callable[..., Any] | None = None,
                 snapshot_provider: Callable[[str], dict | None] | None = None,
                 start_connector: bool = True,
                 store_root: str | None = None,
                 clock: Callable[[], int] | None = None,
                 clock_sync_provider: Callable[[], int | None] | None = None) -> None:
        self.cfg = cfg or {}
        scfg = dict(self.cfg.get("stream") or {})
        self.stream_cfg = scfg
        self.enabled = bool(scfg.get("enabled", False))
        self.clock = clock or now_ms
        max_symbols = max(1, int(scfg.get("max_symbols", 6) or 6))
        raw_symbols = scfg.get("symbols") or (self.cfg.get("market") or {}).get("watchlist") or []
        self.symbols = [str(s).upper() for s in raw_symbols][:max_symbols]
        self.venue = str(scfg.get("venue") or "BINANCE")
        self.market_type = str(scfg.get("market_type") or "PERP_USDT")
        self._view_depth = max(1, int(scfg.get("book_view_depth", 20)))
        self._book_max_levels = max(10, int(scfg.get("book_max_levels", 2000)))
        resync_cfg = scfg.get("resync") or {}
        self._delta_buffer_max = max(10, int(resync_cfg.get("delta_buffer_max", 5000)))
        self._resync_min_interval_ms = max(0, int(resync_cfg.get("min_interval_ms", 1500)))
        self._queue_max = max(10, int(scfg.get("queue_maxsize", 20000)))

        self._latency_min_samples = max(1, int(scfg.get("latency_min_samples", 100)))
        self.dq = dq or DataQualityMonitor(
            self.symbols, stale_ms=scfg.get("stale_ms"),
            flag_ttl_ms=int(scfg.get("flag_ttl_ms", 15000)), clock=self.clock,
            latency_min_samples=self._latency_min_samples,
        )
        store_cfg = dict(scfg.get("storage") or {})
        self.storage_enabled = bool(store_cfg.get("enabled", True))
        self._owns_store = False
        if store is not None:
            self.store = store
        elif self.storage_enabled:
            self.store = MarketDataStore(root=store_root, cfg=store_cfg, clock=self.clock,
                                         on_incident=self._on_storage_incident,
                                         on_write=self._on_storage_write)
            self._owns_store = True
        else:
            self.store = None
        self.client = client or MarketDataClient()
        self._snapshot_provider = snapshot_provider or self._default_snapshot_provider
        self._start_connector = bool(start_connector)
        stream_for_connector = dict(self.cfg)
        stream_for_connector.setdefault("stream", {})
        stream_for_connector["stream"] = {**scfg, "symbols": self.symbols, "max_symbols": max_symbols}
        self.connector = connector or BinanceFuturesWSConnector(
            stream_for_connector, on_event=self._on_connector_event, on_raw=self._on_connector_raw,
            on_state=self._on_connector_state, on_error=self._on_connector_error,
            connect_factory=connect_factory, clock=self.clock,
        )
        # Clock offset sync uses the official /fapi/v1/time endpoint. Only enable it
        # for the real runtime (not for unit tests with mocked connectors/providers).
        clock_cfg = scfg.get("clock_sync") or {}
        auto_clock = (connector is None and connect_factory is None
                      and snapshot_provider is None and start_connector)
        provider = clock_sync_provider
        if provider is None and (clock_sync_provider is not None or auto_clock):
            provider = getattr(self.client, "binance_server_time", None)
        self.clock_sync = ClockSync(
            provider, samples=int(clock_cfg.get("samples", 5)),
            spacing_s=float(clock_cfg.get("spacing_ms", 80)) / 1000.0,
            interval_s=float(clock_cfg.get("interval_sec", 300)), clock=self.clock,
        )
        self._clock_sync_enabled = bool(clock_cfg.get("enabled", True)) and provider is not None
        self._conn_prev_state: dict[str, str] = {}

        # Phase 5: explicit event accounting + rate sampling + clock-jump detection.
        self.ledger = EventLedger(clock=self.clock)
        self.jump_detector = ClockJumpDetector(
            jump_ms=float((scfg.get("reliability") or {}).get("clock_jump_ms", 250.0)), clock=self.clock)
        self._reliability_thresholds = dict(scfg.get("reliability") or {})
        self._rate_sample: dict[str, Any] = {"ts_ms": None, "messages": 0, "events": 0,
                                              "messages_per_sec": None, "events_per_sec": None}
        self._last_reliability: dict | None = None
        self._reliability_built_at_ms = 0

        self.dq.note_connection("DISCONNECTED", detail="runtime not started")
        self._lock = threading.RLock()
        self._state: dict[str, dict] = {sym: self._new_symbol_state(sym) for sym in self.symbols}
        self._dropped_queue = 0
        self._last_storage_dropped = 0
        self._last_storage_error: str | None = None
        self._last_low_disk_warn_ms = 0
        self._running = False
        self._started = False
        self._stopping = False
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._event_queue: asyncio.Queue | None = None
        self._stop_async: asyncio.Event | None = None
        self._async_tasks: list[asyncio.Task] = []
        self._connector_running = False

    # ------------------------------------------------------------- state setup
    def _new_symbol_state(self, sym: str) -> dict:
        return {
            "book": LocalOrderBook(sym, venue=self.venue, market_type=self.market_type,
                                   max_levels=self._book_max_levels),
            "trades": TradeWindow(windows_ms=DEFAULT_WINDOWS_MS, max_trades=5000),
            "features": _empty_features(),
            "flow": None,
            "mark": None,
            "bbo": None,
            "book_buffer": deque(maxlen=self._delta_buffer_max),
            "snapshot_inflight": False,
            "snapshot_requested_mono_ms": 0.0,
            "prev_top": None,
            "prev_levels": None,
            "ofi_steps": deque(maxlen=50),
            "ofi_cum": 0.0,
            "update_ts": deque(maxlen=2000),
            "last_event_ts_ms": None,
            "last_receive_ts_ms": None,
            "last_depth_reason": None,
            "event_counts": {},
        }

    def _default_snapshot_provider(self, symbol: str) -> dict | None:
        limit = int(self.stream_cfg.get("book_snapshot_limit", 1000))
        return self.client.binance_depth_snapshot(symbol, limit=limit)

    # ------------------------------------------------------------- lifecycle
    def start(self) -> "MarketDataRuntime":
        with self._lock:
            if self._running:
                return self
            self._stopping = False
            self._started = True
            self._running = True
        self._thread = threading.Thread(target=self._thread_main, name="yq-market-runtime", daemon=True)
        self._thread.start()
        return self

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._main())
        except Exception as exc:  # never crash the desktop app
            log(f"market runtime loop failed: {exc}")
            self.dq.record_incident("RUNTIME_ERROR", detail=f"{type(exc).__name__}: {exc}"[:240])
        finally:
            with self._lock:
                self._running = False
                self._connector_running = False
            self.dq.set_running(False)
            self.dq.note_connection("STOPPED", detail="runtime thread ended")

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._event_queue = asyncio.Queue(maxsize=self._queue_max)
        self._stop_async = asyncio.Event()
        self.dq.set_running(True)
        self.dq.note_connection("CONNECTING", detail="runtime starting")
        tasks: list[asyncio.Task] = []
        if self._start_connector:
            self._connector_running = True
            tasks.append(asyncio.create_task(self.connector.run(), name="yq-ws-connector"))
        tasks.append(asyncio.create_task(self._processor_loop(), name="yq-event-processor"))
        tasks.append(asyncio.create_task(self._watchdog_loop(), name="yq-dq-watchdog"))
        tasks.append(asyncio.create_task(self._clock_sync_loop(), name="yq-clock-sync"))
        try:
            await self._stop_async.wait()
        finally:
            # short drain so queued events are processed on graceful shutdown
            deadline = time.monotonic() + 2.0
            q = self._event_queue
            while q is not None and not q.empty() and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            await asyncio.sleep(0.05)
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._connector_running = False
            self.dq.set_running(False)
            self.dq.note_connection("STOPPED", detail="runtime stopped")

    def stop(self, timeout: float = 10.0) -> None:
        with self._lock:
            if not self._started:
                if self._owns_store and self.store is not None:
                    self.store.stop()
                return
            self._stopping = True
        try:
            self.connector.request_stop()
        except Exception:
            pass
        loop, ev = self._loop, self._stop_async
        if loop is not None and ev is not None:
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        if self.store is not None:
            if self._owns_store:
                self.store.stop(timeout=5.0)
            else:
                try:
                    self.store.flush(timeout=5.0)
                except Exception:
                    pass
        with self._lock:
            self._running = False
            self._connector_running = False

    def shutdown(self) -> None:
        self.stop()

    # ------------------------------------------------------------- callbacks (loop thread)
    def _on_connector_event(self, event: dict) -> None:
        self.ledger.received(1, event_type=(event or {}).get("event_type"),
                             symbol=(event or {}).get("symbol"))
        self._enqueue_event(event)

    def _on_connector_raw(self, record: dict) -> None:
        if self.store is not None and self.store.raw_enabled:
            self.store.write_raw(record)
        if not record.get("parsed"):
            self.dq.note_malformed(record.get("symbol"), str(record.get("error") or "malformed message"))

    def _on_connector_state(self, status: dict) -> None:
        self._apply_connector_status(status)

    def _apply_connector_status(self, status: dict) -> None:
        if not isinstance(status, dict):
            return
        for name, c in (status.get("connections") or {}).items():
            self.dq.note_connection_instance(
                name, c.get("state"), messages=c.get("messages"), errors=c.get("errors"),
                reconnects=c.get("reconnects"), stream_count=c.get("stream_count"),
                last_message_ts_ms=c.get("last_message_ts_ms"), last_error=c.get("last_error"),
                attempts=c.get("attempts"), subscriptions_restored=c.get("subscriptions_restored"),
                last_backoff_ms=c.get("last_backoff_ms"),
            )
        self._handle_connection_transitions(status.get("connections") or {})
        cstate = status.get("state")
        mapped = {"CONNECTED": "CONNECTED", "CONNECTING": "CONNECTING",
                  "RECONNECTING": "DISCONNECTED", "DISCONNECTED": "DISCONNECTED",
                  "STOPPED": "STOPPED"}.get(cstate, "CONNECTING")
        self.dq.note_connection(mapped, detail=cstate)

    def _handle_connection_transitions(self, connections: dict) -> None:
        """Invalidate the L2 book on depth-route loss/reconnect; never trust the old book.

        The public route carries depth@100ms. On disconnect the book is marked INVALID
        and buffered deltas are cleared. On reconnect it stays INVALID and a fresh REST
        snapshot is requested; VALID is published only after the bridge delta syncs it.
        """
        events: list[str] = []
        for name, c in connections.items():
            new = str(c.get("state") or "")
            prev = self._conn_prev_state.get(name)
            if prev == new:
                continue
            self._conn_prev_state[name] = new
            if name != "public":
                continue
            if new in ("DISCONNECTED", "RECONNECTING") and prev == "CONNECTED":
                events.append("disconnect")
            elif new == "CONNECTED" and prev in ("DISCONNECTED", "RECONNECTING"):
                events.append("reconnect")
        if not events:
            return
        with self._lock:
            for sym in self.symbols:
                st = self._state.get(sym)
                if st is None:
                    continue
                book: LocalOrderBook = st["book"]
                if book.last_update_id is None and book.status == "EMPTY":
                    continue
                if "disconnect" in events:
                    if book.status != "INVALID":
                        book.mark_invalid("WS_DISCONNECT")
                    self.dq.note_book(sym, "INVALID", "WS_DISCONNECT")
                    st["last_depth_reason"] = "WS_DISCONNECT"
                    self._reset_path_state(st)
                    st["book_buffer"].clear()
                    st["update_ts"].clear()
                if "reconnect" in events:
                    if book.status != "INVALID":
                        book.mark_invalid("WS_RECONNECT")
                    self.dq.note_book(sym, "INVALID", "WS_RECONNECT")
                    st["last_depth_reason"] = "WS_RECONNECT"
                    self._reset_path_state(st)
                    st["book_buffer"].clear()
                    st["update_ts"].clear()
                    st["snapshot_inflight"] = False
                    st["snapshot_requested_mono_ms"] = 0.0
                    self._request_snapshot(sym, st)

    def _on_connector_error(self, kind: str, detail: Any) -> None:
        self.dq.record_incident(kind, symbol=None, detail=detail)

    def _on_storage_incident(self, kind: str, detail: Any) -> None:
        self.dq.record_incident(f"STORAGE_{kind}", detail=detail)

    def _on_storage_write(self, res: dict) -> None:
        if not isinstance(res, dict):
            return
        if res.get("ok"):
            # Persisted is only counted after storage finalized the Parquet file(s).
            n = int(res.get("events_written") or 0)
            if n:
                self.ledger.persisted(n)
            self.dq.note_storage_write(res.get("duration_ms"), res.get("event_to_write_ms"))
        else:
            lost = int(res.get("events_written") or 0)
            self.ledger.dropped("STORAGE_WRITE_FAILURE", max(1, lost),
                                detail=str(res.get("error") or "write failed")[:200])
            self.dq.note_storage(False, str(res.get("error") or "write failed"))

    async def _clock_sync_loop(self) -> None:
        if not self._clock_sync_enabled:
            return
        loop = asyncio.get_running_loop()
        while True:
            try:
                est = await loop.run_in_executor(None, self.clock_sync.sync)
                jump = self.jump_detector.observe(est.get("offset_ms"))
                if jump is not None:
                    self.dq.record_incident("CLOCK_JUMP", detail=jump)
                    self.ledger.rejected("CLOCK_JUMP", 0, detail=jump)
                with self._lock:
                    self.dq.set_clock_sync(est)
                if not est.get("ok"):
                    self.dq.record_incident("CLOCK_SYNC_FAILED", detail=est.get("error"))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.dq.record_incident("CLOCK_SYNC_FAILED", detail=f"{type(exc).__name__}: {exc}"[:200])
            await asyncio.sleep(self.clock_sync.interval_s)

    # ------------------------------------------------------------- queue
    def _enqueue_event(self, event: dict) -> bool:
        q = self._event_queue
        if q is None:
            return False
        ev = event if isinstance(event, dict) else {}
        try:
            q.put_nowait(event)
            self.ledger.queued(1, event_type=ev.get("event_type"), symbol=ev.get("symbol"))
            return True
        except asyncio.QueueFull:
            self._dropped_queue += 1
            self.ledger.dropped("QUEUE_OVERFLOW", 1, event_type=ev.get("event_type"),
                                symbol=ev.get("symbol"), detail={"queue_maxsize": self._queue_max})
            self.dq.note_overflow(ev.get("symbol"), 1)
            return False

    def submit_event(self, event: dict) -> bool:
        """Thread-safe injection of one normalized event (tests / replay harness)."""
        loop = self._loop
        if loop is not None and self._running:
            try:
                loop.call_soon_threadsafe(self._enqueue_event, event)
                return True
            except RuntimeError:
                return False
        return False

    def submit_raw_frame(self, connection_name: str, raw_text: str | bytes,
                         receive_ts_ms: int | None = None) -> None:
        """Feed one raw WS frame through the connector parser callbacks."""
        self.connector.ingest_raw_frame(connection_name, raw_text, receive_ts_ms)

    def wait_until(self, predicate: Callable[[], bool], timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return bool(predicate())

    def wait_idle(self, timeout: float = 3.0) -> bool:
        def idle() -> bool:
            q = self._event_queue
            return q is None or q.empty()
        ok = self.wait_until(idle, timeout=timeout)
        time.sleep(0.03)
        return ok

    # ------------------------------------------------------------- processing
    async def _processor_loop(self) -> None:
        q = self._event_queue
        assert q is not None
        while True:
            ev = await q.get()
            batch = [ev]
            while len(batch) < 200:
                try:
                    batch.append(q.get_nowait())
                except asyncio.QueueEmpty:
                    break
            for item in batch:
                try:
                    self._process_event(item)
                except Exception as exc:
                    self.dq.record_incident("PROCESSOR_ERROR", symbol=item.get("symbol") if isinstance(item, dict) else None,
                                            detail=f"{type(exc).__name__}: {exc}"[:240])
            await asyncio.sleep(0)

    def _process_event(self, ev: dict) -> None:
        """Process one event and stamp local timing stages, then enqueue for storage.

        Timestamps kept separate: exchange_ts_ms, receive_ts_ms (wall),
        receive_mono_ns, processing_start_mono_ns, processing_done_mono_ns;
        storage adds storage_write_ts_ms when the Parquet file is finalized.
        """
        if not isinstance(ev, dict):
            return
        t_start = time.monotonic_ns()
        ev["processing_start_mono_ns"] = t_start
        try:
            with self._lock:
                self._process_event_inner(ev)
        finally:
            t_done = time.monotonic_ns()
            ev["processing_done_mono_ns"] = t_done
            rx_mono = ev.get("receive_mono_ns")
            queue_ms = max(0.0, (t_start - int(rx_mono)) / 1_000_000.0) \
                if isinstance(rx_mono, (int, float)) else None
            proc_ms = max(0.0, (t_done - t_start) / 1_000_000.0)
            self.dq.note_processing(proc_ms, queue_ms)
            self.ledger.processed(1, event_type=ev.get("event_type"), symbol=ev.get("symbol"))
            if self.store is not None:
                try:
                    self.store.write_event(ev)
                except Exception as exc:
                    self.dq.record_incident("STORAGE_ENQUEUE_FAILED", symbol=ev.get("symbol"),
                                            detail=f"{type(exc).__name__}: {exc}"[:240])

    def _process_event_inner(self, ev: dict) -> None:
        sym = str(ev.get("symbol") or "").upper()
        st = self._state.get(sym)
        if st is None:
            return
        et = ev.get("event_type")
        p = ev.get("payload") or {}
        now_rx = self.clock()
        st["event_counts"][et] = st["event_counts"].get(et, 0) + 1
        if ev.get("exchange_ts_ms") is not None:
            st["last_event_ts_ms"] = int(ev["exchange_ts_ms"])
        if ev.get("receive_ts_ms") is not None:
            st["last_receive_ts_ms"] = int(ev["receive_ts_ms"])
        else:
            st["last_receive_ts_ms"] = now_rx

        kind = EVENT_KIND.get(et)
        if kind:
            self.dq.note_event(sym, kind, exchange_ts_ms=ev.get("exchange_ts_ms"),
                               receive_ts_ms=ev.get("receive_ts_ms"), now_ms=now_rx)

        book: LocalOrderBook = st["book"]
        if et == "BOOK_DELTA":
            delta = {
                "first_update_id": p.get("first_update_id"), "last_update_id": p.get("last_update_id"),
                "prev_update_id": p.get("prev_update_id"), "bids": p.get("bids"), "asks": p.get("asks"),
                "event_ts_ms": ev.get("exchange_ts_ms"), "receive_ts_ms": ev.get("receive_ts_ms"),
            }
            if book.status == "EMPTY" or (book.status == "SYNCING" and book.snapshot_update_id is None) \
                    or book.status == "INVALID":
                if len(st["book_buffer"]) < st["book_buffer"].maxlen:
                    st["book_buffer"].append(ev)
                else:
                    self.dq.note_overflow(sym, 1)
                self._request_snapshot(sym, st)
                return
            res = book.apply_delta(delta)
            if res.get("applied"):
                st["last_depth_reason"] = res["reason"]
                if res["reason"] == "BRIDGED_SNAPSHOT":
                    self._reset_path_state(st)
                    self.dq.note_book(sym, "VALID", res["reason"])
                if book.status == "VALID":
                    self._update_features(sym, st, ev.get("exchange_ts_ms"))
            elif res.get("need_snapshot"):
                reason = res.get("reason")
                if reason in ("SEQUENCE_GAP", "GAP_AFTER_SNAPSHOT", "MISSING_PREV_ID"):
                    self.dq.note_gap(sym, res.get("expected_prev", book.last_update_id),
                                     res.get("got_prev", res.get("got_first")), detail=reason)
                    st["update_ts"].clear()
                self.dq.note_book(sym, "INVALID", reason)
                st["last_depth_reason"] = reason
                self._reset_path_state(st)
                st["book_buffer"].clear()
                self._request_snapshot(sym, st)
            elif res.get("reason") == "DUPLICATE_OR_STALE":
                self.dq.note_duplicate(sym, "depth")
        elif et == "TRADE":
            tr = {
                "trade_id": p.get("trade_id", p.get("agg_trade_id")),
                "agg_trade_id": p.get("agg_trade_id", p.get("trade_id")),
                "first_trade_id": p.get("first_trade_id"), "last_trade_id": p.get("last_trade_id"),
                "px": p.get("px"), "qty": p.get("qty"), "quote_qty": p.get("quote_qty"),
                "aggressor": p.get("aggressor"), "buyer_maker": p.get("buyer_maker"),
                "exchange_ts_ms": ev.get("exchange_ts_ms"), "receive_ts_ms": ev.get("receive_ts_ms"),
            }
            add = st["trades"].add_trade(tr)
            if add.get("duplicate"):
                self.dq.note_duplicate(sym, "trades")
            elif add.get("added") and book.status == "VALID":
                self._update_features(sym, st, ev.get("exchange_ts_ms"))
        elif et == "MARK_PRICE":
            st["mark"] = {
                "mark_px": p.get("mark_px"), "index_px": p.get("index_px"),
                "funding_rate": p.get("funding_rate"),
                "next_funding_ts_ms": p.get("next_funding_ts_ms"),
                "mark_avg_px": p.get("mark_avg_px"),
                "exchange_ts_ms": ev.get("exchange_ts_ms"), "receive_ts_ms": ev.get("receive_ts_ms"),
            }
        elif et == "BBO":
            st["bbo"] = {
                "bid_px": p.get("bid_px"), "bid_qty": p.get("bid_qty"),
                "ask_px": p.get("ask_px"), "ask_qty": p.get("ask_qty"),
                "update_id": p.get("update_id"),
                "exchange_ts_ms": ev.get("exchange_ts_ms"), "receive_ts_ms": ev.get("receive_ts_ms"),
            }

    def _reset_path_state(self, st: dict) -> None:
        st["prev_top"] = None
        st["prev_levels"] = None
        st["ofi_steps"].clear()
        st["ofi_cum"] = 0.0

    def _update_features(self, sym: str, st: dict, event_ts_ms: int | None) -> None:
        book: LocalOrderBook = st["book"]
        if not book.is_valid() or event_ts_ms is None:
            return
        ets = int(event_ts_ms)
        ob = book.get_order_book(self._view_depth)
        mf = compute_book_features(ob["bids"], ob["asks"], obi_levels=5,
                                   deep_levels=min(20, self._view_depth))
        top = book.get_top_of_book()
        ofi_step = None
        if top is not None and st["prev_top"] is not None:
            ofi_step = ofi_from_top(st["prev_top"], top)
            if ofi_step is not None:
                st["ofi_cum"] += ofi_step
                st["ofi_steps"].append(ofi_step)
        dc = None
        if st["prev_levels"] is not None and top is not None:
            dc = depth_changes(st["prev_levels"][0], st["prev_levels"][1], ob["bids"], ob["asks"],
                               levels_n=min(20, self._view_depth))
        if top is not None:
            st["prev_top"] = top
        st["prev_levels"] = (ob["bids"], ob["asks"])
        st["update_ts"].append(ets)
        while st["update_ts"] and st["update_ts"][0] < ets - 10_000:
            st["update_ts"].popleft()
        rate = update_rate(list(st["update_ts"]), ets, window_ms=1000)
        flow = st["trades"].snapshot(ets)
        st["flow"] = flow
        st["features"] = {
            **mf,
            "ofi_last": ofi_step,
            "ofi_steps_20": round(sum(list(st["ofi_steps"])[-20:]), 8),
            "ofi_cumulative": round(st["ofi_cum"], 8),
            "depth_changes": dc,
            "update_rate": rate,
            "flow": flow,
            "provenance": {
                "source": "ws_native", "venue": self.venue, "symbol": sym,
                "event_ts_ms": st["last_event_ts_ms"], "receive_ts_ms": st["last_receive_ts_ms"],
                "feature_ts_ms": ets, "book_status": book.status,
                "calc_version": MICRO_CALC_VERSION,
            },
        }

    # ------------------------------------------------------------- snapshot resync
    def _request_snapshot(self, sym: str, st: dict) -> None:
        if st["snapshot_inflight"]:
            return
        now_mono = time.monotonic() * 1000.0
        if now_mono - st["snapshot_requested_mono_ms"] < self._resync_min_interval_ms:
            return
        loop = self._loop
        if loop is None:
            return
        st["snapshot_inflight"] = True
        st["snapshot_requested_mono_ms"] = now_mono
        try:
            task = loop.create_task(self._fetch_and_apply_snapshot(sym, st))
        except RuntimeError:
            st["snapshot_inflight"] = False
            return
        self._async_tasks = [t for t in self._async_tasks if not t.done()]
        self._async_tasks.append(task)

    async def _fetch_and_apply_snapshot(self, sym: str, st: dict) -> None:
        loop = asyncio.get_running_loop()
        try:
            snap = await loop.run_in_executor(None, self._snapshot_provider, sym)
        except Exception as exc:
            with self._lock:
                st["snapshot_inflight"] = False
                self.dq.record_incident("SNAPSHOT_FETCH_FAILED", symbol=sym,
                                        detail=f"{type(exc).__name__}: {exc}"[:200])
            return
        with self._lock:
            st["snapshot_inflight"] = False
            if not isinstance(snap, dict):
                self.dq.record_incident("SNAPSHOT_FETCH_FAILED", symbol=sym, detail="empty snapshot")
                return
            try:
                self._apply_snapshot_and_buffer(sym, st, snap)
            except Exception as exc:
                st["snapshot_inflight"] = False
                self.dq.record_incident("SNAPSHOT_APPLY_FAILED", symbol=sym,
                                        detail=f"{type(exc).__name__}: {exc}"[:200])

    def _apply_snapshot_and_buffer(self, sym: str, st: dict, snap: dict) -> None:
        book: LocalOrderBook = st["book"]
        res = book.apply_snapshot({
            "last_update_id": snap.get("last_update_id", snap.get("lastUpdateId")),
            "bids": snap.get("bids") or [], "asks": snap.get("asks") or [],
            "event_ts_ms": snap.get("event_ts_ms", snap.get("E")),
            "receive_ts_ms": snap.get("receive_ts_ms") or self.clock(),
            "time_ms": snap.get("time_ms") or snap.get("E"),
        })
        st["last_depth_reason"] = res.get("reason")
        if not res.get("applied"):
            self.dq.note_book(sym, "INVALID", res.get("reason"))
            return
        # Persist the snapshot as a normalized event so recorded data can be replayed
        # into the same L2 book deterministically (recorded deltas buffer/sync around it).
        if self.store is not None:
            try:
                snap_ts = snap.get("event_ts_ms") or snap.get("receive_ts_ms") or self.clock()
                bids = [[str(p), str(q)] for p, q in (snap.get("bids") or [])]
                asks = [[str(p), str(q)] for p, q in (snap.get("asks") or [])]
                self.store.write_event(make_event(
                    "BOOK_SNAPSHOT", self.venue, self.market_type, sym,
                    {"last_update_id": snap.get("last_update_id", snap.get("lastUpdateId")),
                     "bids": bids, "asks": asks, "depth": len(bids), "source": "rest_depth_snapshot"},
                    stream="rest_snapshot", source="rest_snapshot",
                    exchange_ts_ms=int(snap_ts), sequence_id=snap.get("last_update_id", snap.get("lastUpdateId")),
                    receive_ts_ms=snap.get("receive_ts_ms") or self.clock(),
                    receive_mono_ns=time.monotonic_ns(),
                ))
            except Exception as exc:
                self.dq.record_incident("STORAGE_SNAPSHOT_WRITE_FAILED", symbol=sym,
                                        detail=f"{type(exc).__name__}: {exc}"[:200])
        self._reset_path_state(st)
        st["update_ts"].clear()
        buffer = list(st["book_buffer"])
        st["book_buffer"].clear()
        for bev in buffer:
            p = bev.get("payload") or {}
            r = book.apply_delta({
                "first_update_id": p.get("first_update_id"), "last_update_id": p.get("last_update_id"),
                "prev_update_id": p.get("prev_update_id"), "bids": p.get("bids"), "asks": p.get("asks"),
                "event_ts_ms": bev.get("exchange_ts_ms"), "receive_ts_ms": bev.get("receive_ts_ms"),
            })
            if r.get("applied"):
                continue
            if r.get("reason") in ("STALE_DELTA", "DUPLICATE_OR_STALE"):
                continue
            if r.get("need_snapshot"):
                reason = r.get("reason")
                if reason in ("SEQUENCE_GAP", "GAP_AFTER_SNAPSHOT", "MISSING_PREV_ID"):
                    self.dq.note_gap(sym, r.get("expected_prev", book.snapshot_update_id),
                                     r.get("got_prev", r.get("got_first")), detail=reason)
                self.dq.note_book(sym, "INVALID", reason)
                st["last_depth_reason"] = reason
                self._reset_path_state(st)
                st["book_buffer"].clear()
                self._request_snapshot(sym, st)
                return
        if book.status == "VALID":
            self.dq.note_book(sym, "VALID", "SNAPSHOT_RESYNCED")
            self._update_features(sym, st, book.last_event_ts_ms or self.clock())
        else:
            self.dq.note_book(sym, "SYNCING", "WAITING_BRIDGE_DELTA")

    # ------------------------------------------------------------- watchdog
    async def _watchdog_loop(self) -> None:
        while True:
            try:
                self._sync_storage_health()
                self._sync_dq_connection()
            except Exception as exc:
                self.dq.record_incident("WATCHDOG_ERROR", detail=f"{type(exc).__name__}: {exc}"[:200])
            await asyncio.sleep(1.0)

    def _sync_storage_health(self) -> None:
        if self.store is None:
            return
        status = self.store.get_storage_status()
        dropped = int(status.get("dropped_events") or 0)
        if dropped > self._last_storage_dropped:
            self.dq.note_overflow(None, dropped - self._last_storage_dropped)
            self._last_storage_dropped = dropped
        err = (status.get("writer") or {}).get("last_error")
        if err and err != self._last_storage_error and (status.get("writer") or {}).get("consecutive_errors", 0) > 0:
            self.dq.note_storage(False, err)
            self._last_storage_error = err
        if status.get("status") == "LOW_DISK":
            now = self.clock()
            if now - self._last_low_disk_warn_ms > 60_000:
                self._last_low_disk_warn_ms = now
                self.dq.record_incident("STORAGE_LOW_DISK", detail=status.get("disk"))

    def _sync_dq_connection(self) -> None:
        if not self._start_connector:
            return
        cstatus = self.connector.status()
        # Applies per-connection state and reconnect book invalidation even if the
        # connector did not deliver a state callback (e.g. stub connectors/tests).
        self._apply_connector_status(cstatus)

    # ------------------------------------------------------------- read API
    def _flow_window(self, flow: dict | None) -> dict:
        if not flow:
            return {}
        wins = flow.get("windows") or {}
        return wins.get("60000") or (wins[max(wins.keys(), key=int)] if wins else {})

    def _symbol_summary_locked(self, sym: str, now: int, storage_status: dict | None = None) -> dict:
        st = self._state[sym]
        dq_s = self.dq.symbol_status(sym, now)
        book: LocalOrderBook = st["book"]
        ob = book.get_order_book(1)
        feats = st["features"] or {}
        flow = st["flow"] or st["trades"].snapshot(st["last_event_ts_ms"] or now)
        win = self._flow_window(flow)
        best_bid = ob["bids"][0] if ob.get("bids") else None
        best_ask = ob["asks"][0] if ob.get("asks") else None
        storage_dropped = 0
        if storage_status is None and self.store is not None:
            try:
                storage_status = self.store.get_storage_status()
            except Exception:
                storage_status = None
        if storage_status is not None:
            storage_dropped = int(storage_status.get("dropped_events") or 0)
        return {
            "symbol": sym, "venue": self.venue, "market_type": self.market_type,
            "feed_status": dq_s["status"], "reasons": dq_s["reasons"], "flags": dq_s["flags"],
            "book_status": dq_s["book_status"], "book_reason": st["last_depth_reason"],
            "best_bid": best_bid[0] if best_bid else None,
            "best_bid_qty": best_bid[1] if best_bid else None,
            "best_ask": best_ask[0] if best_ask else None,
            "best_ask_qty": best_ask[1] if best_ask else None,
            "mid": ob.get("mid"), "spread": ob.get("spread"), "spread_bps": ob.get("spread_bps"),
            "microprice": feats.get("microprice"), "microprice_dev_bps": feats.get("microprice_dev_bps"),
            "obi_5": feats.get("obi_5"), "obi_20": feats.get("obi_20"),
            "weighted_imbalance_20": feats.get("weighted_imbalance_20"),
            "ofi_last": feats.get("ofi_last"), "ofi_cumulative": feats.get("ofi_cumulative"),
            "update_rate_per_sec": (feats.get("update_rate") or {}).get("update_rate_per_sec"),
            "buy_volume": win.get("buy_volume"), "sell_volume": win.get("sell_volume"),
            "trade_delta": win.get("delta"), "cvd": flow.get("cvd"),
            "trade_count": win.get("trade_count"),
            "trade_intensity_per_sec": win.get("trade_intensity_per_sec"),
            "window_ms": win.get("window_ms"),
            "last_event_ts_ms": dq_s.get("last_event_ts_ms"),
            "last_receive_ts_ms": dq_s.get("last_receive_ts_ms"),
            "feed_age_ms": dq_s.get("feed_age_ms"),
            "depth_age_ms": dq_s.get("depth_age_ms"),
            "trades_age_ms": dq_s.get("trades_age_ms"),
            "last_update_id": book.last_update_id,
            "levels_bid": len(book.bids), "levels_ask": len(book.asks),
            "dropped_events": int(dq_s.get("counts", {}).get("dropped_events", 0)) + int(storage_dropped),
            "sequence_gaps": dq_s.get("counts", {}).get("sequence_gaps", 0),
            "book_resyncs": dq_s.get("counts", {}).get("book_resyncs", 0),
            "mark_px": (st["mark"] or {}).get("mark_px"),
            "funding_rate": (st["mark"] or {}).get("funding_rate"),
            "events": st["event_counts"].get("BOOK_DELTA", 0) + st["event_counts"].get("TRADE", 0),
            "book_sync_status": book.get_book_status()["status"],
            "checked_at_ms": now,
        }

    def symbol_snapshot(self, symbol: str) -> dict:
        """Full live-stream snapshot for one symbol (for terminal UI / agents)."""
        sym = symbol.upper()
        now = self.clock()
        with self._lock:
            if sym not in self._state:
                dq_s = self.dq.symbol_status(sym, now)
                return {"symbol": sym, "mode": "OFFLINE", "data_mode": "NOT_CONFIGURED",
                        "running": self._running, "feed_status": dq_s["status"],
                        "reasons": dq_s["reasons"], "book": None, "features": None,
                        "flow": None, "recent_trades": [], "generated_at_ms": now}
            st = self._state[sym]
            dq_s = self.dq.symbol_status(sym, now)
            book: LocalOrderBook = st["book"]
            book_view = book.get_order_book(self._view_depth)
            book_status = book.get_book_status()
            ts = st["last_event_ts_ms"] or now
            flow = st["trades"].snapshot(ts)
            flow_now = st["trades"].snapshot(now) if ts != now else flow
            feats = dict(st["features"] or {})
            feats["flow"] = flow
            running = self._running and not self._stopping
            storage_brief = None
            s = self.store.get_storage_status() if self.store is not None else None
            if s is not None:
                storage_brief = {"status": s["status"], "events_written": s["events_written"],
                                 "raw_written": s["raw_written"], "dropped_events": s["dropped_events"],
                                 "queue_depth": s["queue"]["events_pending"],
                                 "files": s.get("files"), "avg_file_bytes": s.get("avg_file_bytes"),
                                 "buffers": s.get("buffers"),
                                 "write_latency_ms": s["write_latency_ms"],
                                 "event_to_write_latency_ms": s.get("event_to_write_latency_ms"),
                                 "disk_free_mb": (s.get("disk") or {}).get("free_mb")}
            elif not self.storage_enabled:
                storage_brief = {"status": "DISABLED"}
            live_mode = running and dq_s["status"] in ("HEALTHY", "DEGRADED", "STALE", "INVALID", "CONNECTING")
            out = {
                "symbol": sym, "venue": self.venue, "market_type": self.market_type,
                "mode": "LIVE_PUBLIC_STREAM" if live_mode else "OFFLINE",
                "data_mode": "LIVE_PUBLIC_STREAM" if live_mode else "NOT_LIVE",
                "label": "LIVE PUBLIC WS" if live_mode else "STREAM STOPPED",
                "source": "ws_native",
                "data_level": "L2_AGGREGATED+DEPTH_AND_AGGTRADE",
                "running": running,
                "generated_at_ms": now,
                "feed_status": dq_s["status"],
                "reasons": dq_s["reasons"], "flags": dq_s["flags"],
                "dq": dq_s,
                "book_status": book_status, "book": book_view,
                "levels_bid": len(book.bids), "levels_ask": len(book.asks),
                "features": feats, "flow": flow,
                "flow_now": flow_now,
                "recent_trades": st["trades"].recent_trades(40),
                "mark": st["mark"], "bbo": st["bbo"],
                "flow_window": self._flow_window(flow_now),
                "last_event_ts_ms": dq_s.get("last_event_ts_ms"),
                "last_receive_ts_ms": dq_s.get("last_receive_ts_ms"),
                "feed_age_ms": dq_s.get("feed_age_ms"),
                "provenance": {
                    "source": "ws_native", "venue": self.venue, "symbol": sym,
                    "event_ts_ms": dq_s.get("last_event_ts_ms"),
                    "receive_ts_ms": dq_s.get("last_receive_ts_ms"),
                    "data_quality": dq_s["status"], "feature_ts_ms": feats.get("provenance", {}).get("feature_ts_ms"),
                    "calc_version": MICRO_CALC_VERSION,
                },
                "storage": storage_brief,
                "clock": self.clock_sync.status(),
                "dropped_events": int(dq_s.get("counts", {}).get("dropped_events", 0))
                + int((storage_brief or {}).get("dropped_events", 0)) + self._dropped_queue,
                "connector_state": self.connector.state if self._start_connector else "DISABLED",
            }
            # Flattened summary fields (best_bid, spread_bps, microprice, OBI, flow deltas,
            # sequence_gaps, update_rate_per_sec, ...) so the terminal stream panel can read
            # one object; nested book/features/flow/book_status/details stay as-is.
            summary = self._symbol_summary_locked(sym, now, s)
            for k in ("best_bid", "best_bid_qty", "best_ask", "best_ask_qty", "spread", "spread_bps",
                      "mid", "microprice", "microprice_dev_bps", "obi_5", "obi_20",
                      "weighted_imbalance_20", "buy_volume", "sell_volume", "trade_delta",
                      "trade_count", "trade_intensity_per_sec", "update_rate_per_sec",
                      "last_update_id", "sequence_gaps", "book_resyncs", "events"):
                out[k] = summary.get(k)
            return out

    def status(self) -> dict:
        """Lightweight status payload for /api/stream/status and the Data screen."""
        now = self.clock()
        with self._lock:
            storage = None
            if self.store is not None:
                storage = self.store.get_storage_status()
            elif not self.storage_enabled:
                storage = {"status": "DISABLED"}
            summaries = {sym: self._symbol_summary_locked(sym, now, storage if self.store is not None else None)
                         for sym in self.symbols}
            q = self._event_queue
            queue_depth = q.qsize() if q is not None else 0
        dq_snap = self.dq.snapshot(now)
        conn_status = self.connector.status() if self._start_connector else {"state": "DISABLED_NO_CONNECTOR"}
        running = self._running and not self._stopping
        throughput = self._update_throughput(conn_status, now)
        return {
            "enabled": self.enabled,
            "running": running,
            "overall_status": dq_snap["overall_status"],
            "data_mode": "LIVE_PUBLIC_STREAM" if running else "OFFLINE",
            "label": "LIVE PUBLIC WS" if running else "STREAM STOPPED",
            "source": "ws_native",
            "venue": self.venue, "market_type": self.market_type,
            "symbols": list(self.symbols),
            "connector": conn_status,
            "dq": dq_snap,
            "symbols_summary": summaries,
            "storage": storage,
            "queue": {"depth": queue_depth, "maxsize": self._queue_max,
                      "dropped_by_consumer": self._dropped_queue},
            "dropped_events": int(dq_snap["totals"].get("dropped_events", 0)) + self._dropped_queue
            + int((storage or {}).get("dropped_events", 0)),
            "latency_ms": dq_snap["latency_ms"],
            "clock": self.clock_sync.status(),
            "book_resync_total": sum(s["book_resyncs"] for s in summaries.values()),
            "sequence_gap_total": sum(s["sequence_gaps"] for s in summaries.values()),
            "throughput": throughput,
            "ledger": self.ledger.snapshot(),
            "reliability_overall": (self._last_reliability or {}).get("overall"),
            "generated_at_ms": now,
            "note": ("Event-driven public market data over official Binance USD-M WebSocket streams "
                     "(aggregated L2 depth, aggTrade, markPrice, bookTicker). Paper/research only; no orders."),
        }

    def enrich_snapshot(self, symbol: str, snap: dict) -> dict:
        """Attach the latest streaming snapshot to a REST snapshot dict."""
        out = dict(snap)
        out["stream"] = self.symbol_snapshot(symbol)
        return out

    def storage_status(self) -> dict:
        if self.store is None:
            return {"status": "DISABLED", "note": "Storage is disabled in config."}
        return self.store.get_storage_status()

    def _update_throughput(self, connector_status: dict, now: int) -> dict:
        """Messages/events per second between consecutive status calls (bounded, no timers)."""
        msgs = int(connector_status.get("messages_received") or 0)
        evs = int(connector_status.get("events_emitted") or 0)
        with self._lock:
            prev_ts = self._rate_sample.get("ts_ms")
            if prev_ts is not None and now > int(prev_ts):
                dt = (now - int(prev_ts)) / 1000.0
                dm = max(0, msgs - int(self._rate_sample.get("messages") or 0))
                de = max(0, evs - int(self._rate_sample.get("events") or 0))
                self._rate_sample["messages_per_sec"] = round(dm / dt, 3)
                self._rate_sample["events_per_sec"] = round(de / dt, 3)
            self._rate_sample.update({"ts_ms": now, "messages": msgs, "events": evs})
            return {"messages_per_sec": self._rate_sample["messages_per_sec"],
                    "events_per_sec": self._rate_sample["events_per_sec"],
                    "sample_interval_ms": (now - int(prev_ts)) if prev_ts is not None else None,
                    "messages_total": msgs, "events_total": evs,
                    "definition": "delta between consecutive /api/stream|reliability calls"}

    def reliability(self, *, replay: dict | None = None) -> dict:
        """Phase 5 operational report: subsystem health + loss accounting."""
        st = self.status()
        storage = st.get("storage")
        report = build_reliability_report(
            stream=st, dq=st.get("dq"), storage=storage if isinstance(storage, dict) else None,
            clock=st.get("clock"), replay=replay, ledger=self.ledger.snapshot(),
            resources=resource_snapshot(cache_ms=int((self._reliability_thresholds or {}).get(
                "resource_sample_cache_ms", 2000))),
            thresholds=self._reliability_thresholds,
            storage_enabled=self.storage_enabled,
            now_ms=st.get("generated_at_ms"),
        )
        report["clock_jumps"] = self.jump_detector.snapshot()
        report["recovery"] = self._recovery_status(storage)
        self._last_reliability = report
        self._reliability_built_at_ms = int(st.get("generated_at_ms") or self.clock())
        return report

    def _recovery_status(self, storage: dict | None) -> dict:
        rec = (storage or {}).get("recovery") or {}
        return {
            "storage_tmp_removed": rec.get("tmp_removed"),
            "storage_corrupt_quarantined": rec.get("corrupt_quarantined"),
            "books_need_snapshot": [sym for sym, s in (self.dq.snapshot().get("symbols") or {}).items()
                                    if str(s.get("book_status")) not in ("VALID",)],
            "note": ("On restart the book is EMPTY/INVALID until a fresh REST snapshot bridges the "
                     "stream; pre-crash book state is never treated as current market state."),
        }
