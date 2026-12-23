"""Phase 14.3 — Resumable bounded Order Flow MCP collector.

Runs for a configurable duration (for example 15 min, 1 h, 6 h, 24 h), writes
normalized events to JSONL with deduplication, persists checkpoints, reconnects
after disconnects, respects a request rate limit, and tracks per-symbol and
per-tool coverage plus data freshness. It never executes trades.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

COLLECTOR_VERSION = "mcp_collector_v1"
DEFAULT_TOOLS = (
    "get_market_snapshot", "get_order_book", "get_derivatives", "get_liquidations",
    "get_footprint", "get_volume_profile", "get_flow_series", "get_trades",
    "get_big_trades", "get_microstructure_events", "get_venue_comparison",
    "get_liquidity_heatmap", "get_spot_perp_flow", "get_liquidation_levels",
)
DEFAULT_ARGS = {
    "get_order_book": {"depth": 20}, "get_footprint": {"candles": 6, "max_rows": 24, "timeframe": "5m"},
    "get_volume_profile": {"rows": 40, "value_area_pct": 70}, "get_derivatives": {"history_minutes": 30},
    "get_flow_series": {"interval_seconds": 60, "bars": 60}, "get_trades": {"limit": 50},
    "get_big_trades": {"limit": 25}, "get_liquidity_heatmap": {"depth": 20},
    "get_spot_perp_flow": {"interval_seconds": 60, "bars": 30}, "get_liquidation_levels": {"rows": 40},
    "get_microstructure_events": {"limit": 40}, "get_liquidity_heatmap_alt": {},
}


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class MCPCollector:
    def __init__(
        self,
        output_dir: str | Path,
        *,
        symbols: Sequence[dict[str, Any]] | None = None,
        tools: Sequence[str] | None = None,
        client: Any | None = None,
        normalizer: Any | None = None,
        max_requests_per_sec: float = 2.0,
        max_events: int = 200_000,
        cfg: Any = None,
        checkpoint_every_s: float = 5.0,
        reconnect_backoff_s: float = 2.0,
        clock: Callable[[], float] | None = None,
        rate_sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.events_path = self.output_dir / "events.jsonl"
        self.checkpoint_path = self.output_dir / "checkpoint.json"
        self.symbols = list(symbols or [{"symbol": "BTCUSDT", "mcp_symbol": "BTC"}])
        self.tools = list(tools or DEFAULT_TOOLS)
        self.rate_limit = max(0.1, float(max_requests_per_sec or (cfg or {}).get("max_requests_per_sec") or 2.0))
        self.min_interval = 1.0 / self.rate_limit
        self.max_events = max(1, int(max_events))
        default_port = int(os.environ.get("ORDERFLOW_PORT") or 3333)
        default_host = os.environ.get("ORDERFLOW_HOST") or "127.0.0.1"
        env_endpoint = os.environ.get("ORDERFLOW_MCP_URL") or os.environ.get("ORDERFLOW_TRANSPORT_URL")
        env_health = os.environ.get("ORDERFLOW_MCP_HEALTH_URL")
        self.endpoint = str((cfg or {}).get("endpoint") or env_endpoint or f"http://{default_host}:{default_port}/mcp")
        self.health_endpoint = str((cfg or {}).get("health_endpoint") or env_health or f"http://{default_host}:{default_port}/health")
        self.cfg = cfg
        self.checkpoint_every_s = max(0.5, float(checkpoint_every_s))
        self.reconnect_backoff_s = max(0.1, float(reconnect_backoff_s))
        self.clock = clock or time.monotonic
        self.rate_sleep = rate_sleep or time.sleep
        self._injected_client = client
        self._normalizer = normalizer
        self._last_request_mono = 0.0
        self._seen_ids: set[str] = set()
        self._seen_order: list[str] = []
        self.state: dict[str, Any] = {}
        self._load_state()

    # ------------------------------------------------------------ checkpoint
    def _default_state(self) -> dict[str, Any]:
        return {
            "collector_version": COLLECTOR_VERSION,
            "created_at_utc": _utc(), "updated_at_utc": _utc(),
            "status": "NEW", "interrupted": False,
            "requests": 0, "tool_calls": 0, "events_written": 0,
            "duplicates_skipped": 0, "invalid_payloads": 0, "reconnects": 0,
            "errors": 0, "last_error": None, "cycles_completed": 0,
            "last_event_ts_ms": None, "last_receive_ts_ms": None,
            "events_path": str(self.events_path),
            "symbol_coverage": {}, "tool_coverage": {},
        }

    def _load_state(self) -> None:
        self.state = self._default_state()
        if self.checkpoint_path.exists():
            try:
                saved = json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    self.state.update(saved)
                    self.state["resumed_from_checkpoint"] = True
                    self.state["resume_count"] = int(self.state.get("resume_count", 0)) + 1
            except Exception as exc:
                self.state["checkpoint_load_error"] = f"{type(exc).__name__}: {exc}"
        # seed dedupe from existing jsonl (bounded memory)
        if self.events_path.exists():
            try:
                for line in self.events_path.read_text(encoding="utf-8").splitlines():
                    if not line.strip():
                        continue
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    eid = ev.get("event_id")
                    if eid:
                        self._remember(str(eid))
                if not self.state.get("events_written"):
                    self.state["events_written"] = len(self._seen_ids)
            except Exception as exc:
                self.state["events_load_error"] = f"{type(exc).__name__}: {exc}"

    def _remember(self, key: str) -> None:
        if key in self._seen_ids:
            return
        self._seen_ids.add(key)
        self._seen_order.append(key)
        if len(self._seen_order) > 50_000:
            old = self._seen_order[:10_000]
            del self._seen_order[:10_000]
            for k in old:
                self._seen_ids.discard(k)

    def save_checkpoint(self, *, status: str | None = None, interrupted: bool | None = None) -> None:
        self.state["updated_at_utc"] = _utc()
        if status is not None:
            self.state["status"] = status
        if interrupted is not None:
            self.state["interrupted"] = interrupted
        self.state["collector_version"] = COLLECTOR_VERSION
        tmp = self.checkpoint_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.state, indent=1, sort_keys=True, default=str), encoding="utf-8")
        tmp.replace(self.checkpoint_path)

    # ------------------------------------------------------------- coverage
    def _touch_symbol(self, sym: str, tool: str, *, events: int, ok: bool, ts_ms: int | None) -> None:
        sc = self.state["symbol_coverage"].setdefault(sym, {"events": 0, "calls": 0, "errors": 0,
                                                            "tools": {}, "last_event_ts_ms": None,
                                                            "last_ok_utc": None})
        sc["calls"] += 1
        if ok:
            sc["last_ok_utc"] = _utc()
        else:
            sc["errors"] += 1
        tc = sc["tools"].setdefault(tool, {"calls": 0, "events": 0, "ok_calls": 0, "errors": 0,
                                           "last_event_ts_ms": None})
        tc["calls"] += 1
        tc["ok_calls" if ok else "errors"] += 1
        if events:
            sc["events"] += events
            tc["events"] += events
            if ts_ms is not None:
                sc["last_event_ts_ms"] = max(sc["last_event_ts_ms"] or 0, ts_ms)
                tc["last_event_ts_ms"] = max(tc["last_event_ts_ms"] or 0, ts_ms)
        g = self.state["tool_coverage"].setdefault(tool, {"calls": 0, "events": 0, "ok_calls": 0, "errors": 0})
        g["calls"] += 1
        g["ok_calls" if ok else "errors"] += 1
        g["events"] += events

    def _ensure_client(self) -> Any:
        cfg = getattr(self._injected_client, "cfg", None) if self._injected_client is not None else None
        if self._injected_client is None:
            from ..providers.orderflow_mcp.config import load_orderflow_config
            cfg = load_orderflow_config(overrides={
                "enabled": True,
                "transport": "http",
                "endpoint": str(getattr(self, "endpoint", "http://127.0.0.1:3333/mcp")),
                "health_endpoint": str(getattr(self, "health_endpoint", "http://127.0.0.1:3333/health")),
                "max_requests_per_sec": self.rate_limit,
                "max_concurrency": 1,
                "timeout_sec": 10.0,
            })
            from ..providers.orderflow_mcp.client import OrderFlowMCPClient
            client = OrderFlowMCPClient(dict(cfg))
            self._client = client
        else:
            client = self._injected_client
            client.cfg = cfg or getattr(client, "cfg", None)
        if not getattr(client, "tools_discovered", False):
            if not client.ensure_connected():
                raise ConnectionError("MCP provider not connected")
            client.discover_tools()
        return client

    def _ensure_normalizer(self, client: Any) -> Any:
        if self._normalizer is not None:
            return self._normalizer
        if not hasattr(self, "_norm_obj"):
            from ..providers.orderflow_mcp.normalizer import CanonicalNormalizer
            symbol_map = {}
            for s in self.symbols:
                mcp = s.get("mcp_symbol")
                sym = str(s.get("symbol") or "").upper()
                if mcp and sym:
                    symbol_map[str(mcp).upper()] = sym
                    symbol_map[str(mcp).upper() + "USDT"] = sym
            self._norm_obj = CanonicalNormalizer(stale_ms=30_000, symbol_map=symbol_map,
                                                 dedupe_max=10_000)
        return self._norm_obj

    def _rate_wait(self) -> None:
        elapsed = self.clock() - self._last_request_mono
        if elapsed < self.min_interval:
            self.rate_sleep(self.min_interval - elapsed)
        self._last_request_mono = self.clock()

    def collect_once(self, client: Any, normalizer: Any, *, global_scan: bool = True) -> list[dict[str, Any]]:
        """One collection cycle: one scan + each tool for each configured symbol."""
        written: list[dict[str, Any]] = []
        calls: list[tuple[str, dict[str, Any], str, str]] = []
        if global_scan:
            calls.append(("scan_markets", {"venue": "all", "market_type": "perp", "wait_seconds": 0}, "SCAN", ""))
        for s in self.symbols:
            mcp_sym = str(s.get("mcp_symbol") or s.get("symbol") or "").upper()
            sym = str(s.get("symbol") or mcp_sym).upper()
            for tool in self.tools:
                args = {"symbol": mcp_sym, "venue": s.get("venue", "all"),
                        "market_type": s.get("market_type", "perp"), "wait_seconds": 0}
                args.update(DEFAULT_ARGS.get(tool, {}))
                calls.append((tool, args, sym, mcp_sym))
        for tool, args, sym_hint, _mcp_sym in calls:
            if self.state["events_written"] >= self.max_events:
                self.state["status"] = "MAX_EVENTS_REACHED"
                break
            self._rate_wait()
            self.state["requests"] += 1
            self.state["tool_calls"] += 1
            try:
                payload = client.call_tool(tool, args)
            except Exception as exc:
                self.state["errors"] += 1
                self.state["last_error"] = f"{tool}: {type(exc).__name__}: {exc}"
                # reconnect best effort
                try:
                    close = getattr(client, "close", None)
                    if callable(close):
                        close()
                except Exception:
                    pass
                try:
                    client.connect()
                    client.discover_tools()
                    self.state["reconnects"] += 1
                except Exception as exc2:
                    self.state["last_error"] = f"{tool}: reconnect failed: {type(exc2).__name__}: {exc2}"
                    self.rate_sleep(self.reconnect_backoff_s)
                if sym_hint and sym_hint != "SCAN":
                    self._touch_symbol(sym_hint, tool, events=0, ok=False, ts_ms=None)
                else:
                    g = self.state["tool_coverage"].setdefault("scan_markets", {"calls": 0, "events": 0, "ok_calls": 0, "errors": 0})
                    g["calls"] += 1
                    g["errors"] += 1
                continue
            try:
                res = normalizer.normalize(tool, args, payload, receive_ts_ms=int(time.time() * 1000),
                                           symbol_hint=sym_hint or None)
            except Exception as exc:
                self.state["errors"] += 1
                self.state["last_error"] = f"{tool}: normalize: {type(exc).__name__}: {exc}"
                continue
            if res.get("errors"):
                self.state["invalid_payloads"] += len(res["errors"])
            new_events = res.get("events") or []
            n_new = 0
            for ev in new_events:
                eid = ev.get("event_id")
                if not eid:
                    continue
                if eid in self._seen_ids:
                    self.state["duplicates_skipped"] += 1
                    continue
                self._remember(str(eid))
                with self.events_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(ev, separators=(",", ":"), sort_keys=True, default=str) + "\n")
                self.state["events_written"] += 1
                n_new += 1
                written.append(ev)
                ets = ev.get("exchange_ts_ms")
                rts = ev.get("receive_ts_ms")
                if ets is not None:
                    self.state["last_event_ts_ms"] = max(self.state.get("last_event_ts_ms") or 0, int(ets))
                if rts is not None:
                    self.state["last_receive_ts_ms"] = max(self.state.get("last_receive_ts_ms") or 0, int(rts))
            ev_sym = (res.get("meta") or {}).get("symbol")
            if tool == "scan_markets":
                for ev in new_events:
                    s = str(ev.get("symbol") or "").upper()
                    if s:
                        self._touch_symbol(s, "scan_markets", events=1, ok=True, ts_ms=ev.get("exchange_ts_ms"))
                if not new_events:
                    g = self.state["tool_coverage"].setdefault("scan_markets", {"calls": 0, "events": 0, "ok_calls": 0, "errors": 0})
                    g["calls"] += 1
                    g["ok_calls"] += 1
            else:
                target = str(ev_sym or sym_hint or "").upper()
                if target and target != "SCAN":
                    # get_trades can yield many trade events; count all
                    self._touch_symbol(target, tool, events=len(new_events), ok=True,
                                       ts_ms=new_events[-1].get("exchange_ts_ms") if new_events else None)
                else:
                    g = self.state["tool_coverage"].setdefault(tool, {"calls": 0, "events": 0, "ok_calls": 0, "errors": 0})
                    g["calls"] += 1
                    g["ok_calls"] += 1
                    g["events"] += len(new_events)
        self.state["cycles_completed"] += 1
        return written

    def run(
        self,
        duration_sec: float,
        *,
        stop_event: Any | None = None,
        max_calls: int | None = None,
    ) -> dict[str, Any]:
        """Run bounded collection. Resumes from checkpoint/events automatically."""
        t_start = self.clock()
        deadline = t_start + max(0.0, float(duration_sec))
        self.state["status"] = "RUNNING"
        self.state["interrupted"] = False
        self.save_checkpoint(status="RUNNING")
        last_ckpt = self.clock()
        start_requests = int(self.state.get("requests", 0))
        start_events = int(self.state.get("events_written", 0))
        while self.clock() < deadline:
            if stop_event is not None and stop_event.is_set():
                self.state["interrupted"] = True
                break
            if max_calls is not None and int(self.state["requests"]) - start_requests >= int(max_calls):
                break
            if int(self.state["events_written"]) >= self.max_events:
                self.state["status"] = "MAX_EVENTS_REACHED"
                break
            try:
                client = self._ensure_client()
                normalizer = self._ensure_normalizer(client)
                self.collect_once(client, normalizer)
            except Exception as exc:
                self.state["errors"] += 1
                self.state["last_error"] = f"cycle: {type(exc).__name__}: {exc}"
                try:
                    self.save_checkpoint()
                except Exception:
                    pass
                self.rate_sleep(self.reconnect_backoff_s)
            now = self.clock()
            if now - last_ckpt >= self.checkpoint_every_s:
                self.save_checkpoint(status="RUNNING")
                last_ckpt = now
        if self.state.get("status") == "RUNNING":
            self.state["status"] = "INTERRUPTED" if self.state.get("interrupted") else "COMPLETED"
        self.state["last_run_duration_s"] = round(self.clock() - t_start, 3)
        self.state["last_run_requests"] = int(self.state["requests"]) - start_requests
        self.state["last_run_events"] = int(self.state["events_written"]) - start_events
        self.save_checkpoint()
        try:
            if self._injected_client is None and hasattr(self, "_client"):
                self._client.close()
        except Exception:
            pass
        return dict(self.state)

    def summary(self) -> dict[str, Any]:
        """Coverage/freshness summary including checkpoint resume state."""
        now_ms = int(time.time() * 1000)
        last_rx = self.state.get("last_receive_ts_ms")
        return {
            "collector_version": COLLECTOR_VERSION,
            "status": self.state.get("status"),
            "resumed_from_checkpoint": bool(self.state.get("resumed_from_checkpoint")),
            "resume_count": int(self.state.get("resume_count", 0)),
            "requests": self.state.get("requests"),
            "tool_calls": self.state.get("tool_calls"),
            "events_written": self.state.get("events_written"),
            "duplicates_skipped": self.state.get("duplicates_skipped"),
            "invalid_payloads": self.state.get("invalid_payloads"),
            "reconnects": self.state.get("reconnects"),
            "errors": self.state.get("errors"),
            "cycles_completed": self.state.get("cycles_completed"),
            "last_event_ts_ms": self.state.get("last_event_ts_ms"),
            "last_receive_ts_ms": last_rx,
            "freshness_ms": (now_ms - int(last_rx)) if last_rx else None,
            "symbol_coverage": self.state.get("symbol_coverage"),
            "tool_coverage": self.state.get("tool_coverage"),
            "events_path": str(self.events_path),
            "checkpoint_path": str(self.checkpoint_path),
            "last_error": self.state.get("last_error"),
            "last_error_utc": self.state.get("updated_at_utc"),
            "rate_limit_per_sec": self.rate_limit,
            "max_events": self.max_events,
            "note": "Bounded resumable collector; captured events are HISTORICAL/REPLAY evidence, never live execution.",
        }
