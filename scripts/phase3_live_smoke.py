"""Phase 3 opt-in live public-data smoke + benchmark (read-only, time-limited).

Connects to official Binance USD-M Futures PUBLIC WebSocket routes, the public
REST depth snapshot endpoint, and the public REST server time endpoint
(/fapi/v1/time). Never places orders; uses no API keys. Run from project root:

    .venv/Scripts/python.exe scripts/phase3_live_smoke.py --seconds 30

Writes JSON output to docs/PHASE3_SMOKE_RESULTS.json (or --out).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import psutil  # noqa: E402

from yq.core import load_config  # noqa: E402
from yq.market_runtime import MarketDataRuntime  # noqa: E402
from yq.replay import ReplayEngine  # noqa: E402
from yq.storage import MarketDataStore  # noqa: E402


def _pct(m: dict | None) -> dict:
    m = m or {}
    return {k: m.get(k) for k in ("count", "sufficient", "p50_ms", "p95_ms", "p99_ms", "min_ms", "max_ms", "mean_ms")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--book-ticker", choices=("on", "off"), default="on")
    ap.add_argument("--out", default=str(ROOT / "docs" / "PHASE3_SMOKE_RESULTS.json"))
    ap.add_argument("--no-cleanup", action="store_true")
    args = ap.parse_args()
    duration = max(5.0, min(120.0, float(args.seconds)))

    cfg = load_config()
    stream_cfg = cfg["stream"]
    symbols = [s.upper() for s in stream_cfg.get("symbols", [])][: int(stream_cfg.get("max_symbols", 6))]
    stream_cfg["symbols"] = symbols
    stream_cfg["max_symbols"] = len(symbols)
    stream_cfg["book_ticker_enabled"] = (args.book_ticker == "on")
    stream_cfg["storage"] = {**stream_cfg.get("storage", {}), "enabled": True, "raw_enabled": True}
    smoke_dir = Path(tempfile.mkdtemp(prefix="yq-phase3-smoke-"))
    store_root = smoke_dir / "market"

    proc = psutil.Process(os.getpid())
    proc.cpu_percent(None)
    vm = psutil.virtual_memory()
    result: dict = {
        "label": "PHASE 3 LIVE PUBLIC STREAM SMOKE (read-only, no orders, no keys)",
        "started_at_ms": int(time.time() * 1000),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_logical": psutil.cpu_count(logical=True),
            "ram_total_gb": round(vm.total / (1024 ** 3), 2),
        },
        "config": {
            "symbols": symbols,
            "duration_sec": duration,
            "book_ticker_enabled": stream_cfg["book_ticker_enabled"],
            "mark_price_enabled": stream_cfg.get("mark_price_enabled", True),
            "latency_min_samples": stream_cfg.get("latency_min_samples"),
            "clock_sync": stream_cfg.get("clock_sync"),
            "storage": {k: stream_cfg["storage"].get(k) for k in
                        ("batch_size", "flush_interval_ms", "min_file_bytes", "rotation_max_rows",
                         "rotation_max_age_ms", "max_buffer_bytes", "max_buffer_rows",
                         "compression", "raw_enabled")},
        },
    }

    rt = MarketDataRuntime(cfg, store_root=str(store_root))
    t0 = time.monotonic()
    samples: list[dict] = []
    rt.start()
    try:
        rt.wait_until(lambda: sum(1 for s in rt.status()["symbols_summary"].values()
                                  if s["feed_status"] == "HEALTHY") >= max(1, len(symbols) // 2), 25.0)
        while time.monotonic() - t0 < duration:
            st = rt.status()
            subs = st.get("symbols_summary", {})
            samples.append({
                "t": round(time.monotonic() - t0, 2),
                "cpu_pct": proc.cpu_percent(None),
                "rss_mb": round(proc.memory_info().rss / (1024 ** 2), 2),
                "queue_depth": st["queue"]["depth"],
                "events_written": (st.get("storage") or {}).get("events_written", 0),
                "files": (st.get("storage") or {}).get("files", 0),
                "healthy": sum(1 for s in subs.values() if s["feed_status"] == "HEALTHY"),
                "overall_status": st["overall_status"],
            })
            time.sleep(1.0)
        elapsed = round(time.monotonic() - t0, 2)
        status = rt.status()
        storage_live = rt.storage_status()
    finally:
        rt.stop()
        storage_after_stop = rt.storage_status() if rt.store is not None else storage_live

    sums = status.get("symbols_summary", {})
    healthy_now = [sym for sym, s in sums.items() if s.get("feed_status") == "HEALTHY"]
    totals = (status.get("dq") or {}).get("totals", {})
    lat = status.get("latency_ms", {})
    conn = status.get("connector", {})
    conns = conn.get("connections", {})
    ws_messages = int(conn.get("messages_received", 0))
    events = int(totals.get("events", 0))
    cpu_vals = [x["cpu_pct"] for x in samples if x.get("cpu_pct") is not None]
    rss_vals = [x["rss_mb"] for x in samples]
    queue_vals = [x["queue_depth"] for x in samples]

    result.update({
        "duration_sec": elapsed,
        "live_stream": {
            "overall_status": status.get("overall_status"),
            "data_mode": status.get("data_mode"),
            "label": status.get("label"),
            "connector_state": conn.get("state"),
            "subscription_options": conn.get("subscription_options"),
            "connections": {k: {kk: v.get(kk) for kk in
                                ("state", "stream_count", "messages", "reconnects",
                                 "subscriptions_restored", "errors", "last_error")}
                            for k, v in conns.items()},
            "symbols_healthy_at_end": healthy_now,
            "ws_messages_received": ws_messages,
            "ws_messages_per_sec": round(ws_messages / elapsed, 2) if elapsed else None,
            "events_processed": events,
            "events_per_sec": round(events / elapsed, 2) if elapsed else None,
            "malformed_messages": int(totals.get("malformed_messages", 0)),
            "duplicate_messages": int(totals.get("duplicate_messages", 0)),
            "dropped_events": int(status.get("dropped_events", 0)),
            "queue_overflow": int(totals.get("queue_overflow", 0)),
            "sequence_gap_total": int(status.get("sequence_gap_total", 0)),
            "book_resync_total": int(status.get("book_resync_total", 0)),
            "max_queue_depth_observed": max(queue_vals) if queue_vals else 0,
            "clock": status.get("clock"),
            "latency_ms": {k: _pct(lat.get(k)) for k in
                           ("observed_event_age", "clock_corrected_one_way_delay",
                            "queue_delay", "processing", "storage_write",
                            "event_to_storage_write")},
            "per_symbol": {sym: {k: sums.get(sym, {}).get(k) for k in
                                 ("feed_status", "book_status", "best_bid", "best_ask",
                                  "spread_bps", "obi_20", "events", "sequence_gaps", "book_resyncs")}
                           for sym in symbols},
        },
        "storage_live": {
            "status": storage_live.get("status"),
            "events_written": storage_live.get("events_written"),
            "raw_written": storage_live.get("raw_written"),
            "files": storage_live.get("files"),
            "avg_file_bytes": storage_live.get("avg_file_bytes"),
            "buffers": storage_live.get("buffers"),
            "dropped_events": storage_live.get("dropped_events"),
            "errors": storage_live.get("errors"),
        },
        "storage_after_stop": {
            "status": storage_after_stop.get("status"),
            "schema_version": storage_after_stop.get("schema_version"),
            "events_written": storage_after_stop.get("events_written"),
            "raw_written": storage_after_stop.get("raw_written"),
            "duplicates_ignored": storage_after_stop.get("duplicates_ignored"),
            "dropped_events": storage_after_stop.get("dropped_events"),
            "errors": storage_after_stop.get("errors"),
            "files": storage_after_stop.get("files"),
            "dataset_bytes": storage_after_stop.get("dataset_bytes"),
            "dataset_mb": round((storage_after_stop.get("dataset_bytes") or 0) / (1024 ** 2), 3),
            "avg_file_bytes": storage_after_stop.get("avg_file_bytes"),
            "write_cycles": storage_after_stop.get("write_cycles"),
            "buffers": storage_after_stop.get("buffers"),
            "write_latency_ms": _pct(storage_after_stop.get("write_latency_ms")),
            "event_to_write_latency_ms": _pct(storage_after_stop.get("event_to_write_latency_ms")),
            "recovery": storage_after_stop.get("recovery"),
        },
        "resources": {
            "process_rss_mb_mean": round(sum(rss_vals) / len(rss_vals), 2) if rss_vals else None,
            "process_rss_mb_peak": max(rss_vals) if rss_vals else None,
            "process_cpu_pct_mean": round(sum(cpu_vals) / len(cpu_vals), 2) if cpu_vals else None,
            "process_cpu_pct_peak": max(cpu_vals) if cpu_vals else None,
            "samples": len(samples),
        },
    })

    # Replay determinism check over the newly recorded Phase 3 dataset
    try:
        reader = MarketDataStore(root=store_root, cfg={}, start_writer=False)
        try:
            recorded = sum(1 for _ in reader.replay_dataset(symbols=symbols))
            r1 = ReplayEngine(reader, feature_sample_limit=5).run(symbols=symbols, dataset_label="phase3-smoke")
            r2 = ReplayEngine(reader, feature_sample_limit=5).run(symbols=symbols, dataset_label="phase3-smoke")
            result["replay"] = {
                "label": r1.get("label"),
                "mode": r1.get("mode"),
                "source": r1.get("source"),
                "recorded_events": recorded,
                "events_replayed": r1.get("events_replayed"),
                "by_type": r1.get("by_type"),
                "digest_run1": r1.get("feature_digest_sha256"),
                "digest_run2": r2.get("feature_digest_sha256"),
                "deterministic": r1.get("feature_digest_sha256") == r2.get("feature_digest_sha256"),
                "wall_duration_ms_run1": r1.get("wall_duration_ms"),
                "feature_snapshots": r1.get("feature_snapshots"),
                "book_sequence_gaps": r1.get("book_sequence_gaps"),
                "book_resync_requests": r1.get("book_resync_requests"),
                "final_book_valid": {s: (b or {}).get("valid") for s, b in (r1.get("final_books") or {}).items()},
            }
        finally:
            reader.stop()
    except Exception as exc:
        result["replay"] = {"error": f"{type(exc).__name__}: {exc}"}

    result["finished_at_ms"] = int(time.time() * 1000)
    out_path = Path(args.out)
    out_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, indent=2, default=str))
    if not args.no_cleanup:
        shutil.rmtree(smoke_dir, ignore_errors=True)
    return 0 if healthy_now else 2


if __name__ == "__main__":
    raise SystemExit(main())
