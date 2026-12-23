#!/usr/bin/env python
"""Phase 14.1 — bounded real benchmark of the Order Flow MCP runtime.

Uses the real local MCP server (read-only public market data). Measures actual
process CPU/RAM, events/sec, request latency, queue depth and storage latency.
Writes reports/phase14_1/BENCHMARK.json. Never fabricates measurements.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))

import psutil  # noqa: E402

from yq.core import load_config  # noqa: E402
from yq.providers.orderflow_mcp.config import load_orderflow_config  # noqa: E402
from yq.providers.orderflow_mcp.runtime import OrderFlowRuntime  # noqa: E402
from yq.storage import MarketDataStore  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Bounded real Order Flow MCP benchmark")
    ap.add_argument("--seconds", type=float, default=45.0)
    ap.add_argument("--symbols", default="BTC,ETH,SOL")
    ap.add_argument("--endpoint", default=os.environ.get("ORDERFLOW_MCP_URL", "http://127.0.0.1:3333/mcp"))
    ap.add_argument("--health-url", default=os.environ.get("ORDERFLOW_MCP_HEALTH_URL", "http://127.0.0.1:3333/health"))
    ap.add_argument("--out", default=os.path.join(ROOT, "reports", "phase14_1", "BENCHMARK.json"))
    args = ap.parse_args()

    syms = [f"{s.strip().upper()}USDT" for s in args.symbols.split(",") if s.strip()]
    cfg = load_orderflow_config()
    cfg["enabled"] = True
    cfg["endpoint"] = args.endpoint
    cfg["health_endpoint"] = args.health_url
    for p in cfg["pairs"]:
        p["enabled"] = p["symbol"] in syms
    cfg["tools"] = {
        "get_market_snapshot": {"enabled": True, "interval_sec": 4.0},
        "get_order_book": {"enabled": True, "interval_sec": 8.0},
        "get_derivatives": {"enabled": True, "interval_sec": 12.0},
        "get_liquidations": {"enabled": True, "interval_sec": 12.0},
    }
    cfg["global_tools"] = {"scan_markets": {"enabled": True, "interval_sec": 8.0}}
    cfg["tool_args"] = {
        "get_market_snapshot": {"wait_seconds": 1},
        "get_order_book": {"depth": 20, "wait_seconds": 1},
        "get_derivatives": {"history_minutes": 30, "wait_seconds": 1},
        "get_liquidations": {"wait_seconds": 1},
    }
    cfg["scan_wait_seconds"] = 0
    cfg["max_requests_per_sec"] = 4.0
    cfg["max_concurrency"] = 4
    cfg["watch_on_connect"] = True
    cfg["conflict_threshold_bps"] = 50.0

    tmp = tempfile.mkdtemp(prefix="yq-orderflow-bench-")
    store_cfg = {**dict((load_config().get("stream") or {}).get("storage") or {}),
                 "batch_size": 50, "flush_interval_ms": 400, "raw_enabled": False}
    store = MarketDataStore(root=Path(tmp) / "m", cfg=store_cfg, start_writer=True)
    rt = OrderFlowRuntime(cfg, store=store)
    proc = psutil.Process()
    proc.cpu_percent(interval=None)
    samples = []
    t0 = time.monotonic()
    rt.start()
    try:
        while time.monotonic() - t0 < args.seconds:
            time.sleep(1.0)
            st = rt.status()
            tot = st.get("totals") or {}
            samples.append({
                "t_s": round(time.monotonic() - t0, 1),
                "events": tot.get("events", 0), "stored": tot.get("stored", 0),
                "requests": tot.get("requests", 0), "tool_calls": tot.get("tool_calls", 0),
                "invalid": tot.get("invalid", 0), "provider_errors": tot.get("provider_errors", 0),
                "queue_depth": (st.get("queue") or {}).get("depth", 0),
                "cpu_pct": proc.cpu_percent(interval=None),
                "ram_mb": round(proc.memory_info().rss / (1024 * 1024), 1),
                "provider_state": st.get("provider_state"),
                "conflicts": st.get("conflict_count", 0),
            })
        final = rt.status()  # snapshot before stop so provider state is the live state
    finally:
        rt.stop(timeout=8.0)
        try:
            store.flush(timeout=5.0)
        except Exception:
            pass
        store_status = store.get_storage_status()
        store.stop(timeout=5.0)

    duration = round(time.monotonic() - t0, 2)
    tot = final.get("totals") or {}
    events = int(tot.get("events") or 0)
    cpus = [s["cpu_pct"] for s in samples if s["cpu_pct"] is not None]
    rams = [s["ram_mb"] for s in samples if s["ram_mb"] is not None]
    lat = (final.get("provider") or {}).get("latency_ms") or {}
    symbol_stats = {}
    for sym, s in (final.get("symbols") or {}).items():
        if not s.get("enabled"):
            continue
        symbol_stats[sym] = {
            "status": s.get("status"), "events": s.get("events"), "stored": s.get("stored"),
            "errors": s.get("errors"), "quality_score": s.get("quality_score"),
            "freshness_ms": s.get("freshness_ms"),
            "coverage": {k: {"count": v.get("count"), "last_latency_ms": v.get("last_latency_ms")}
                         for k, v in (s.get("coverage") or {}).items()},
            "metrics": {k: s.get("metrics", {}).get(k) for k in
                        ("price", "spread_bps", "open_interest", "funding_8h_pct")},
        }
    per_tool = {k: {"count": v.get("count"), "last_latency_ms": v.get("last_latency_ms"),
                    "errors": v.get("errors")}
                for k, v in ((final.get("provider") or {}).get("tool_metrics") or {}).items()}
    report = {
        "phase": "14.1", "kind": "ORDERFLOW_MCP_REAL_BENCHMARK",
        "checked_at_ms": int(time.time() * 1000), "endpoint": args.endpoint,
        "duration_s": duration, "symbols": syms,
        "live_connectivity": "VERIFIED" if (events > 0 and any(s.get("provider_state") == "CONNECTED" for s in samples)) else "BLOCKED",
        "provider_state_at_stop": final.get("provider_state"),
        "events": events, "events_per_sec": round(events / max(duration, 0.001), 3),
        "stored_events": int(tot.get("stored") or 0),
        "storage_rejected": int(tot.get("storage_rejected") or 0),
        "provider_errors": int(tot.get("provider_errors") or 0),
        "invalid": int(tot.get("invalid") or 0),
        "duplicates": int(tot.get("duplicates") or 0),
        "dropped_queue": int((final.get("queue") or {}).get("dropped") or 0),
        "requests": int(tot.get("requests") or 0),
        "tool_calls": int(tot.get("tool_calls") or 0),
        "reconnects": (final.get("provider") or {}).get("reconnects"),
        "conflict_count": final.get("conflict_count"),
        "cpu_pct": {"mean": round(sum(cpus) / len(cpus), 2) if cpus else None,
                    "max": round(max(cpus), 2) if cpus else None, "samples": len(cpus)},
        "ram_mb": {"mean": round(sum(rams) / len(rams), 1) if rams else None,
                   "max": round(max(rams), 1) if rams else None, "samples": len(rams)},
        "queue_depth": {"max": max((s["queue_depth"] for s in samples), default=0),
                        "mean": round(sum(s["queue_depth"] for s in samples) / len(samples), 2) if samples else 0},
        "request_latency_ms": lat,
        "per_tool": per_tool,
        "per_symbol": symbol_stats,
        "storage": {
            "status": store_status.get("status"),
            "events_written": store_status.get("events_written"),
            "raw_written": store_status.get("raw_written"),
            "files": store_status.get("files"),
            "dropped_events": store_status.get("dropped_events"),
            "write_latency_ms": store_status.get("write_latency_ms"),
        },
        "samples": samples[:: max(1, len(samples) // 30)],
        "notes": ["Bounded real public-data run against the local order-flow-mcp server (127.0.0.1:3333, read-only).",
                  "CPU/RAM are psutil measurements of the benchmark process.",
                  "Storage root was a temporary directory; benchmark data is not part of the repository."],
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"[bench] connectivity={report['live_connectivity']} duration={duration}s events={events} "
          f"events_per_sec={report['events_per_sec']} stored={report['stored_events']} "
          f"cpu_mean={report['cpu_pct']['mean']}% ram_max={report['ram_mb']['max']}MB "
          f"requests={report['requests']} errors={report['provider_errors']}")
    for sym, s in symbol_stats.items():
        print(f"[bench] {sym}: status={s['status']} events={s['events']} price={s['metrics'].get('price')} "
              f"spread_bps={s['metrics'].get('spread_bps')}")
    print(f"[bench] report: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
