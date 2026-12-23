"""Order Flow MCP runtime: multi-pair polling, normalization, bounded queue, storage.

Independent from the Binance WebSocket runtime. It can share the existing
MarketDataStore (single writer) when attached to QuantOS. MCP failure never
stops the Binance pipeline, and MCP data is never treated as a complete
replacement for missing Binance data (source attribution is preserved).
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from typing import Any, Callable

from ...core import DATA_DIR, load_config, log, now_ms
from .client import MCPError, OrderFlowMCPClient
from .config import load_orderflow_config
from .normalizer import CanonicalNormalizer, ConflictDetector, SlidingQualityWindow
from .provider import MCPOrderFlowProvider, OrderFlowProvider
from .universe import MarketUniverse

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None  # type: ignore

SNAPSHOT_METRIC_KEYS = (
    "price", "spread_bps", "vwap", "delta", "buy_pct", "volume_z_1m",
    "realized_vol_5m_ann_pct", "poc", "vah", "val", "obi", "open_interest",
    "oi_change_5m_pct", "funding_8h_pct", "basis_bps",
)
SCAN_METRIC_MAP = {
    "last": "price", "change_5m_pct": "change_5m_pct", "delta_5m": "delta_5m",
    "buy_pct_5m": "buy_pct_5m", "notional_5m_usd": "notional_5m_usd",
    "volume_z_1m": "volume_z_1m", "sigma_from_vwap": "sigma_from_vwap",
    "obi": "obi", "funding_8h_pct": "funding_8h_pct",
    "oi_change_5m_pct": "oi_change_5m_pct", "oi_regime_5m": "oi_regime_5m",
    "liquidations_5m_usd": "liquidations_5m_usd", "big_prints_5m": "big_prints_5m",
    "live_venues": "live_venues", "stream_age_s": "stream_age_s",
}


def _money(v: Any) -> float | None:
    """Parse provider money strings like '$19.27B', '$7.5K', '$167.91M' to float."""
    if isinstance(v, (int, float)):
        return float(v)
    if not isinstance(v, str):
        return None
    s = v.strip().replace("$", "").replace(",", "")
    mult = 1.0
    if s.endswith(("B", "b")):
        mult, s = 1e9, s[:-1]
    elif s.endswith(("M", "m")):
        mult, s = 1e6, s[:-1]
    elif s.endswith(("K", "k")):
        mult, s = 1e3, s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


def _num(v: Any) -> float | None:
    try:
        if v is None or isinstance(v, bool):
            return None
        x = float(v)
        return x if x == x and abs(x) != float("inf") else None
    except (TypeError, ValueError):
        return None


class OrderFlowRuntime:
    def __init__(self, cfg: dict | None = None, *, provider: OrderFlowProvider | None = None,
                 client: OrderFlowMCPClient | None = None, universe: MarketUniverse | None = None,
                 store: Any = None, binance_mid_provider: Callable[[str], Any] | None = None,
                 clock: Callable[[], int] | None = None,
                 transport: Any = None) -> None:
        self.cfg = dict(cfg) if cfg is not None else load_orderflow_config()
        self.clock = clock or now_ms
        self.universe = universe or MarketUniverse(self.cfg)
        if provider is None:
            if client is None:
                client = OrderFlowMCPClient(self.cfg, transport=transport, clock=self.clock)
            provider = MCPOrderFlowProvider(client)
        self.provider = provider
        self.binance_mid_provider = binance_mid_provider
        self.normalizer = CanonicalNormalizer(
            stale_ms=int(self.cfg.get("stale_ms", 30000)),
            clock_skew_ms=int(self.cfg.get("clock_skew_ms", 5000)),
            symbol_map=self.universe.symbol_map, clock=self.clock,
        )
        self.conflicts = ConflictDetector()
        self.queue_max = max(10, int(self.cfg.get("queue_maxsize", 5000)))
        self._queue: asyncio.Queue | None = None
        self._stop_async: asyncio.Event | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.RLock()
        self._running = False
        self._started = False
        self._stop_requested = False
        self._semaphore: asyncio.Semaphore | None = None
        self._rate_lock: asyncio.Lock | None = None
        self._req_times: deque[float] = deque(maxlen=100)
        self._next_due: dict[Any, float] = {}
        self._next_scan_due = 0.0
        self._next_connect_at = 0.0
        self._connect_failures = 0
        self._connected_once = False
        self._current_backoff_s = max(0.0, float(self.cfg.get("reconnect_interval_ms", 5000)) / 1000.0)
        self._max_backoff_s = max(self._current_backoff_s,
                                 float(self.cfg.get("reconnect_max_backoff_ms", 60000)) / 1000.0)
        self._provider_errors = 0
        self._dropped_queue = 0
        self._last_health: dict | None = None
        self._last_health_check = 0.0
        self._resources: dict = {"cpu_pct": None, "ram_mb": None, "measured_at_ms": 0}
        self._resource_ts = 0.0
        self._process = psutil.Process() if psutil is not None else None
        self._store = store
        self._owns_store = False
        self._tools_cfg = dict(self.cfg.get("tools") or {})
        self._global_tools_cfg = dict(self.cfg.get("global_tools") or {})
        self._tool_args = dict(self.cfg.get("tool_args") or {})
        self._symbols: dict[str, dict] = {}
        for sym in self.universe.all_symbols():
            self._symbols[sym] = self._new_symbol_state(sym)
        if self._store is None and bool((self.cfg.get("storage") or {}).get("enabled", True)):
            try:
                from ...storage import MarketDataStore
                base_storage = dict((load_config().get("stream") or {}).get("storage") or {})
                of_storage = dict(self.cfg.get("storage") or {})
                root_subdir = str(of_storage.pop("root_subdir", "market_orderflow"))
                store_cfg = {**base_storage, **of_storage}
                self._store = MarketDataStore(root=DATA_DIR / root_subdir, cfg=store_cfg, clock=self.clock)
                self._owns_store = True
            except Exception as exc:
                log(f"orderflow storage disabled: {type(exc).__name__}: {exc}")
                self._store = None
        self._totals = {"events": 0, "stored": 0, "storage_rejected": 0, "invalid": 0,
                        "duplicates": 0, "out_of_order": 0, "stale": 0, "provider_errors": 0,
                        "requests": 0, "tool_calls": 0}

    # ------------------------------------------------------------- state
    def _new_symbol_state(self, sym: str) -> dict:
        pair = self.universe.get_pair(sym) or {}
        return {
            "symbol": sym, "mcp_symbol": pair.get("mcp_symbol"), "enabled": bool(pair.get("enabled")),
            "status": "DISABLED" if not pair.get("enabled") else "PENDING",
            "provider_state": "DISCONNECTED", "subscription": "UNSUBSCRIBED",
            "supported": None, "last_event_ts_ms": None, "last_receive_ts_ms": None,
            "events": 0, "stored": 0, "invalid": 0, "duplicates": 0, "out_of_order": 0,
            "stale": 0, "errors": 0, "last_error": None, "freshness_ms": None,
            "metrics": {}, "feature_readiness": {}, "coverage": {}, "quality_window": SlidingQualityWindow(),
            "conflicts": [], "filter_result": None,
        }

    def _sym(self, sym: str) -> dict | None:
        return self._symbols.get(str(sym).upper())

    def enabled(self) -> bool:
        return bool(self.cfg.get("enabled", False))

    # ------------------------------------------------------------- lifecycle
    def start(self) -> "OrderFlowRuntime":
        with self._lock:
            if self._running:
                return self
            self._started = True
            self._stop_requested = False
            self._running = True
        self._thread = threading.Thread(target=self._thread_main, name="yq-orderflow-mcp", daemon=True)
        self._thread.start()
        return self

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._main())
        except Exception as exc:  # never crash the desktop app
            log(f"orderflow runtime failed: {type(exc).__name__}: {exc}")
        finally:
            with self._lock:
                self._running = False
            if self._owns_store and self._store is not None:
                try:
                    self._store.stop(timeout=5.0)
                except Exception:
                    pass

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue(maxsize=self.queue_max)
        self._stop_async = asyncio.Event()
        self._semaphore = asyncio.Semaphore(max(1, int(self.cfg.get("max_concurrency", 4))))
        self._rate_lock = asyncio.Lock()
        tasks = [
            asyncio.create_task(self._poll_loop(), name="yq-of-poll"),
            asyncio.create_task(self._consumer_loop(), name="yq-of-consumer"),
            asyncio.create_task(self._health_loop(), name="yq-of-health"),
        ]
        try:
            await self._stop_async.wait()
        finally:
            # short drain so queued events are processed on graceful shutdown
            deadline = time.monotonic() + 1.5
            q = self._queue
            while q is not None and not q.empty() and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            await asyncio.sleep(0.05)
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                await asyncio.to_thread(self.provider.close)
            except Exception:
                pass
            if self._store is not None:
                try:
                    if self._owns_store:
                        await asyncio.to_thread(self._store.stop, 5.0)
                    else:
                        await asyncio.to_thread(self._store.flush, 5.0)
                except Exception:
                    pass

    def stop(self, timeout: float = 10.0) -> None:
        with self._lock:
            if not self._started:
                return
            self._stop_requested = True
        loop, ev = self._loop, self._stop_async
        if loop is not None and ev is not None:
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        with self._lock:
            self._running = False

    shutdown = stop

    def set_symbol_enabled(self, symbol: str, enabled: bool) -> bool:
        ok = self.universe.set_enabled(symbol, enabled)
        sym = str(symbol).upper()
        if ok:
            st = self._symbols.get(sym)
            if st is not None:
                st["enabled"] = bool(enabled)
                st["status"] = "PENDING" if enabled else "DISABLED"
                if enabled:
                    self._next_due.pop((sym,), None)
            if enabled:
                # clear per-tool due times so the scheduler picks the symbol up now
                for k in list(self._next_due.keys()):
                    if isinstance(k, tuple) and k and k[0] == sym:
                        self._next_due.pop(k, None)
        return ok

    # ------------------------------------------------------------- rate limit
    async def _acquire_rate(self) -> None:
        assert self._rate_lock is not None
        max_rps = max(0.5, float(self.cfg.get("max_requests_per_sec", 4.0)))
        async with self._rate_lock:
            while True:
                now = time.monotonic()
                while self._req_times and now - self._req_times[0] > 1.0:
                    self._req_times.popleft()
                if len(self._req_times) < max_rps:
                    self._req_times.append(now)
                    return
                await asyncio.sleep(0.05)

    # ------------------------------------------------------------- poll loop
    async def _poll_loop(self) -> None:
        recheck = 0.25
        while True:
            try:
                if not self.provider.is_connected():
                    await self._attempt_connect()
                    await asyncio.sleep(recheck)
                    continue
                await self._schedule_due()
                await asyncio.sleep(recheck)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._provider_errors += 1
                self._totals["provider_errors"] += 1
                log(f"orderflow poll error: {type(exc).__name__}: {exc}")
                await asyncio.sleep(0.5)

    async def _attempt_connect(self) -> None:
        now = time.monotonic()
        if now < self._next_connect_at:
            return
        self._set_all_provider_state("CONNECTING")
        try:
            ok = await asyncio.to_thread(self.provider.connect)
            if ok:
                tools = await asyncio.to_thread(self.provider.discover_tools)
                self._setup_tool_schedule(tools)
                await self._setup_universe()
                self._connected_once = True
                self._connect_failures = 0
                self._current_backoff_s = max(0.0, float(self.cfg.get("reconnect_interval_ms", 5000)) / 1000.0)
                self._next_connect_at = 0.0
                self._set_all_provider_state("CONNECTED")
                log(f"orderflow connected; discovered {len(tools)} tools")
                return
        except Exception as exc:
            self._provider_errors += 1
            self._totals["provider_errors"] += 1
            log(f"orderflow connect failed: {type(exc).__name__}: {exc}")
        self._connect_failures += 1
        delay = min(self._max_backoff_s, max(0.1, self._current_backoff_s) * (2 ** min(6, self._connect_failures - 1)))
        self._next_connect_at = time.monotonic() + delay
        state = "RECONNECTING" if self._connected_once else "DISCONNECTED"
        self._set_all_provider_state(state)

    def _set_all_provider_state(self, state: str) -> None:
        for sym, st in self._symbols.items():
            st["provider_state"] = state
            if not st["enabled"]:
                continue
            if state in ("DISCONNECTED", "RECONNECTING") and st["status"] not in ("DISABLED", "UNSUPPORTED"):
                st["status"] = "DISCONNECTED" if st["last_receive_ts_ms"] is None else "STALE"

    def _setup_tool_schedule(self, tools: dict) -> None:
        for tool, tcfg in self._tools_cfg.items():
            if tcfg.get("enabled") and tool not in tools:
                self._provider_errors += 1
                log(f"orderflow configured tool not available on server: {tool}")

    async def _setup_universe(self) -> None:
        # Dynamic symbol discovery (verified tool: list_markets)
        if self.provider.has_tool("list_markets"):
            try:
                data = await asyncio.to_thread(self.provider.call_tool, "list_markets", {"limit": 400})
                res = self.universe.apply_discovery(data)
                if res.get("ok"):
                    for sym, st in self._symbols.items():
                        pair = self.universe.get_pair(sym) or {}
                        st["supported"] = pair.get("supported")
                        if pair.get("supported") is False:
                            st["status"] = "UNSUPPORTED"
                            st["last_error"] = "symbol_not_supported_by_provider"
            except Exception as exc:
                log(f"orderflow list_markets failed: {type(exc).__name__}: {exc}")
        # Pin enabled markets so history accumulates (verified tool: watch_markets, max 20)
        if bool(self.cfg.get("watch_on_connect", True)) and self.provider.has_tool("watch_markets"):
            mcp_symbols = [p["mcp_symbol"] for p in self.universe.enabled_pairs()][:20]
            if mcp_symbols:
                try:
                    await asyncio.to_thread(self.provider.call_tool, "watch_markets",
                                            {"symbols": mcp_symbols, "market_type": "perp"})
                    for sym in self.universe.enabled_symbols():
                        st = self._symbols.get(sym)
                        if st and st.get("status") not in ("DISABLED", "UNSUPPORTED"):
                            st["subscription"] = "SUBSCRIBED"
                            self.universe.set_subscription(sym, "SUBSCRIBED")
                except Exception as exc:
                    self._provider_errors += 1
                    log(f"orderflow watch_markets failed: {type(exc).__name__}: {exc}")

    async def _schedule_due(self) -> None:
        now = time.monotonic()
        due: list[tuple[str | None, str, dict]] = []
        scan_cfg = self._global_tools_cfg.get("scan_markets") or {}
        if scan_cfg.get("enabled", False) and self.provider.has_tool("scan_markets"):
            if now >= self._next_scan_due:
                interval = max(1.0, float(scan_cfg.get("interval_sec", 30.0)))
                self._next_scan_due = now + interval
                syms = [p["mcp_symbol"] for p in self.universe.enabled_pairs()][:15]
                if syms:
                    due.append((None, "scan_markets", {
                        "symbols": syms, "venue": "all", "market_type": "perp",
                        "wait_seconds": int(self.cfg.get("scan_wait_seconds", 1) or 0),
                    }))
        for sym in self.universe.enabled_symbols():
            st = self._symbols.get(sym)
            if st is None or st.get("status") == "UNSUPPORTED":
                continue
            pair = self.universe.get_pair(sym) or {}
            for tool, tcfg in self._tools_cfg.items():
                if not tcfg.get("enabled", False) or not self.provider.has_tool(tool):
                    continue
                key = (sym, tool)
                if now < self._next_due.get(key, 0.0):
                    continue
                interval = max(1.0, float(tcfg.get("interval_sec", 30.0)))
                self._next_due[key] = now + interval
                args = {"symbol": pair.get("mcp_symbol") or sym,
                        "venue": pair.get("venue", "all"),
                        "market_type": pair.get("market_type", "perp")}
                extra = dict(self._tool_args.get(tool) or {})
                extra.pop("symbol", None)
                extra.pop("venue", None)
                extra.pop("market_type", None)
                args.update(extra)
                due.append((sym, tool, args))
        if not due:
            return
        max_conc = max(1, int(self.cfg.get("max_concurrency", 4)))
        # schedule all due tasks; semaphore bounds real concurrency
        await asyncio.gather(*[self._run_item(sym, tool, args) for sym, tool, args in due[:max_conc * 4]],
                             return_exceptions=True)

    async def _run_item(self, sym: str | None, tool: str, args: dict) -> None:
        assert self._semaphore is not None
        async with self._semaphore:
            await self._acquire_rate()
            t0 = time.monotonic()
            try:
                payload = await asyncio.to_thread(self.provider.call_tool, tool, args)
            except MCPError as exc:
                self._provider_errors += 1
                self._totals["provider_errors"] += 1
                if sym:
                    st = self._symbols.get(sym)
                    if st is not None:
                        st["errors"] += 1
                        st["last_error"] = f"{exc.kind}: {exc.message}"[:200]
                        st["status"] = "DEGRADED"
                if exc.kind in ("NOT_CONNECTED", "CONNECTION", "TIMEOUT", "AUTH"):
                    # schedule reconnect; Binance runtime is independent and unaffected
                    self._next_connect_at = time.monotonic() + 0.5
                return
            except Exception as exc:
                self._provider_errors += 1
                self._totals["provider_errors"] += 1
                if sym:
                    st = self._symbols.get(sym)
                    if st is not None:
                        st["errors"] += 1
                        st["last_error"] = f"{type(exc).__name__}: {exc}"[:200]
                        st["status"] = "DEGRADED"
                return
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
            self._totals["requests"] += 1
            self._totals["tool_calls"] += 1
            self.handle_payload(sym, tool, args, payload, latency_ms)

    # ------------------------------------------------------------- normalization
    def handle_payload(self, sym_hint: str | None, tool: str, args: dict,
                       payload: dict, latency_ms: float | None = None) -> None:
        """Normalize one payload, update per-symbol state and enqueue events."""
        rx = self.clock()
        outcome = self.normalizer.normalize(tool, args, payload, receive_ts_ms=rx,
                                            symbol_hint=sym_hint)
        meta = outcome.get("meta") or {}
        flags = outcome.get("flags") or []
        events = outcome.get("events") or []
        if outcome.get("errors"):
            self._totals["invalid"] += 1
            if sym_hint and sym_hint in self._symbols:
                self._symbols[sym_hint]["invalid"] += 1
                self._symbols[sym_hint]["last_error"] = "; ".join(outcome["errors"])[:200]
        if "DUPLICATE" in flags or meta.get("duplicate"):
            self._totals["duplicates"] += 1
            target = meta.get("symbol") or sym_hint
            if target in self._symbols:
                self._symbols[target]["duplicates"] += 1
            return
        if "OUT_OF_ORDER" in flags:
            self._totals["out_of_order"] += 1
        if "STALE_DATA" in flags:
            self._totals["stale"] += 1
        if "NO_DATA_YET" in flags:
            target = sym_hint
            if target in self._symbols:
                self._symbols[target]["status"] = "WARMING_UP"
            return

        if tool == "scan_markets":
            self._update_from_scan(payload, rx)

        if events:
            quality = float(outcome.get("quality") or 0.0)
            for ev in events:
                sym = str(ev.get("symbol") or sym_hint or "").upper()
                st = self._symbols.get(sym)
                if st is None:
                    continue
                ev_ts = ev.get("exchange_ts_ms")
                if ev_ts is not None and (st["last_event_ts_ms"] is None or ev_ts > st["last_event_ts_ms"]):
                    st["last_event_ts_ms"] = int(ev_ts)
                st["last_receive_ts_ms"] = int(ev.get("receive_ts_ms") or rx)
                st["events"] += 1
                st["quality_window"].add(quality)
                if "OUT_OF_ORDER" in flags:
                    st["out_of_order"] += 1
                if "STALE_DATA" in flags:
                    st["stale"] += 1
                cov = st["coverage"].setdefault(tool, {"count": 0, "errors": 0, "last_ok_ms": None,
                                                        "last_latency_ms": None, "quality": None})
                cov["count"] += 1
                cov["last_ok_ms"] = rx
                cov["last_latency_ms"] = latency_ms
                cov["quality"] = quality
                self._update_symbol_metrics(sym, tool, payload, ev)
                self._enqueue(ev)
            self._totals["events"] += len(events)
        if sym_hint and sym_hint in self._symbols and not events and outcome.get("errors"):
            pass

    def _update_from_scan(self, payload: dict, rx: int) -> None:
        rows = payload.get("rows")
        cols = payload.get("columns") or []
        if not isinstance(rows, list):
            return
        for row in rows:
            rec = dict(zip(cols, row)) if isinstance(row, list) else (row if isinstance(row, dict) else {})
            sym = str(rec.get("symbol") or "").upper()
            st = self._symbols.get(sym)
            if st is None:
                continue
            for src, dst in SCAN_METRIC_MAP.items():
                if src in rec:
                    st["metrics"][dst] = rec.get(src)
            st["metrics"]["scan_ready"] = rec.get("ready")
            st["metrics"]["scan_updated_ms"] = rx
            st["feature_readiness"].update({
                "order_flow": rec.get("ready") is True,
                "derivatives": rec.get("oi_change_5m_pct") is not None,
                "warm_up_complete": rec.get("ready") is True and not bool(rec.get("stream_age_s", 0) < 60),
            })
            st["filter_result"] = self.universe.evaluate_filters(sym, st["metrics"])
            if st["enabled"] and st["status"] not in ("DISABLED", "UNSUPPORTED", "ERROR"):
                if rec.get("ready") is True:
                    st["status"] = "WARMING_UP" if bool(rec.get("stream_age_s", 0) < 60) else "HEALTHY"
                elif st["status"] == "PENDING":
                    st["status"] = "WARMING_UP"
            if st["subscription"] == "UNSUBSCRIBED" and st["enabled"]:
                st["subscription"] = "SUBSCRIBED"

    def _update_symbol_metrics(self, sym: str, tool: str, payload: dict, ev: dict) -> None:
        st = self._symbols.get(sym)
        if st is None:
            return
        m = st["metrics"]
        if tool == "get_market_snapshot":
            price = payload.get("price") or {}
            session = payload.get("session") or {}
            flow = payload.get("flow") or {}
            vp = payload.get("volume_profile") or {}
            ob = payload.get("order_book") or {}
            deriv = payload.get("derivatives") or {}
            w5 = flow.get("last_5m") or {}
            m.update({
                "price": _num(price.get("last")) or _num(price.get("mid")),
                "mid": _num(price.get("mid")), "spread_bps": _num(price.get("spread_bps")),
                "vwap": _num(session.get("vwap")), "delta": _num(session.get("delta")),
                "buy_pct": _num(session.get("buy_pct")), "volume_z_1m": _num(flow.get("volume_z_1m")),
                "realized_vol_5m_ann_pct": _num(flow.get("realized_vol_5m_ann_pct")),
                "poc": _num(vp.get("poc")), "vah": _num(vp.get("vah")), "val": _num(vp.get("val")),
                "obi": _num(ob.get("obi")), "open_interest": _num(deriv.get("open_interest")),
                "oi_change_5m_pct": _num(deriv.get("oi_change_5m_pct")),
                "funding_8h_pct": _num(deriv.get("funding_8h_pct")),
                "basis_bps": _num(deriv.get("basis_bps")),
                "buy_pct_5m": _num(w5.get("buy_pct")),
                "delta_5m": _num(w5.get("delta")),
                "snapshot_updated_ms": self.clock(),
            })
            st["feature_readiness"] = {
                "order_flow": bool(flow), "volume_profile": bool(vp), "book_imbalance": bool(ob),
                "derivatives": bool(deriv), "liquidations": payload.get("liquidations_5m") is not None,
                "warm_up_complete": not bool(payload.get("warming_up", False)),
                "stream_age_s": payload.get("stream_age_s"),
            }
            st["filter_result"] = self.universe.evaluate_filters(sym, m)
            self._check_binance_conflict(sym, m.get("mid") or m.get("price"), payload.get("as_of"))
            if st["enabled"] and st["status"] not in ("DISABLED", "UNSUPPORTED", "ERROR"):
                ev_flags = ev.get("data_quality", {}).get("flags") or []
                if "STALE_DATA" in ev_flags:
                    st["status"] = "STALE"
                elif "OUT_OF_ORDER" in ev_flags:
                    st["status"] = "DEGRADED"
                elif bool(payload.get("warming_up", False)):
                    st["status"] = "WARMING_UP"
                else:
                    st["status"] = "HEALTHY"
        elif tool == "get_order_book":
            bids = payload.get("bids") or []
            asks = payload.get("asks") or []
            mid = _num(payload.get("mid"))
            if mid is None and bids and asks:
                try:
                    mid = (float(bids[0][0]) + float(asks[0][0])) / 2.0
                except (TypeError, ValueError, IndexError):
                    mid = None
            m.update({"book_mid": mid, "spread_bps": _num(payload.get("spread_bps")) or m.get("spread_bps"),
                      "obi": _num(payload.get("obi")) or m.get("obi"),
                      "book_updated_ms": self.clock()})
        elif tool == "get_derivatives":
            d = payload.get("derivatives") if isinstance(payload.get("derivatives"), dict) else None
            if d is None:
                agg = payload.get("aggregate") if isinstance(payload.get("aggregate"), dict) else {}
                d = {"open_interest": agg.get("open_interest"),
                     "funding_8h_pct": agg.get("funding_8h_pct"),
                     "basis_bps": agg.get("basis_bps"),
                     "mark": agg.get("mark")}
                for row in payload.get("oi_changes") or []:
                    if isinstance(row, dict) and row.get("window_m") in (5, "5"):
                        d["oi_change_5m_pct"] = row.get("oi_change_pct")
                        d["oi_regime_5m"] = row.get("regime")
            if isinstance(d, dict) and d:
                m.update({"open_interest": _num(d.get("open_interest")),
                          "funding_8h_pct": _num(d.get("funding_8h_pct")),
                          "basis_bps": _num(d.get("basis_bps")) if d.get("basis_bps") is not None else m.get("basis_bps"),
                          "oi_change_5m_pct": _num(d.get("oi_change_5m_pct")) if d.get("oi_change_5m_pct") is not None else m.get("oi_change_5m_pct"),
                          "oi_regime_5m": d.get("oi_regime_5m") or m.get("oi_regime_5m")})
        elif tool == "get_liquidations":
            liq = payload.get("summary") or payload.get("liquidations") or {}
            if isinstance(liq, dict):
                m["liquidations_updated_ms"] = self.clock()
                m["cascade_now"] = bool(liq.get("cascade_now", False))
                m["long_liquidated_usd"] = _money(liq.get("long_liquidated_usd"))
                m["short_liquidated_usd"] = _money(liq.get("short_liquidated_usd"))
        elif tool == "get_volume_profile":
            m.update({"poc": _num(payload.get("poc")), "vah": _num(payload.get("vah")),
                      "val": _num(payload.get("val")), "vp_delta": _num(payload.get("delta")),
                      "vp_updated_ms": self.clock()})
        elif tool == "get_footprint":
            candles = payload.get("candles") or []
            last = candles[-1] if candles and isinstance(candles[-1], dict) else {}
            if last:
                m.update({"footprint_delta": _num(last.get("delta")),
                          "footprint_cvd": _num(last.get("cvd")),
                          "footprint_poc": _num(last.get("poc")),
                          "footprint_updated_ms": self.clock()})
        elif tool == "get_flow_series":
            m.update({"session_cvd": _num(payload.get("session_cvd")),
                      "realized_vol_5m_ann_pct": _num(payload.get("realized_vol_5m_ann_pct")) or m.get("realized_vol_5m_ann_pct"),
                      "flow_updated_ms": self.clock()})
        elif tool == "get_big_trades":
            sm = payload.get("summary") or {}
            m.update({"big_trade_count": _num(sm.get("count")) if isinstance(sm, dict) else None,
                      "big_trade_buy_usd": _money(sm.get("buy_usd")) if isinstance(sm, dict) else None,
                      "big_trade_sell_usd": _money(sm.get("sell_usd")) if isinstance(sm, dict) else None})
        elif tool == "get_venue_comparison":
            venues = payload.get("venues") or []
            prems = [_num(r.get("premium_bps")) for r in venues if isinstance(r, dict)]
            prems = [p for p in prems if p is not None]
            if prems:
                m["cross_venue_divergence_bps"] = round(max(prems) - min(prems), 4)
                m["cross_venue_max_premium_bps"] = round(max(prems), 4)
                m["cross_venue_min_premium_bps"] = round(min(prems), 4)
            if payload.get("leader"):
                m["venue_leader"] = payload.get("leader")
        elif tool == "get_spot_perp_flow":
            w5 = (payload.get("windows") or {}).get("5m") or {}
            if isinstance(w5, dict):
                m["spot_perp_leader_5m"] = w5.get("leader")
                m["spot_perp_agreement_5m"] = w5.get("agreement")
                m["spot_perp_spot_delta_usd_5m"] = _num(w5.get("spot_delta_usd"))
                m["spot_perp_perp_delta_usd_5m"] = _num(w5.get("perp_delta_usd"))
        elif tool == "get_microstructure_events":
            m["micro_event_count"] = _num(payload.get("count")) or len(payload.get("events") or [])
            m["micro_updated_ms"] = self.clock()

    def _check_binance_conflict(self, sym: str, mcp_price: Any, as_of: Any) -> None:
        if self.binance_mid_provider is None:
            return
        p_mcp = _num(mcp_price)
        if p_mcp is None:
            return
        try:
            b = self.binance_mid_provider(sym)
        except Exception:
            return
        status = None
        p_bin = None
        if isinstance(b, dict):
            status = b.get("status") or b.get("feed_status")
            p_bin = _num(b.get("mid") or b.get("price"))
        else:
            p_bin = _num(b)
        # Only compare when Binance feed is explicitly HEALTHY; never treat MCP as a Binance replacement.
        if isinstance(b, dict) and status not in (None, "HEALTHY"):
            return
        rec = self.conflicts.observe(
            sym, source_a="orderflow_mcp", price_a=p_mcp, source_b="BINANCE", price_b=p_bin,
            threshold_bps=float(self.cfg.get("conflict_threshold_bps", 25.0)),
        )
        if rec is not None:
            st = self._symbols.get(sym)
            if st is not None:
                st["conflicts"] = self.conflicts.for_symbol(sym, limit=10)

    def _enqueue(self, ev: dict) -> bool:
        q = self._queue
        if q is None:
            return False
        try:
            q.put_nowait(ev)
            return True
        except asyncio.QueueFull:
            self._dropped_queue += 1
            return False

    # ------------------------------------------------------------- consumer / health
    async def _consumer_loop(self) -> None:
        q = self._queue
        assert q is not None
        while True:
            ev = await q.get()
            batch = [ev]
            while len(batch) < 200:
                try:
                    batch.append(q.get_nowait())
                except asyncio.QueueEmpty:
                    break
            if self._store is not None:
                for item in batch:
                    try:
                        ok = self._store.write_event(item)
                    except Exception:
                        ok = False
                    sym = str(item.get("symbol") or "").upper()
                    st = self._symbols.get(sym)
                    if ok:
                        self._totals["stored"] += 1
                        if st is not None:
                            st["stored"] += 1
                    else:
                        self._totals["storage_rejected"] += 1
            await asyncio.sleep(0)

    async def _health_loop(self) -> None:
        interval = max(1.0, float(self.cfg.get("health_interval_sec", 10.0)))
        while True:
            try:
                now_mono = time.monotonic()
                if self.provider.is_connected() and now_mono - self._last_health_check >= interval:
                    self._last_health_check = now_mono
                    h = await asyncio.to_thread(self.provider.check_health)
                    self._last_health = h
                    if not h.get("ok"):
                        self._provider_errors += 1
                        self._totals["provider_errors"] += 1
                self._refresh_freshness_and_resources()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            await asyncio.sleep(1.0)

    def _refresh_freshness_and_resources(self) -> None:
        now = self.clock()
        stale_ms = int(self.cfg.get("stale_ms", 30000))
        for sym, st in self._symbols.items():
            if not st["enabled"]:
                continue
            if st["last_receive_ts_ms"] is not None:
                st["freshness_ms"] = max(0, now - int(st["last_receive_ts_ms"]))
            if st["subscription"] in ("SUBSCRIBED",) and st["last_receive_ts_ms"] is not None:
                if st["freshness_ms"] is not None and st["freshness_ms"] > stale_ms * 2:
                    if st["status"] not in ("DISABLED", "UNSUPPORTED"):
                        st["status"] = "STALE"
        # resource snapshot (cached 2s)
        mono = time.monotonic()
        if self._process is not None and (mono - self._resource_ts >= 2.0 or not self._resources.get("measured_at_ms")):
            try:
                cpu = self._process.cpu_percent(interval=None)
                mem = self._process.memory_info().rss / (1024 * 1024)
                vm = psutil.virtual_memory()
                self._resources = {
                    "cpu_pct": round(float(cpu), 2), "ram_mb": round(float(mem), 1),
                    "system_ram_pct": round(float(vm.percent), 2),
                    "measured_at_ms": now,
                }
                self._resource_ts = mono
            except Exception:
                pass

    # ------------------------------------------------------------- reporting
    def symbol_status(self, symbol: str) -> dict:
        sym = str(symbol).upper()
        st = self._symbols.get(sym)
        if st is None:
            return {"symbol": sym, "status": "UNKNOWN", "error": "symbol not in universe"}
        d = {k: v for k, v in st.items() if k not in ("quality_window", "coverage", "metrics", "feature_readiness")}
        d["quality_score"] = st["quality_window"].mean()
        d["metrics"] = dict(st["metrics"])
        d["feature_readiness"] = dict(st["feature_readiness"])
        d["coverage"] = {k: dict(v) for k, v in st["coverage"].items()}
        return d

    def totals(self) -> dict:
        t = dict(self._totals)
        t["dropped_queue"] = self._dropped_queue
        t["out_of_order"] += 0
        return t

    def status(self) -> dict:
        """Backend status interface consumed by the Ops Center."""
        now = self.clock()
        q = self._queue
        with self._lock:
            running = self._running and not self._stop_requested
        symbols = {sym: self.symbol_status(sym) for sym in self.universe.all_symbols()}
        provider_health = {}
        try:
            provider_health = self.provider.health()
        except Exception as exc:
            provider_health = {"error": f"{type(exc).__name__}: {exc}"}
        tools = {}
        try:
            tools = self.provider.tool_names() if hasattr(self.provider, "tool_names") else []
        except Exception:
            tools = []
        configured_tools = [t for t, c in self._tools_cfg.items() if c.get("enabled")]
        return {
            "enabled": self.enabled(),
            "running": running,
            "status": "RUNNING" if running else "STOPPED",
            "provider": provider_health,
            "provider_state": provider_health.get("state", "UNKNOWN") if isinstance(provider_health, dict) else "UNKNOWN",
            "tools_discovered": tools,
            "tools_configured": configured_tools,
            "global_tools": {k: dict(v) for k, v in self._global_tools_cfg.items()},
            "universe": self.universe.snapshot(),
            "symbols": symbols,
            "queue": {"depth": q.qsize() if q is not None else 0, "maxsize": self.queue_max,
                      "dropped": self._dropped_queue},
            "totals": self.totals(),
            "conflicts": self.conflicts.recent(50),
            "conflict_count": self.conflicts.count,
            "binance": {
                "independent": True,
                "note": ("Order Flow MCP is an independent source. MCP disconnect does not stop the "
                         "Binance WebSocket pipeline; MCP data never replaces missing Binance data. "
                         "Conflicting observations are both preserved, never silently merged."),
                "conflict_threshold_bps": float(self.cfg.get("conflict_threshold_bps", 25.0)),
            },
            "safety": {"live_authorized": "UNREACHABLE", "order_execution": False,
                       "market_data_only": True},
            "resources": dict(self._resources),
            "storage": {
                "shared_with_market_runtime": self._store is not None and not self._owns_store,
                "enabled": self._store is not None,
            },
            "generated_at_ms": now,
        }
