"""Phase 14.2 — resource and latency benchmark on the actual laptop.

Measures CPU/RAM (psutil), feature calculation rate, per-feature/group and
pipeline p50/p95/p99 latency, MCP request latency, storage write latency and
concurrent multi-symbol feature calculation using the real captured MCP events
from reports/phase14_2/CAPTURED_MCP_EVENTS.json.

Writes reports/phase14_2/BENCHMARK.json. Research only.
"""
from __future__ import annotations

import copy
import json
import shutil
import statistics
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

OUT_DIR = ROOT / "reports" / "phase14_2"
CAPTURE = OUT_DIR / "CAPTURED_MCP_EVENTS.json"
LIVE = OUT_DIR / "LIVE_RESEARCH.json"


def _pct(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    idx = (len(s) - 1) * q
    lo = int(idx)
    hi = min(lo + 1, len(s) - 1)
    frac = idx - lo
    return round(s[lo] * (1 - frac) + s[hi] * frac, 4)


def _summary(vals: list[float]) -> dict:
    if not vals:
        return {"n": 0}
    return {
        "n": len(vals), "mean": round(statistics.fmean(vals), 4),
        "min": round(min(vals), 4), "max": round(max(vals), 4),
        "p50": _pct(vals, 0.50), "p95": _pct(vals, 0.95), "p99": _pct(vals, 0.99),
    }


class _ResourceSampler:
    def __init__(self, interval: float = 0.05):
        import psutil
        self.psutil = psutil
        self.proc = psutil.Process()
        self.proc.cpu_percent(interval=None)
        self.interval = interval
        self.cpu: list[float] = []
        self.rss_mb: list[float] = []
        self.sys_ram_pct: list[float] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.cpu.append(float(self.proc.cpu_percent(interval=None)))
                self.rss_mb.append(self.proc.memory_info().rss / (1024 * 1024))
                self.sys_ram_pct.append(float(self.psutil.virtual_memory().percent))
            except Exception:
                pass
            self._stop.wait(self.interval)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *a):
        self._stop.set()
        self._thread.join(timeout=2.0)

    def report(self) -> dict:
        return {
            "cpu_pct_avg": round(statistics.fmean(self.cpu), 2) if self.cpu else None,
            "cpu_pct_max": round(max(self.cpu), 2) if self.cpu else None,
            "rss_mb_avg": round(statistics.fmean(self.rss_mb), 2) if self.rss_mb else None,
            "rss_mb_max": round(max(self.rss_mb), 2) if self.rss_mb else None,
            "system_ram_pct_avg": round(statistics.fmean(self.sys_ram_pct), 2) if self.sys_ram_pct else None,
            "system_ram_pct_max": round(max(self.sys_ram_pct), 2) if self.sys_ram_pct else None,
            "samples": len(self.cpu),
        }


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    result: dict = {
        "phase": "14.2", "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "research_only": True, "live_authorized": "UNREACHABLE",
        "hardware_note": "Measured on the user's local Windows laptop via psutil (process RSS/CPU + system RAM).",
    }
    try:
        import psutil
        from yq.research.orderflow_features import fuse_orderflow_features
        from yq.research.orderflow_strategies import evaluate_research_pipeline
        from yq.storage import MarketDataStore
    except Exception as exc:
        result["ok"] = False
        result["error"] = f"{type(exc).__name__}: {exc}"
        (OUT_DIR / "BENCHMARK.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
        print(result["error"])
        return 1

    vm = psutil.virtual_memory()
    cpu_info = {"logical_cpus": psutil.cpu_count(logical=True), "physical_cpus": psutil.cpu_count(logical=False)}
    result["system"] = {
        "platform": sys.platform, "python": sys.version.split()[0],
        "cpu": cpu_info, "ram_total_gb": round(vm.total / (1024 ** 3), 2),
        "ram_available_gb": round(vm.available / (1024 ** 3), 2),
    }
    if not CAPTURE.exists():
        result["ok"] = False
        result["error"] = f"Missing real captured events: {CAPTURE} (run scripts/phase14_2_live_research.py first)"
        (OUT_DIR / "BENCHMARK.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
        print(result["error"])
        return 1
    cap = json.loads(CAPTURE.read_text(encoding="utf-8"))
    events = cap.get("events") or []
    if not events:
        result["ok"] = False
        result["error"] = "Captured event file contains no events"
        (OUT_DIR / "BENCHMARK.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
        print(result["error"])
        return 1
    fixed_now = max(int(e.get("receive_ts_ms") or e.get("exchange_ts_ms") or 0) for e in events) + 1000
    result["input_dataset"] = {
        "source": "reports/phase14_2/CAPTURED_MCP_EVENTS.json (real local MCP server capture)",
        "events": len(events), "symbol": cap.get("symbol"), "captured_at_utc": cap.get("captured_at_utc"),
    }

    # Warm-up (excluded from results).
    for _ in range(5):
        fuse_orderflow_features("BTCUSDT", events, now_ms_=fixed_now, symbol_events_are_mcp=True,
                                provider_connected=True)

    # 1) Single-symbol feature calculation latency/rate.
    N_FEAT = 300
    lat_feat: list[float] = []
    group_lat: dict[str, list[float]] = {}
    feat_counts = []
    with _ResourceSampler() as samp1:
        t_all = time.perf_counter()
        for _ in range(N_FEAT):
            t0 = time.perf_counter()
            f = fuse_orderflow_features("BTCUSDT", events, now_ms_=fixed_now,
                                        symbol_events_are_mcp=True, provider_connected=True)
            lat_feat.append((time.perf_counter() - t0) * 1000.0)
            for g, ms in (f.get("timings_ms") or {}).items():
                group_lat.setdefault(g, []).append(float(ms))
            feat_counts.append(len(f.get("features") or {}))
        total_s = time.perf_counter() - t_all
    res1 = samp1.report()
    result["feature_calculation"] = {
        "iterations": N_FEAT, "wall_s": round(total_s, 3),
        "calculations_per_second": round(N_FEAT / total_s, 2) if total_s > 0 else None,
        "latency_ms": _summary(lat_feat),
        "features_per_record": {"min": min(feat_counts), "max": max(feat_counts),
                                "avg": round(statistics.fmean(feat_counts), 2)},
        "per_group_feature_calc_ms_avg": {g: round(statistics.fmean(v), 4) for g, v in sorted(group_lat.items())},
        "per_group_feature_calc_ms_p95": {g: _pct(v, 0.95) for g, v in sorted(group_lat.items())},
        "resources": res1,
    }

    # 2) Strategy + council pipeline latency on the fused record.
    fused = fuse_orderflow_features("BTCUSDT", events, now_ms_=fixed_now,
                                    symbol_events_are_mcp=True, provider_connected=True)
    N_PIPE = 200
    lat_pipe: list[float] = []
    with _ResourceSampler() as samp2:
        t_all = time.perf_counter()
        for _ in range(N_PIPE):
            t0 = time.perf_counter()
            evaluate_research_pipeline(fused, now_ms=fixed_now, config={"cost_bps_rt": 14.0})
            lat_pipe.append((time.perf_counter() - t0) * 1000.0)
        total_pipe = time.perf_counter() - t_all
    result["strategy_council_pipeline"] = {
        "iterations": N_PIPE, "wall_s": round(total_pipe, 3),
        "evaluations_per_second": round(N_PIPE / total_pipe, 2) if total_pipe > 0 else None,
        "latency_ms": _summary(lat_pipe), "resources": samp2.report(),
    }

    # 3) Concurrent multi-symbol feature calculations.
    # Real BTC events cloned with symbol/source symbols for concurrency capacity only.
    syms = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT", "HYPEUSDT", "SUIUSDT"]
    cloned = {}
    for sym in syms:
        c = copy.deepcopy(events)
        for e in c:
            e["symbol"] = sym
        cloned[sym] = c
    concurrency = {}
    for workers in (4, 8):
        tasks = []
        for i in range(64):
            sym = syms[i % len(syms)]
            tasks.append((sym, cloned[sym]))
        lats: list[float] = []
        t0 = time.perf_counter()
        with _ResourceSampler() as sampc:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(_timed_fuse, sym, evs, fixed_now) for sym, evs in tasks]
                for fut in futs:
                    sym_done, _ms, _n = fut.result()
                    lats.append(_ms)
        wall = time.perf_counter() - t0
        concurrency[f"workers_{workers}"] = {
            "tasks": len(tasks), "symbols": len(syms), "wall_s": round(wall, 3),
            "calculations_per_second": round(len(tasks) / wall, 2) if wall > 0 else None,
            "latency_ms": _summary(lats), "resources": sampc.report(),
            "note": "8-symbol cloned events from real BTC capture; measures concurrent CPU throughput only.",
        }
    result["concurrent_multi_symbol"] = concurrency

    # 4) Storage write latency (temp store).
    tmpdir = tempfile.mkdtemp(prefix="yq142_bench_store_")
    try:
        st = MarketDataStore(root=tmpdir, cfg={"flush_interval_ms": 100, "min_file_bytes": 4096,
                                               "rotation_max_rows": 100000, "raw_enabled": False},
                             start_writer=True)
        enq: list[float] = []
        evs_write = (events * 4)[:500]
        for i, e in enumerate(evs_write):
            ev = dict(e)
            ev["event_id"] = f"{ev.get('event_id', 'ev')}-bench-{i}"
            t0 = time.perf_counter()
            st.write_event(ev)
            enq.append((time.perf_counter() - t0) * 1000.0)
        t_fl = time.perf_counter()
        st.flush(15.0)
        flush_s = time.perf_counter() - t_fl
        st.stop(timeout=5.0)
        result["storage_write"] = {
            "events_enqueued": len(evs_write),
            "enqueue_latency_ms": _summary(enq),
            "flush_wall_ms": round(flush_s * 1000.0, 2),
            "write_plus_flush_ms_per_event": round(flush_s * 1000.0 / max(len(evs_write), 1), 4),
            "storage_status": st.get_storage_status(),
        }
    except Exception as exc:
        result["storage_write"] = {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    # 5) MCP request latency (real local server).
    mcp_lat: dict[str, list[float]] = {}
    mcp_errors: list[str] = []
    try:
        from yq.providers.orderflow_mcp.client import OrderFlowMCPClient
        from yq.providers.orderflow_mcp.config import load_orderflow_config
        cfg = load_orderflow_config(overrides={
            "enabled": True, "transport": "http",
            "endpoint": "http://127.0.0.1:3333/mcp",
            "health_endpoint": "http://127.0.0.1:3333/health",
        })
        client = OrderFlowMCPClient(cfg)
        connected = client.connect()
        client.discover_tools()
        calls = [
            ("get_order_book", {"symbol": "BTC", "venue": "all", "market_type": "perp", "depth": 20, "wait_seconds": 2}),
            ("get_flow_series", {"symbol": "BTC", "venue": "all", "market_type": "perp", "wait_seconds": 2, "interval_seconds": 60, "bars": 60}),
            ("get_footprint", {"symbol": "BTC", "venue": "all", "market_type": "perp", "candles": 6, "max_rows": 24, "timeframe": "5m", "wait_seconds": 2}),
            ("get_volume_profile", {"symbol": "BTC", "venue": "all", "market_type": "perp", "rows": 40, "value_area_pct": 70, "wait_seconds": 2}),
            ("get_derivatives", {"symbol": "BTC", "venue": "all", "market_type": "perp", "history_minutes": 30, "wait_seconds": 2}),
            ("get_venue_comparison", {"symbol": "BTC", "venue": "all", "market_type": "perp", "wait_seconds": 2}),
        ]
        for name, args in calls:
            lats = []
            for _ in range(3):
                try:
                    t0 = time.perf_counter()
                    client.call_tool(name, args)
                    lats.append((time.perf_counter() - t0) * 1000.0)
                except Exception as exc:
                    mcp_errors.append(f"{name}: {type(exc).__name__}: {exc}")
            mcp_lat[name] = lats
            time.sleep(0.1)
        all_mcp = [v for v in mcp_lat.values() for v in v]
        result["mcp_request_latency"] = {
            "connected": bool(connected), "tools_discovered": len(client.tools or {}),
            "requests_per_tool": 3, "overall_ms": _summary(all_mcp),
            "per_tool_ms": {k: _summary(v) for k, v in mcp_lat.items() if v},
            "errors": mcp_errors,
            "client_health": client.health(),
        }
        client.close()
    except Exception as exc:
        result["mcp_request_latency"] = {"error": f"{type(exc).__name__}: {exc}"}

    # 6) Operational stats from live run for queue depth/dropped/stale/errors.
    if LIVE.exists():
        try:
            live = json.loads(LIVE.read_text(encoding="utf-8"))
            st = live.get("live_status") or {}
            result["operational_snapshot_from_live_run"] = {
                "queue": st.get("queue"), "totals": st.get("totals"),
                "conflict_count": st.get("conflict_count"),
                "capture_loop": live.get("capture_loop"),
                "source": "reports/phase14_2/LIVE_RESEARCH.json",
            }
        except Exception as exc:
            result["operational_snapshot_from_live_run"] = {"error": str(exc)}

    result["ok"] = True
    (OUT_DIR / "BENCHMARK.json").write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "feature_calcs_per_sec": result["feature_calculation"]["calculations_per_second"],
        "feature_latency_ms": result["feature_calculation"]["latency_ms"],
        "pipeline_latency_ms": result["strategy_council_pipeline"]["latency_ms"],
        "concurrency": {k: {"cps": v["calculations_per_second"], "p95": v["latency_ms"].get("p95")}
                        for k, v in result["concurrent_multi_symbol"].items()},
        "mcp_latency_ms": (result.get("mcp_request_latency") or {}).get("overall_ms"),
        "storage_enqueue_ms": (result.get("storage_write") or {}).get("enqueue_latency_ms"),
    }, indent=1, default=str))
    return 0


def _timed_fuse(sym, evs, now):
    from yq.research.orderflow_features import fuse_orderflow_features
    t0 = time.perf_counter()
    f = fuse_orderflow_features(sym, evs, now_ms_=now, symbol_events_are_mcp=True, provider_connected=True)
    return sym, (time.perf_counter() - t0) * 1000.0, len(f.get("features") or {})


if __name__ == "__main__":
    raise SystemExit(main())
