"""QuantOS orchestrator: live public-data scan -> features -> agents -> council ->
risk engine -> paper execution -> audit/ledger.

Live trading is hard-locked in Phase 1. Only public read-only exchange data is used.
"""
from __future__ import annotations

import math
import os
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import __version__
from . import challenge as ch
from .quant_agents import (AGENT_REGISTRY, build_features, council_decision,
                     evaluate_strategies, registry_with_status, run_analysis_agents)
from .backtest import run_backtest
from .core import (APP_NAME, APP_VERSION, now_ms, load_config, log)
from .exchange import MarketDataClient, closed_candles, mark_price
from .market_runtime import MarketDataRuntime
from .paper import PaperBroker
from .risk import evaluate_risk, risk_limits_for_ui
from .store import Store

SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,20}$")
INTERVALS = ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d")


def json_safe(obj):
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_safe(v) for v in obj]
    return obj


def _condense_analysis(a: dict) -> dict:
    """Small per-symbol summary for the command center."""
    feats = a.get("features") or {}
    dec = a.get("decision") or {}
    verdict = a.get("risk") or {}
    book = feats.get("book") or {}
    deriv = feats.get("derivatives") or {}
    return {
        "symbol": a["symbol"],
        "venue": "BINANCE", "market_type": "PERP_USDT",
        "price": feats.get("price"),
        "change_pct": (a.get("ticker") or {}).get("change_pct"),
        "regime": dec.get("regime") or feats.get("regime_label"),
        "atr_pct": feats.get("atr_pct"),
        "rsi": feats.get("rsi"),
        "funding_apr_pct": deriv.get("funding_apr_pct"),
        "oi_change_pct": deriv.get("oi_change_pct"),
        "spread_bps": book.get("spread_bps"),
        "qw": None,
        "obi5": book.get("obi5"),
        "cvd_slope": feats.get("cvd_slope"),
        "dq_status": (feats.get("dq") or {}).get("status", "INVALID"),
        "dq_flags": (feats.get("dq") or {}).get("flags", []),
        "side": dec.get("side", "NO_TRADE"),
        "confidence": dec.get("confidence", 0.0),
        "council_codes": dec.get("rationale_codes", []),
        "risk_action": verdict.get("action", "REJECT"),
        "risk_rejects": verdict.get("rejects", []),
        "entry": verdict.get("entry") or dec.get("entry"),
        "stop": verdict.get("stop") or dec.get("stop"),
        "target": verdict.get("target") or dec.get("target"),
        "qty": verdict.get("qty"),
        "notional_usd": verdict.get("notional_usd"),
        "rr_net": verdict.get("rr_net"),
        "ev_r": verdict.get("ev_r"),
        "error": a.get("error"),
    }


class QuantOS:
    def __init__(self, cfg: dict | None = None, *, start_loop: bool = True,
                 client: MarketDataClient | None = None, store: Store | None = None,
                 broker: PaperBroker | None = None,
                 market_runtime: MarketDataRuntime | None = None,
                 start_stream: bool | None = None) -> None:
        self.cfg = cfg or load_config()
        self.client = client or MarketDataClient()
        self.store = store or Store()
        self.broker = broker or PaperBroker(self.cfg, self.store)
        self.market_runtime = market_runtime
        self._owns_runtime = False
        stream_cfg = self.cfg.get("stream", {}) or {}
        cfg_stream_enabled = bool(stream_cfg.get("enabled", False))
        # A disabled config can never be overridden; start_stream=False suppresses an enabled config.
        want_stream = cfg_stream_enabled and (start_stream is None or bool(start_stream))
        if self.market_runtime is None and (start_loop or start_stream) and want_stream:
            try:
                self.market_runtime = MarketDataRuntime(self.cfg).start()
                self._owns_runtime = True
            except Exception as exc:  # streaming must never stop the REST/paper app
                log(f"stream runtime failed to start: {type(exc).__name__}: {exc}")
                self.market_runtime = None
        # Phase 14.1: Order Flow MCP provider (optional, additive, disabled by default).
        self.orderflow_runtime = None
        self.orderflow_config: dict = {}
        try:
            from .providers.orderflow_mcp.config import load_orderflow_config
            self.orderflow_config = load_orderflow_config()
        except Exception as exc:
            log(f"orderflow config load failed: {type(exc).__name__}: {exc}")
        if start_loop and bool(self.orderflow_config.get("enabled", False)):
            try:
                self.start_orderflow()
            except Exception as exc:
                log(f"orderflow runtime failed to start: {type(exc).__name__}: {exc}")
        self.started_at_ms = now_ms()
        self._scan_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self.last_scan: dict | None = None
        self.last_scan_started_ms: int | None = None
        self.scan_count = 0
        self.scan_errors: list[str] = []
        self.recent_verdicts: list[dict] = []
        self.opened_log: list[dict] = []
        self._stop = threading.Event()
        self._loop_thread: threading.Thread | None = None
        self._scan_thread: threading.Thread | None = None
        if start_loop:
            self._loop_thread = threading.Thread(target=self._loop, name="yq-scan-loop", daemon=True)
            self._loop_thread.start()

    # ------------------------------------------------------------- single symbol
    def analyze_symbol(self, symbol: str, interval: str | None = None, bars: int | None = None, *,
                       execute: bool = False, snapshot: dict | None = None,
                       cfg: dict | None = None) -> dict:
        cfg = cfg or self.cfg
        symbol = symbol.upper().strip()
        market = cfg.get("market", {})
        interval = interval or market.get("interval", "5m")
        bars = int(bars or market.get("bars", 300))
        t0 = time.perf_counter()
        snap = snapshot or self.client.snapshot(symbol, interval, bars)
        if self.market_runtime is not None:
            try:
                snap = self.market_runtime.enrich_snapshot(symbol, snap)
            except Exception as exc:
                log(f"stream enrich failed for {symbol}: {exc}")
        out: dict = {"symbol": symbol, "interval": interval, "analyzed_at_ms": now_ms(), "error": None}
        try:
            feats = build_features(snap, cfg)
            analysis_agents = run_analysis_agents(feats)
            proposals = evaluate_strategies(feats) if feats.get("ok") else []
            decision = council_decision(feats, cfg, proposals)
            decision["symbol"] = symbol
            dq = dict(feats.get("dq") or {"status": "INVALID", "flags": ["NO_FEATURES"], "confidence": 0.0, "age_ms": None})
            dq["spread_bps"] = (feats.get("book") or {}).get("spread_bps")
            account = self.broker.account_snapshot()
            verdict = evaluate_risk(decision, account, dq, cfg)
            ticks = snap.get("candles") or []
            stream_snap = snap.get("stream") if isinstance(snap.get("stream"), dict) else None
            sbook = (stream_snap or {}).get("book") or {}
            if (stream_snap or {}).get("feed_status") == "HEALTHY" and sbook.get("valid"):
                book_view = {"bids": (sbook.get("bids") or [])[:12], "asks": (sbook.get("asks") or [])[:12],
                             "time_ms": sbook.get("ts_ms"), "last_update_id": sbook.get("last_update_id"),
                             "source": "ws_native_l2"}
            else:
                book_view = self._book_view(snap.get("book"))
                if book_view is not None and stream_snap is not None:
                    book_view = {**book_view, "source": "rest_snapshot"}
            out.update({
                "snapshot_ts_ms": snap.get("fetched_at_ms"),
                "fetch_latency_ms": snap.get("fetch_latency_ms"),
                "candles": ticks[-bars:],
                "ticker": snap.get("ticker"),
                "book_view": book_view,
                "book_ticker": snap.get("book_ticker"),
                "derivatives": feats.get("derivatives"),
                "cross": feats.get("cross"),
                "features": feats,
                "analysis_agents": analysis_agents,
                "proposals": proposals,
                "decision": decision,
                "risk": verdict,
                "agents": registry_with_status(feats, proposals),
                "errors": snap.get("errors", []),
                "optional_errors": snap.get("optional_errors", []),
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            })
            opened_pos = None
            if execute:
                opened_pos = self._maybe_execute(out, feats, cfg)
            out["executed_position"] = opened_pos
        except Exception as exc:  # never crash a scan because of one symbol
            out["error"] = f"{type(exc).__name__}: {exc}"
            out["features"] = {"ok": False, "dq": {"status": "INVALID", "flags": ["ANALYSIS_ERROR"], "confidence": 0.0}}
            out["decision"] = {"side": "NO_TRADE", "action": "FLAT", "confidence": 0.0, "rationale_codes": ["ANALYSIS_ERROR"],
                               "votes": [], "weights": {}, "regime": "UNKNOWN", "supporters": 0, "opponents": 0}
            out["risk"] = {"approved": False, "action": "REJECT", "rejects": ["ANALYSIS_ERROR"], "qty": 0.0,
                           "notional_usd": 0.0, "rr_net": None, "ev_r": None}
            out["proposals"] = []
            out["agents"] = registry_with_status(None, [])
            out["analysis_agents"] = []
            log(f"analyze {symbol} failed: {exc}")
        return out

    def _book_view(self, book: dict | None) -> dict | None:
        if not book:
            return None
        return {"bids": book.get("bids", [])[:12], "asks": book.get("asks", [])[:12],
                "time_ms": book.get("time_ms"), "last_update_id": book.get("last_update_id")}

    def _live_mid(self, symbol: str) -> float | None:
        """Live streaming mid price, only when the stream feed is HEALTHY."""
        if self.market_runtime is None:
            return None
        try:
            ss = self.market_runtime.symbol_snapshot(symbol)
            if ss.get("feed_status") == "HEALTHY":
                mid = (ss.get("book") or {}).get("mid")
                if mid:
                    return float(mid)
        except Exception:
            return None
        return None

    def stream_status(self) -> dict:
        """WebSocket stream + storage status for the API/UI. Never claims streaming when off."""
        if self.market_runtime is not None:
            try:
                return json_safe(self.market_runtime.status())
            except Exception as exc:
                return {"enabled": True, "running": False, "overall_status": "DISCONNECTED",
                        "data_mode": "OFFLINE", "label": "STREAM ERROR", "error": f"{type(exc).__name__}: {exc}",
                        "symbols": [], "symbols_summary": {}, "storage": {"status": "UNKNOWN"},
                        "dropped_events": 0, "latency_ms": {}}
        scfg = self.cfg.get("stream", {}) or {}
        return {
            "enabled": bool(scfg.get("enabled", False)),
            "running": False,
            "overall_status": "DISCONNECTED",
            "data_mode": "OFFLINE",
            "label": "STREAM OFF - REST FALLBACK",
            "source": "rest_snapshot",
            "venue": "BINANCE", "market_type": "PERP_USDT",
            "symbols": [], "symbols_summary": {},
            "connector": {"state": "NOT_STARTED"},
            "storage": {"status": "DISABLED"},
            "queue": {"depth": 0, "maxsize": 0, "dropped_by_consumer": 0},
            "dropped_events": 0, "latency_ms": {},
            "book_resync_total": 0, "sequence_gap_total": 0,
            "note": "Streaming runtime is not running. REST snapshot path is active; this is NOT live streaming.",
        }

    def stream_symbol(self, symbol: str) -> dict:
        symbol = symbol.upper().strip()
        if self.market_runtime is not None:
            try:
                return json_safe(self.market_runtime.symbol_snapshot(symbol))
            except Exception as exc:
                return {"symbol": symbol, "mode": "OFFLINE", "feed_status": "DISCONNECTED",
                        "error": f"{type(exc).__name__}: {exc}", "book": None, "features": None,
                        "flow_now": None, "recent_trades": [], "reasons": ["STREAM_ERROR"]}
        return {"symbol": symbol, "mode": "OFFLINE", "data_mode": "STREAM_OFF", "running": False,
                "feed_status": "DISCONNECTED", "reasons": ["STREAM_OFF"], "book": None, "features": None,
                "flow_now": None, "recent_trades": [], "dropped_events": 0,
                "label": "STREAM OFF - REST FALLBACK"}

    def reliability_status(self, replay: dict | None = None) -> dict:
        """Phase 5 reliability/observability report (never claims HEALTHY without evidence)."""
        if self.market_runtime is not None:
            try:
                return json_safe(self.market_runtime.reliability(replay=replay))
            except Exception as exc:
                return {"overall": "UNKNOWN", "label": "SYSTEM UNKNOWN",
                        "error": f"{type(exc).__name__}: {exc}", "subsystems": {}, "blockers": [],
                        "accounting": {}, "note": "Reliability report failed; treat the system as UNKNOWN."}
        return {"overall": "UNKNOWN", "label": "SYSTEM UNKNOWN", "subsystems": {},
                "blockers": ["stream_runtime_not_started"], "accounting": {},
                "note": ("Stream runtime is not running, so no live reliability measurements exist. "
                         "REST fallback path only.")}

    def storage_status(self) -> dict:
        if self.market_runtime is not None:
            try:
                return json_safe(self.market_runtime.storage_status())
            except Exception as exc:
                return {"status": "ERROR", "error": f"{type(exc).__name__}: {exc}"}
        return {"status": "DISABLED", "note": "Storage is disabled (stream runtime not started)."}

    def _maybe_execute(self, analysis: dict, feats: dict, cfg: dict) -> dict | None:
        if not cfg.get("paper", {}).get("auto_trade", False):
            return None
        verdict = analysis.get("risk") or {}
        decision = analysis.get("decision") or {}
        if not verdict.get("approved"):
            return None
        symbol = analysis["symbol"]
        bar_ts = feats.get("last_bar_close_ts") or feats.get("last_bar_ts") or now_ms()
        pos = self.broker.open_position(verdict, decision, symbol, int(bar_ts))
        if pos:
            self.opened_log.insert(0, {
                "ts_ms": now_ms(), "symbol": symbol, "side": pos["side"], "qty": pos["qty"],
                "entry": pos["entry"], "stop": pos["stop"], "target": pos["target"],
                "notional": pos["notional"], "confidence": pos["confidence"],
            })
            self.opened_log = self.opened_log[:50]
            self.store.record_audit("PAPER_AUTO_ENTRY", self.opened_log[0])
        return pos

    # ------------------------------------------------------------- scan
    def scan_once(self, execute_paper: bool | None = None, wait: bool = True) -> dict | None:
        locked = self._scan_lock.acquire(blocking=wait)
        if not locked:
            return self.last_scan
        try:
            t0 = time.perf_counter()
            cfg = self.cfg
            market = cfg.get("market", {})
            watchlist = [s.upper() for s in market.get("watchlist", ["BTCUSDT"])]
            interval = market.get("interval", "5m")
            bars = int(market.get("bars", 300))
            self.last_scan_started_ms = now_ms()
            if execute_paper is None:
                execute_paper = bool(cfg.get("paper", {}).get("auto_trade", True))
            # fetch snapshots in parallel (bounded to protect 5.8 GB RAM machine)
            snaps: dict[str, dict | None] = {}
            errors: list[str] = []

            def fetch(sym: str):
                return sym, self.client.snapshot(sym, interval, bars)

            with ThreadPoolExecutor(max_workers=2) as pool:
                for sym, snap in pool.map(fetch, watchlist):
                    snaps[sym] = snap
            marks = {}
            for sym, snap in snaps.items():
                if snap:
                    mp = self._live_mid(sym) or mark_price(snap)
                    if mp:
                        marks[sym] = mp
            closed = self.broker.mark_prices(marks) if marks else []
            # analyze each symbol, execute paper sequentially (single-writer risk state)
            analyses = []
            for sym in watchlist:
                snap = snaps.get(sym)
                if not snap or not snap.get("candles"):
                    err = {"symbol": sym, "interval": interval, "error": "no market data (all sources failed)",
                           "features": {"ok": False, "dq": {"status": "INVALID", "flags": ["NO_DATA"], "confidence": 0.0}},
                           "decision": {"side": "NO_TRADE", "action": "FLAT", "confidence": 0.0,
                                        "rationale_codes": ["NO_DATA"], "regime": "UNKNOWN", "votes": [], "weights": {}},
                           "risk": {"approved": False, "action": "REJECT", "rejects": ["NO_DATA"], "qty": 0.0,
                                    "notional_usd": 0.0},
                           "proposals": [], "analysis_agents": [], "agents": registry_with_status(None, []),
                           "candles": [], "ticker": None, "features_raw": None, "latency_ms": 0.0}
                    analyses.append(err)
                    errors.append(f"{sym}: no market data")
                    continue
                a = self.analyze_symbol(sym, interval, bars, execute=execute_paper and not self.broker.state.get("kill_switch"),
                                        snapshot=snap)
                analyses.append(a)
                if a.get("error"):
                    errors.append(f"{sym}: {a['error']}")
                dec = a.get("decision") or {}
                verdict = a.get("risk") or {}
                with self._state_lock:
                    self.recent_verdicts.insert(0, {
                        "ts_ms": now_ms(), "symbol": sym, "side": dec.get("side", "NO_TRADE"),
                        "confidence": dec.get("confidence", 0.0), "regime": dec.get("regime"),
                        "action": verdict.get("action", "REJECT"),
                        "rejects": verdict.get("rejects", []),
                        "council_codes": dec.get("rationale_codes", []),
                        "entry": verdict.get("entry"), "stop": verdict.get("stop"), "target": verdict.get("target"),
                        "qty": verdict.get("qty"), "rr_net": verdict.get("rr_net"), "ev_r": verdict.get("ev_r"),
                        "price": (a.get("features") or {}).get("price"),
                    })
                    self.recent_verdicts = self.recent_verdicts[:120]
            account = self.broker.account_snapshot()
            duration = round((time.perf_counter() - t0) * 1000.0, 1)
            scan = {
                "ts_ms": now_ms(),
                "interval": interval,
                "duration_ms": duration,
                "symbols": watchlist,
                "analyses": analyses,
                "summary": [_condense_analysis(a) for a in analyses],
                "account": account,
                "closed_trades": closed,
                "opened_positions": [a.get("executed_position") for a in analyses if a.get("executed_position")],
                "errors": errors,
                "data_sources": self.client.source_status(),
                "stream": self.stream_status(),
                "mode": "PAPER",
                "live_locked": True,
            }
            with self._state_lock:
                self.last_scan = scan
                self.scan_count += 1
                self.scan_errors = errors
            try:
                self.store.record_equity(account)
                self.store.record_scan({
                    "ts_ms": scan["ts_ms"], "duration_ms": duration, "symbols": watchlist,
                    "decisions": {c["symbol"]: {"side": c["side"], "confidence": c["confidence"],
                                                 "risk": c["risk_action"], "rejects": c["risk_rejects"]}
                                  for c in scan["summary"]},
                    "opened": len(scan["opened_positions"]), "closed": len(closed),
                    "errors": errors,
                })
            except Exception as exc:
                log(f"store write failed: {exc}")
            return scan
        except Exception as exc:
            log(f"scan failed: {exc}")
            self.scan_errors = [f"scan: {exc}"]
            return self.last_scan
        finally:
            self._scan_lock.release()

    def _loop(self) -> None:
        # small delay so a request can observe startup, then scan and repeat
        interval_sec = float(self.cfg.get("market", {}).get("scan_interval_sec", 20))
        first = True
        while not self._stop.is_set():
            try:
                self.scan_once()
            except Exception as exc:
                log(f"scan loop error: {exc}")
            if first:
                first = False
            self._stop.wait(interval_sec)

    # ------------------------------------------------------------- API payloads
    def state(self) -> dict:
        with self._state_lock:
            scan = self.last_scan
        account = self.broker.account_snapshot()
        risk_cfg = self.cfg.get("risk", {})
        return json_safe({
            "app": {"name": APP_NAME, "version": APP_VERSION, "package_version": __version__,
                    "mode": "PAPER", "live_locked": True, "started_at_ms": self.started_at_ms,
                    "uptime_sec": round((now_ms() - self.started_at_ms) / 1000.0, 1)},
            "scan": {
                "running": bool(self._scan_lock.locked()),
                "count": self.scan_count,
                "last_ts_ms": scan["ts_ms"] if scan else None,
                "last_duration_ms": scan["duration_ms"] if scan else None,
                "interval_sec": self.cfg.get("market", {}).get("scan_interval_sec", 20),
                "scan_interval": self.cfg.get("market", {}).get("interval", "5m"),
                "errors": self.scan_errors,
                "started_at_ms": self.last_scan_started_ms,
            },
            "watchlist": self.cfg.get("market", {}).get("watchlist", []),
            "auto_trade_paper": bool(self.cfg.get("paper", {}).get("auto_trade", False)),
            "summary": scan["summary"] if scan else [],
            "account": account,
            "positions": self.broker.positions_list(),
            "trades": self.broker.trades_list(100),
            "recent_verdicts": self.recent_verdicts[:40],
            "opened_log": self.opened_log[:30],
            "data_sources": self.client.source_status(),
            "stream": self.stream_status(),
            "storage": self.storage_status(),
            "agents_registry": AGENT_REGISTRY,
            "risk_limits": risk_limits_for_ui(self.cfg),
            "challenge": ch.tracker(account, self.cfg),
            "equity_curve": self.store.equity_curve(300),
            "recent_audits": self.store.recent_audits(30),
            "safety": {
                "live_locked": True,
                "exchange_keys_loaded": False,
                "order_placement_enabled": False,
                "paper_only": True,
                "disclaimer": ("Paper/research build. No exchange keys. No real orders. "
                               "Not financial advice. Backtests and paper results are not live results."),
            },
            "config_public": {"risk": risk_cfg, "paper": self.cfg.get("paper", {}),
                              "market": self.cfg.get("market", {}), "challenge": self.cfg.get("challenge", {}),
                              "backtest": self.cfg.get("backtest", {}), "stream": self.cfg.get("stream", {})},
        })

    def cached_analysis(self, symbol: str) -> dict:
        """Return the latest full analysis for a symbol from the last scan (no extra network calls)."""
        symbol = symbol.upper()
        with self._state_lock:
            scan = self.last_scan
        if not scan:
            return {"ok": False, "symbol": symbol, "error": "No scan completed yet. Wait a few seconds or press Scan."}
        for a in scan.get("analyses", []):
            if a.get("symbol") == symbol:
                out = dict(a)
                out.pop("candles", None)
                out.pop("book_view", None)
                out["ok"] = True
                out["scan_ts_ms"] = scan.get("ts_ms")
                return json_safe(out)
        return {"ok": False, "symbol": symbol, "error": "Symbol is not in the watchlist."}

    def market(self, symbol: str = "BTCUSDT", interval: str = "5m", bars: int = 300) -> dict:
        symbol = symbol.upper()
        interval = interval if interval in INTERVALS else "5m"
        bars = max(60, min(1500, int(bars)))
        a = self.analyze_symbol(symbol, interval, bars, execute=False)
        a.pop("agents", None)
        return json_safe(a)

    def backtest(self, symbol: str = "BTCUSDT", interval: str = "5m", bars: int = 800,
                 fees_bps: float | None = None, slippage_bps: float | None = None,
                 risk_pct: float | None = None, allow_short: bool = True) -> dict:
        symbol = symbol.upper()
        interval = interval if interval in INTERVALS else "5m"
        bars = max(150, min(1500, int(bars)))
        candles = self.client.binance_klines(symbol, interval, bars, ttl=30.0)
        if not candles:
            return json_safe({"ok": False, "error": "Could not load historical candles for this symbol.", "label": "BACKTEST - NOT LIVE"})
        candles = closed_candles(candles)
        result = run_backtest(candles, self.cfg, symbol=symbol, interval=interval,
                              fees_bps=fees_bps, slippage_bps=slippage_bps, risk_pct=risk_pct,
                              allow_short=allow_short)
        self.store.record_audit("BACKTEST_RUN", {
            "symbol": symbol, "interval": interval, "bars": len(candles),
            "fees_bps": fees_bps, "slippage_bps": slippage_bps, "risk_pct": risk_pct,
            "return_pct": result.get("total_return_pct"), "trades": result.get("trades"),
        })
        return json_safe(result)

    def paper_reset(self, starting_equity: float | None = None) -> dict:
        snap = self.broker.reset(starting_equity)
        self.recent_verdicts = []
        return json_safe(snap)

    def close_position(self, position_id: str) -> dict:
        positions = {p["id"]: p for p in self.broker.positions_list()}
        pos = positions.get(position_id)
        if not pos:
            return {"ok": False, "error": "position not found"}
        price = pos.get("mark") or pos["entry"]
        trade = self.broker.close_manual(position_id, price, "MANUAL")
        return json_safe({"ok": True, "trade": trade})

    def kill_switch(self, active: bool) -> dict:
        if active:
            marks = {}
            with self._state_lock:
                scan = self.last_scan
            if scan:
                for a in scan.get("analyses", []):
                    mp = (a.get("features") or {}).get("price")
                    if mp:
                        marks[a["symbol"]] = mp
            if not marks:
                marks = {p["symbol"]: (p.get("mark") or p["entry"]) for p in self.broker.positions_list()}
            res = self.broker.activate_kill_switch(marks)
            self.store.record_audit("KILL_SWITCH", {"active": True, "closed": len(res["closed_trades"])})
            return json_safe({"ok": True, "kill_switch": True, "closed_trades": res["closed_trades"],
                              "account": self.broker.account_snapshot()})
        snap = self.broker.reset_kill_switch()
        return json_safe({"ok": True, "kill_switch": False, "account": snap})

    def set_auto_trade(self, enabled: bool) -> dict:
        self.cfg.setdefault("paper", {})["auto_trade"] = bool(enabled)
        self.store.record_audit("CONFIG_CHANGE", {"auto_trade_paper": bool(enabled), "ts": now_ms()})
        return {"ok": True, "auto_trade_paper": bool(enabled)}

    def challenge_payload(self) -> dict:
        return json_safe(ch.full_payload(self.cfg, self.broker.account_snapshot()))

    def research_catalog(self) -> dict:
        from .research import RESEARCH_CALC_VERSION, RESEARCH_SCHEMA_VERSION
        from .research.contracts import FEATURE_CATALOG
        from .research.strategies import MTF_TIMEFRAMES, STRATEGY_SPECS
        return json_safe({
            "ok": True,
            "schema_version": RESEARCH_SCHEMA_VERSION,
            "calc_version": RESEARCH_CALC_VERSION,
            "feature_catalog": FEATURE_CATALOG,
            "strategies": [
                {"strategy_id": s.strategy_id, "name": s.name, "version": s.version,
                 "required_data": s.required_data, "eligible_regimes": s.eligible_regimes,
                 "stop_loss_logic": s.stop_loss_logic, "take_profit_logic": s.take_profit_logic,
                 "time_exit_bars": s.time_exit_bars}
                for s in STRATEGY_SPECS.values()
            ],
            "mtf_timeframes": list(MTF_TIMEFRAMES),
            "note": "Catalog only; strategies are research candidates, never guaranteed profitable.",
        })

    def research_readiness(self) -> dict:
        from .research.execution_readiness import readiness_assessment
        st = self.stream_status() if self.market_runtime is not None else None
        return json_safe(readiness_assessment(st))

    def research_portfolio(self) -> dict:
        from .research.portfolio import analyze_portfolio
        acct = self.broker.account_snapshot()
        return json_safe(analyze_portfolio(self.broker.positions_list(), float(acct.get("equity") or 0.0)))

    def research_challenge_sim(self, params: dict | None = None) -> dict:
        from .research.portfolio import simulate_challenge
        p = dict(params or {})
        allowed = ("start_capital_usd", "target_capital_usd", "trades", "win_rate", "reward_risk",
                   "risk_per_trade_pct", "fees_bps_rt", "slippage_bps_rt", "funding_bps_per_trade",
                   "leverage", "max_drawdown_limit_pct", "runs", "seed")
        kwargs = {k: p[k] for k in allowed if k in p and p[k] is not None}
        if "runs" in kwargs:
            kwargs["runs"] = max(100, min(10000, int(kwargs["runs"])))
        if "trades" in kwargs:
            kwargs["trades"] = max(1, min(1000, int(kwargs["trades"])))
        return json_safe(simulate_challenge(**kwargs))

    def research_overview(self, symbol: str = "BTCUSDT", interval: str = "15m", bars: int = 240) -> dict:
        """Compute a live/historical read-only research snapshot (features, regime, MTF, strategies, council)."""
        from .research.contracts import ExecutionMode
        from .research.council import evaluate_strategy_council
        from .research.features import compute_feature_vector
        from .research.orderflow import detect_absorption_and_liquidity
        from .research.regime import bayesian_regime_filter, classify_regime
        from .research.strategies import evaluate_all_strategies, multi_timeframe_analysis
        sym = symbol.upper()
        try:
            klines = self.client.binance_klines(sym, interval, limit=min(max(bars, 80), 600))
            candles = closed_candles(klines, now_ms())
        except Exception as exc:
            return {"ok": False, "error": f"Failed to fetch public candles: {type(exc).__name__}: {exc}",
                    "data_mode": ExecutionMode.HISTORICAL.value}
        if len(candles) < 35:
            return {"ok": False, "error": "Insufficient closed candles", "bars": len(candles),
                    "data_mode": ExecutionMode.HISTORICAL.value}
        # Optional healthy live stream overlay for L2 book / trade flow only
        bids = asks = None
        dq_status = "OK"
        age_ms = None
        data_mode = ExecutionMode.HISTORICAL.value
        source = "binance_rest_klines"
        if self.market_runtime is not None:
            ss = self.market_runtime.symbol_snapshot(sym)
            if ss.get("feed_status") == "HEALTHY" and (ss.get("book") or {}).get("valid"):
                bids = ss["book"].get("bids")
                asks = ss["book"].get("asks")
                age_ms = ss.get("feed_age_ms")
                data_mode = ExecutionMode.PAPER.value
                source = "binance_klines+live_public_l2"
        fv = compute_feature_vector(candles, symbol=sym, data_mode=data_mode, source=source, bids=bids, asks=asks)
        feats = fv.get("features") or {}
        reg = classify_regime(candles, book_features=feats.get("order_book"), symbol=sym, data_mode=data_mode)
        rets = [math.log(float(candles[i]["close"]) / float(candles[i - 1]["close"]))
                for i in range(1, len(candles)) if float(candles[i - 1]["close"]) > 0 and float(candles[i]["close"]) > 0]
        bayes_reg = bayesian_regime_filter(rets[-120:])
        mtf = multi_timeframe_analysis(candles, timeframes=("15m", "1h", "4h") if interval in ("1m", "3m", "5m", "15m") else (interval,),
                                     symbol=sym, data_mode=data_mode)
        strats = evaluate_all_strategies({"candles": candles, "features": feats, "regime": reg, "source": source},
                                         symbol=sym, data_mode=data_mode)
        council = evaluate_strategy_council(strats, regime=reg.get("regime", "RANGE"), data_quality=dq_status,
                                            data_age_ms=age_ms, mtf_disagreements=mtf.get("disagreements"),
                                            symbol=sym, data_mode=data_mode, as_of_ts_ms=fv.get("as_of_ts_ms"))
        absorption = detect_absorption_and_liquidity([], symbol=sym, data_mode=data_mode)
        return json_safe({
            "ok": True,
            "symbol": sym,
            "interval": interval,
            "bars": len(candles),
            "data_mode": data_mode,
            "mode_label": f"{data_mode} - NOT LIVE EXECUTION",
            "features": fv,
            "regime": reg,
            "regime_bayesian_candidate": bayes_reg,
            "mtf": mtf,
            "strategies": [s.to_dict() for s in strats],
            "council": council,
            "absorption": absorption,
            "readiness": self.research_readiness(),
        })

    # ------------------------------------------- Phase 14.2 order-flow research
    RESEARCH_QUALITY_DEFAULT = {"min_quality": 0.60, "max_age_ms": 30_000,
                                "max_group_age_ms": 90_000, "min_groups": 2}

    def _mcp_event_store(self):
        """Shared MarketDataStore used by the Order Flow MCP runtime (no duplicate storage)."""
        rt = self.orderflow_runtime
        if rt is not None:
            st = getattr(rt, "store", None) or getattr(rt, "_store", None)
            if st is not None:
                return st
        ref = getattr(self, "_orderflow_store_ref", None)
        if ref is not None:
            return ref
        if self.market_runtime is not None:
            return getattr(self.market_runtime, "store", None)
        return None

    def _orderflow_brief(self) -> dict:
        st = self.orderflow_status() or {}
        return {
            "enabled": bool(st.get("enabled", False)),
            "running": bool(st.get("running", False)),
            "status": st.get("status"),
            "provider_state": st.get("provider_state"),
            "generated_at_ms": st.get("generated_at_ms"),
        }

    def _research_fused(self, symbol: str = "BTCUSDT", *, limit: int = 4000,
                        with_price_context: bool = True,
                        config: dict | None = None) -> dict:
        """Read stored MCP events for one symbol and fuse features (no caching)."""
        from .research.orderflow_features import fuse_orderflow_features
        from .research.orderflow_strategies import merge_strategy_config
        sym = (symbol or "BTCUSDT").upper().strip()
        t0 = time.perf_counter()
        cfg = merge_strategy_config(config)
        quality_cfg = cfg.get("quality") or dict(self.RESEARCH_QUALITY_DEFAULT)
        events: list = []
        store = self._mcp_event_store()
        store_meta: dict = {"available": store is not None, "returned": 0, "error": None}
        if store is not None:
            try:
                # Make buffered events visible to DuckDB reads (bounded flush, no drop).
                if hasattr(store, "flush"):
                    store.flush(2.0)
                lim = max(50, min(int(limit or 4000), 8000))
                events = store.query_events(symbol=sym, limit=lim, order="desc") or []
                store_meta["returned"] = len(events)
            except Exception as exc:
                store_meta["error"] = f"{type(exc).__name__}: {exc}"
        candles = None
        pc_meta: dict = {"available": False, "bars": 0, "source": "binance_klines_context", "error": None,
                         "cached": False}
        if with_price_context:
            cache = getattr(self, "_research_kline_cache", None)
            if cache is None:
                cache = {}
                self._research_kline_cache = cache
            hit = cache.get(sym)
            now_c = now_ms()
            if hit is not None and now_c - hit[0] < 20_000:
                candles = hit[1]
                pc_meta.update({"available": bool(candles), "bars": len(candles) if candles else 0,
                                "cached": True})
            else:
                try:
                    klines = self.client.binance_klines(sym, "5m", limit=150)
                    candles = closed_candles(klines, now_c)
                    cache[sym] = (now_c, candles)
                    pc_meta["available"] = bool(candles)
                    pc_meta["bars"] = len(candles) if candles else 0
                except Exception as exc:
                    pc_meta["error"] = f"{type(exc).__name__}: {exc}"
        st = self.orderflow_status() or {}
        running = bool(st.get("running", False))
        pstate = str(st.get("provider_state") or "").upper()
        provider_connected = running and pstate not in ("", "DISCONNECTED", "ERROR", "STOPPED", "NOT_ENABLED")
        now = now_ms()
        fused = fuse_orderflow_features(
            sym, events, now_ms_=now, candles=candles,
            provider_connected=provider_connected, config=quality_cfg,
        )
        fused["read_meta"] = {
            "store": store_meta,
            "price_context": pc_meta,
            "provider_running": running,
            "provider_state": pstate or None,
            "events_store_returned": len(events),
            "events_mcp_used": fused.get("source_events"),
            "calc_latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "quality_config": dict(quality_cfg),
        }
        return fused

    def _research_mode_fields(self, fused: dict) -> dict:
        return {
            "research_only": True,
            "live_authorized": "UNREACHABLE",
            "order_execution": False,
            "data_mode": fused.get("data_mode"),
            "mode_label": fused.get("mode_label"),
            "symbol": fused.get("symbol"),
            "as_of_ts_ms": fused.get("as_of_ts_ms"),
            "reference_price": fused.get("reference_price"),
            "feature_version": fused.get("feature_version"),
            "calc_latency_ms": (fused.get("read_meta") or {}).get("calc_latency_ms"),
            "feature_calc_ms": (fused.get("timings_ms") or {}).get("total"),
            "provider": self._orderflow_brief(),
        }

    def research_features(self, symbol: str = "BTCUSDT", *, limit: int = 4000,
                          config: dict | None = None) -> dict:
        """Phase 14.2: fused order-flow features + metadata + quality (read-only)."""
        from .research.orderflow_features import (
            FEATURE_CATALOG, OF_FEATURE_VERSION, PROXY_FEATURES, INFERRED_FEATURES,
        )
        fused = self._research_fused(symbol, limit=limit, config=config)
        feats = fused.get("features") or {}
        meta = {k: FEATURE_CATALOG[k] for k in feats if k in FEATURE_CATALOG}
        out = {
            "ok": bool(fused.get("ok")),
            **self._research_mode_fields(fused),
            "feature_catalog_version": OF_FEATURE_VERSION,
            "feature_count": len(feats),
            "confirmed_feature_count": len(fused.get("confirmed_features") or []),
            "inferred_feature_count": len(fused.get("inferred_features") or []),
            "proxy_feature_count": len(fused.get("proxy_features") or []),
            "classification_note": "INFERRED/PROXY features are model estimates, not confirmed facts.",
            "features": feats,
            "feature_metadata": meta,
            "feature_group": fused.get("feature_group"),
            "availability": fused.get("availability"),
            "missing_groups": fused.get("missing_groups"),
            "stale_groups": fused.get("stale_groups"),
            "inferred_features": fused.get("inferred_features"),
            "proxy_features": fused.get("proxy_features"),
            "confirmed_features": fused.get("confirmed_features"),
            "missing_catalog_features": sorted(k for k in feats if k not in FEATURE_CATALOG),
            "quality": fused.get("quality"),
            "group_meta": fused.get("group_meta"),
            "timings_ms": fused.get("timings_ms"),
            "source_events": fused.get("source_events"),
            "read_meta": fused.get("read_meta"),
            "provenance": fused.get("provenance"),
            "error": None,
        }
        if not fused.get("ok"):
            out["note"] = "No normalized MCP events for this symbol in shared storage."
        return json_safe(out)

    def research_regime(self, symbol: str = "BTCUSDT", *, limit: int = 4000,
                        config: dict | None = None) -> dict:
        """Phase 14.2: extended 12-label order-flow regime classification."""
        from .research.contracts import ExecutionMode
        from .research.orderflow_strategies import merge_strategy_config
        from .research.regime import classify_orderflow_regime
        cfg = merge_strategy_config(config)
        fused = self._research_fused(symbol, limit=limit, config=cfg)
        q = fused.get("quality") or {}
        mode = fused.get("data_mode") or "UNAVAILABLE"
        reg = classify_orderflow_regime(
            fused.get("features") or {}, group_meta=fused.get("group_meta"),
            data_quality=q.get("status"), quality_score=q.get("score"),
            symbol=fused.get("symbol") or symbol,
            data_mode=ExecutionMode.PAPER if mode in ("LIVE_PUBLIC", "PAPER") else ExecutionMode.HISTORICAL,
            as_of_ts_ms=fused.get("as_of_ts_ms"),
        )
        return json_safe({
            "ok": bool(fused.get("ok")),
            **self._research_mode_fields(fused),
            "regime": reg.get("regime"),
            "confidence": reg.get("confidence"),
            "probability_note": reg.get("probability_note"),
            "supporting_features": reg.get("supporting_features"),
            "conflicting_features": reg.get("conflicting_features"),
            "explanation_codes": reg.get("explanation_codes"),
            "dimensions": reg.get("dimensions"),
            "data_quality": {"score": q.get("score"), "status": q.get("status"),
                             "valid_for_signal": q.get("valid_for_signal"),
                             "warnings": q.get("warnings") or []},
            "regime_detail": reg,
            "feature_count": len(fused.get("features") or {}),
            "read_meta": fused.get("read_meta"),
            "error": None,
        })

    def research_strategies(self, symbol: str = "BTCUSDT", *, limit: int = 4000,
                            config: dict | None = None) -> dict:
        """Phase 14.2: evaluate 12 versioned research strategy hypotheses."""
        from .research.orderflow_strategies import (
            ORDERFLOW_STRATEGY_SPECS, STRATEGY_ENGINE_VERSION, evaluate_orderflow_strategies,
            merge_strategy_config, strategy_catalog,
        )
        cfg = merge_strategy_config(config)
        t0 = time.perf_counter()
        fused = self._research_fused(symbol, limit=limit, config=cfg)
        from .research.regime import classify_orderflow_regime
        q = fused.get("quality") or {}
        mode = fused.get("data_mode") or "UNAVAILABLE"
        from .research.contracts import ExecutionMode
        reg = classify_orderflow_regime(
            fused.get("features") or {}, group_meta=fused.get("group_meta"),
            data_quality=q.get("status"), quality_score=q.get("score"),
            symbol=fused.get("symbol") or symbol,
            data_mode=ExecutionMode.PAPER if mode in ("LIVE_PUBLIC", "PAPER") else ExecutionMode.HISTORICAL,
            as_of_ts_ms=fused.get("as_of_ts_ms"),
        )
        signals = evaluate_orderflow_strategies(fused, reg, config=cfg, now_ms=now_ms())
        return json_safe({
            "ok": bool(fused.get("ok")),
            **self._research_mode_fields(fused),
            "strategy_engine_version": STRATEGY_ENGINE_VERSION,
            "threshold_set_version": cfg.get("version"),
            "regime": reg.get("regime"),
            "regime_confidence": reg.get("confidence"),
            "quality": {"score": q.get("score"), "status": q.get("status"),
                        "valid_for_signal": q.get("valid_for_signal"),
                        "warnings": q.get("warnings") or []},
            "catalog": strategy_catalog(),
            "thresholds": {k: cfg.get(k) for k in ("version", "quality", "cost_bps_rt",
                                                    "min_reward_risk", "max_confidence")},
            "strategy_thresholds": {sid: {k: (cfg.get(sid) or {}).get(k) for k in (cfg.get(sid) or {})}
                                    for sid in ORDERFLOW_STRATEGY_SPECS},
            "candidate_count": sum(1 for s in signals if s.get("status") == "CANDIDATE"),
            "strategies": signals,
            "calculation_latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "note": "Research hypotheses only. Scores are uncalibrated and not win probabilities.",
            "error": None,
        })

    def research_signals(self, symbol: str = "BTCUSDT", *, limit: int = 4000,
                         config: dict | None = None) -> dict:
        """Phase 14.2: strategy council verdict over order-flow candidate signals."""
        from .research.orderflow_strategies import (
            COUNCIL_WRAPPER_VERSION, STRATEGY_ENGINE_VERSION, evaluate_research_pipeline,
            merge_strategy_config, signal_is_expired,
        )
        cfg = merge_strategy_config(config)
        t0 = time.perf_counter()
        fused = self._research_fused(symbol, limit=limit, config=cfg)
        res = evaluate_research_pipeline(fused, now_ms=now_ms(), config=cfg)
        now = now_ms()
        signals = res["signals"]
        expired = [s["strategy_id"] for s in signals if signal_is_expired(s, now)]
        council = res["council"]
        return json_safe({
            "ok": bool(fused.get("ok")),
            **self._research_mode_fields(fused),
            "strategy_engine_version": STRATEGY_ENGINE_VERSION,
            "council_version": COUNCIL_WRAPPER_VERSION,
            "threshold_set_version": cfg.get("version"),
            "regime": res["regime"].get("regime"),
            "regime_confidence": res["regime"].get("confidence"),
            "verdict": council.get("verdict"),
            "direction": council.get("direction"),
            "council": council,
            "signals": signals,
            "candidate_signals": [s for s in signals if s.get("status") == "CANDIDATE"],
            "rejected_signals": [s for s in signals if s.get("status") != "CANDIDATE"],
            "expired_strategy_ids": expired,
            "expired": bool(expired),
            "quality": fused.get("quality"),
            "calculation_latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "note": ("Research only; LIVE_AUTHORIZED=UNREACHABLE; no order execution. "
                     "NO_TRADE/INSUFFICIENT_DATA are valid outcomes."),
            "error": None,
        })

    def research_data_quality(self, symbol: str = "BTCUSDT", *, limit: int = 4000,
                              config: dict | None = None) -> dict:
        """Phase 14.2: data-quality gate, freshness, provider and feed health."""
        from .research.orderflow_features import GROUP_REQUIRED_TOOLS, OF_FEATURE_VERSION
        fused = self._research_fused(symbol, limit=limit, config=config)
        q = fused.get("quality") or {}
        pstatus = self.orderflow_status() or {}
        sym_health = None
        try:
            syms = pstatus.get("symbols")
            sym_u = (fused.get("symbol") or symbol).upper()
            if isinstance(syms, dict):
                sym_health = syms.get(sym_u)
            elif isinstance(syms, list):
                sym_health = next((s for s in syms if isinstance(s, dict) and
                                   str(s.get("symbol") or "").upper() == sym_u), None)
            if isinstance(sym_health, dict):
                sym_health = {k: v for k, v in sym_health.items() if k not in ("tools", "last_tools")}
        except Exception:
            sym_health = None
        return json_safe({
            "ok": True,
            **self._research_mode_fields(fused),
            "feature_catalog_version": OF_FEATURE_VERSION,
            "quality": q,
            "valid_for_signal": bool(q.get("valid_for_signal")),
            "quality_gate": {
                "min_quality": q.get("min_quality"),
                "score": q.get("score"),
                "passed": bool(q.get("valid_for_signal")),
                "warnings": q.get("warnings") or [],
                "missing_groups": q.get("missing_groups") or [],
                "stale_groups": q.get("stale_groups") or [],
                "errors": q.get("errors") or [],
            },
            "group_availability": fused.get("availability"),
            "group_meta": fused.get("group_meta"),
            "required_tools": GROUP_REQUIRED_TOOLS,
            "missing_groups": fused.get("missing_groups"),
            "stale_groups": fused.get("stale_groups"),
            "symbol_feed_health": sym_health,
            "provider_status": pstatus,
            "storage": fused.get("read_meta", {}).get("store"),
            "events_used": fused.get("source_events"),
            "timings_ms": fused.get("timings_ms"),
            "read_meta": fused.get("read_meta"),
            "note": ("Data mode labels: LIVE_PUBLIC (fresh + provider connected), HISTORICAL (stored/old), "
                     "REPLAY, SYNTHETIC, PAPER, UNAVAILABLE. Missing data is never zero-filled."),
            "error": None,
        })

    # --------------------------------------------------- Phase 14.4 evidence
    def evidence_status(self) -> dict:
        """Phase 14.4: read-only evidence factory status (no fabricated values)."""
        from .data.evidence_factory import collect_ops_status
        return json_safe(collect_ops_status())

    def evidence_readiness(self, symbol: str | None = None) -> dict:
        """Phase 14.4: per-symbol / per-strategy data readiness classification."""
        from .data.evidence_factory import collect_ops_status, READINESS_CLASSIFIER_VERSION, READINESS_STATUSES
        st = collect_ops_status()
        if symbol:
            sym = symbol.upper()
            ps = (st.get("per_symbol") or {}).get(sym)
            return json_safe({
                "ok": bool(st.get("ok")), "symbol": sym, "status": st.get("status"),
                "readiness": ps, "classifier_version": READINESS_CLASSIFIER_VERSION,
                "allowed_statuses": list(READINESS_STATUSES),
                "provider_health": st.get("provider_health"), "resources": st.get("resources"),
                "research_only": True, "live_authorized": "UNREACHABLE",
                "note": "Readiness thresholds are configurable defaults, not proven laws.",
            })
        return json_safe({
            "ok": bool(st.get("ok")), "status": st.get("status"),
            "readiness": st.get("readiness"), "per_symbol": st.get("per_symbol"),
            "classifier_version": READINESS_CLASSIFIER_VERSION,
            "allowed_statuses": list(READINESS_STATUSES),
            "research_only": True, "live_authorized": "UNREACHABLE",
        })

    def evidence_datasets(self) -> dict:
        """Phase 14.4: evidence store dataset inventory (manifest-backed)."""
        from .data.evidence_factory import collect_ops_status
        st = collect_ops_status()
        return json_safe({
            "ok": bool(st.get("ok")), "evidence_root": st.get("evidence_root"),
            "dataset": st.get("dataset"), "data_mode": st.get("data_mode"),
            "note": st.get("note"), "research_only": True, "live_authorized": "UNREACHABLE",
        })

    def llm_review(self, symbol: str | None = None) -> dict:
        """Offline narrative review. Uses YQ_LLM_CMD if set; never runs in the hot path."""
        with self._state_lock:
            scan = self.last_scan
        if not scan:
            return {"ok": False, "error": "No scan yet."}
        analysis = None
        if symbol:
            for a in scan["analyses"]:
                if a["symbol"] == symbol.upper():
                    analysis = a
                    break
        analysis = analysis or scan["analyses"][0]
        feats = analysis.get("features") or {}
        dec = analysis.get("decision") or {}
        verdict = analysis.get("risk") or {}
        book = feats.get("book") or {}
        deriv = feats.get("derivatives") or {}
        lines = [
            f"{analysis['symbol']} ({scan.get('interval', '5m')}): price {feats.get('price')}, regime {dec.get('regime')}, "
            f"trend {feats.get('trend')}, RSI {feats.get('rsi')}, ATR {feats.get('atr_pct')}%.",
            f"Book: spread {book.get('spread_bps')} bps, OBI(5) {book.get('obi5')}, microprice dev {book.get('micro_dev_bps')} bps. "
            f"Flow: CVD slope {feats.get('cvd_slope')}. Funding APR {deriv.get('funding_apr_pct')}%, OI change {deriv.get('oi_change_pct')}%.",
            f"Signal Council: {dec.get('side')} confidence {dec.get('confidence')} ({', '.join(dec.get('rationale_codes') or [])}).",
            f"Risk Engine: {verdict.get('action')} {verdict.get('rejects') or verdict.get('rationale_codes') or ''}.",
            "This is a rule-based summary. It is not advice and it cannot guarantee any result.",
        ]
        narrative = " ".join(lines)
        source = "rule_based"
        cmd = os.environ.get("YQ_LLM_CMD")
        if cmd:
            try:
                prompt = ("Review this paper-trading analysis in 4 short sentences. Do not give financial advice "
                          "or predict prices. Data:\n" + narrative)
                proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=25, shell=True)
                if proc.returncode == 0 and proc.stdout.strip():
                    narrative = proc.stdout.strip()[:2000]
                    source = "external_llm_command"
            except Exception as exc:
                narrative += f" [LLM hook failed: {type(exc).__name__}]"
        return {"ok": True, "source": source, "symbol": analysis["symbol"], "narrative": narrative,
                "note": "LLM review is offline-only and never sends orders."}

    # ------------------------------------------------------------- order flow MCP
    def _binance_mid_for_conflict(self, symbol: str) -> dict:
        """Return Binance stream mid + feed status for conflict detection only."""
        if self.market_runtime is None:
            return {"status": "DISABLED", "mid": None}
        try:
            ss = self.market_runtime.symbol_snapshot(symbol)
            return {"status": ss.get("feed_status", "UNKNOWN"),
                    "mid": (ss.get("book") or {}).get("mid")}
        except Exception:
            return {"status": "ERROR", "mid": None}

    def start_orderflow(self, cfg: dict | None = None, store=None):
        """Start the Order Flow MCP runtime (shares the existing store; no duplicate runtime)."""
        from .providers.orderflow_mcp.runtime import OrderFlowRuntime
        if self.orderflow_runtime is not None:
            return self.orderflow_runtime
        of_cfg = cfg or self.orderflow_config or {}
        shared_store = store if store is not None else (self.market_runtime.store if self.market_runtime is not None else None)
        rt = OrderFlowRuntime(
            of_cfg, store=shared_store,
            binance_mid_provider=self._binance_mid_for_conflict,
        )
        rt.start()
        self.orderflow_runtime = rt
        self._orderflow_store_ref = shared_store if shared_store is not None else getattr(rt, "_store", None)
        return rt

    def stop_orderflow(self) -> None:
        rt = self.orderflow_runtime
        self.orderflow_runtime = None
        if rt is not None:
            try:
                rt.stop()
            except Exception as exc:
                log(f"orderflow runtime stop failed: {exc}")

    def orderflow_status(self) -> dict:
        """Order Flow MCP status for /api/orderflow/status and the Ops Center."""
        if self.orderflow_runtime is None:
            return {"enabled": bool(self.orderflow_config.get("enabled", False)),
                    "running": False, "status": "NOT_ENABLED",
                    "provider_state": "DISCONNECTED",
                    "note": "Order Flow MCP runtime is not started (config/orderflow.json enabled=false or start_loop=false)."}
        try:
            return json_safe(self.orderflow_runtime.status())
        except Exception as exc:
            return {"enabled": True, "running": False, "status": "ERROR",
                    "error": f"{type(exc).__name__}: {exc}"}

    def shutdown(self) -> None:
        self._stop.set()
        try:
            self.stop_orderflow()
        except Exception:
            pass
        if self.market_runtime is not None and self._owns_runtime:
            try:
                self.market_runtime.stop()
            except Exception as exc:
                log(f"stream runtime stop failed: {exc}")
        try:
            self.store.record_audit("APP_SHUTDOWN", {"ts": now_ms()})
        except Exception:
            pass
