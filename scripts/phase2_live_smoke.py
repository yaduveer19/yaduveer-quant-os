"""Phase 2 opt-in live public-data smoke test + measurement (read-only, time-limited).

Connects to official Binance USD-M Futures PUBLIC WebSocket routes and the public
REST depth snapshot endpoint. It never places orders and uses only public data.
No API keys are read or needed. Run from the project root:

    .venv/Scripts/python.exe scripts/phase2_live_smoke.py --seconds 30

Writes a JSON result to docs/PHASE2_SMOKE_RESULTS.json and prints it.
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
    return {k: m.get(k) for k in ("count", "p50_ms", "p95_ms", "p99_ms", "min_ms", "max_ms", "mean_ms")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--no-cleanup", action="store_true")
    args = ap.parse_args()
    duration = max(5.0, min(90.0, float(args.seconds)))

    cfg = load_config()
    stream_cfg = cfg["stream"]
    symbols = [s.upper() for s in stream_cfg.get("symbols", [])][: int(stream_cfg.get("max_symbols", 6))]
    stream_cfg["symbols"] = symbols
    stream_cfg["max_symbols"] = len(symbols)
    stream_cfg["storage"] = {**stream_cfg.get("storage", {}), "enabled": True, "raw_enabled": True}
    smoke_dir = Path(tempfile.mkdtemp(prefix="yq-phase2-smoke-"))
    store_root = smoke_dir / "market"

    proc = psutil.Process(os.getpid())
    proc.cpu_percent(None)
    vm = psutil.virtual_memory()
    result: dict = {
        "label": "LIVE PUBLIC STREAM SMOKE (read-only, no orders, no keys)",
        "started_at_ms": int(time.time() * 1000),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_logical": psutil.cpu_count(logical=True),
            "ram_total_gb": round(vm.total / (1024 ** 3), 2),
        },
        "config": {
            "symbols": symbols, "duration_sec": duration,
            "depth_stream": stream_cfg.get("depth_stream"), "trade_stream": stream_cfg.get("trade_stream"),
            "mark_price_stream": stream_cfg.get("mark_price_stream"),
            "book_ticker_stream": stream_cfg.get("book_ticker_stream"),
            "queue_maxsize": stream_cfg.get("queue_maxsize"),
            "book_max_levels": stream_cfg.get("book_max_levels"),
            "storage": {k: stream_cfg["storage"].get(k) for k in
                        ("batch_size", "flush_interval_ms", "queue_maxsize", "compression", "raw_enabled")},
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
                "healthy": sum(1 for s in subs.values() if s["feed_status"] == "HEALTHY"),
                "healthy_symbols": sorted(k for k, s in subs.items() if s["feed_status"] == "HEALTHY"),
                "overall_status": st["overall_status"],
            })
            time.sleep(1.0)
        elapsed = round(time.monotonic() - t0, 2)
        status = rt.status()
        snapshots = {sym: rt.symbol_snapshot(sym) for sym in symbols}
        storage = rt.storage_status()
        time.sleep(1.0)  # let final batch flush
        storage = rt.storage_status()
    finally:
        rt.stop()
        store_after_stop = rt.storage_status() if rt.store is not None else storage

    # ---- summary of live stream
    sums = status.get("symbols_summary", {})
    per_symbol = {}
    for sym in symbols:
        s = sums.get(sym, {})
        snap = snapshots.get(sym, {})
        per_symbol[sym] = {
            "feed_status": s.get("feed_status"), "reasons": s.get("reasons"),
            "book_status": s.get("book_status"), "best_bid": s.get("best_bid"),
            "best_ask": s.get("best_ask"), "mid": s.get("mid"), "spread_bps": s.get("spread_bps"),
            "microprice": s.get("microprice"), "obi_20": s.get("obi_20"),
            "levels_bid": s.get("levels_bid"), "levels_ask": s.get("levels_ask"),
            "last_update_id": s.get("last_update_id"), "events": s.get("events"),
            "trades": (snap.get("flow") or {}).get("trade_count_total"),
            "buy_volume_60s": s.get("buy_volume"), "sell_volume_60s": s.get("sell_volume"),
            "delta_60s": s.get("trade_delta"), "cvd": s.get("cvd"),
            "feed_age_ms": s.get("feed_age_ms"), "dropped_events": s.get("dropped_events"),
            "sequence_gaps": s.get("sequence_gaps"), "book_resyncs": s.get("book_resyncs"),
            "mark_px": s.get("mark_px"), "funding_rate": s.get("funding_rate"),
            "calc_version": (snap.get("features") or {}).get("calc_version"),
            "provenance": (snap.get("provenance") or {}),
        }
    healthy_now = [sym for sym, s in sums.items() if s.get("feed_status") == "HEALTHY"]
    totals = (status.get("dq") or {}).get("totals", {})
    lat = status.get("latency_ms", {})
    events = int(totals.get("events", 0))
    conn = status.get("connector", {})
    conns = conn.get("connections", {})
    ws_messages = int(conn.get("messages_received", 0))
    cpu_vals = [x["cpu_pct"] for x in samples if x.get("cpu_pct") is not None]
    rss_vals = [x["rss_mb"] for x in samples]
    queue_vals = [x["queue_depth"] for x in samples]
    result.update({
        "duration_sec": elapsed,
        "live_stream": {
            "overall_status": status.get("overall_status"),
            "data_mode": status.get("data_mode"), "label": status.get("label"),
            "connector_state": conn.get("state"),
            "connections": {k: {kk: v.get(kk) for kk in
                                ("state", "stream_count", "messages", "reconnects", "errors", "last_error")}
                            for k, v in conns.items()},
            "symbols_healthy_at_end": healthy_now,
            "healthy_fraction_of_samples": round(
                sum(1 for x in samples if x["healthy"] == len(symbols)) / max(1, len(samples)), 3),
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
            "queue": status.get("queue"),
            "max_queue_depth_observed": max(queue_vals) if queue_vals else 0,
            "latency_ms": {k: _pct(lat.get(k)) for k in
                           ("feed_exchange_to_receive", "processing", "exchange_ts_delay")},
            "per_symbol": per_symbol,
            "data_level": "aggregated L2 (depth@100ms) + aggTrade + markPrice@1s + bookTicker; not L3",
        },
        "storage": {
            "status": storage.get("status"),
            "schema_version": storage.get("schema_version"),
            "events_written": storage.get("events_written"),
            "raw_written": storage.get("raw_written"),
            "duplicates_ignored": storage.get("duplicates_ignored"),
            "dropped_events": storage.get("dropped_events"),
            "errors": storage.get("errors"),
            "files": storage.get("files"),
            "dataset_bytes": storage.get("dataset_bytes"),
            "dataset_mb": round((storage.get("dataset_bytes") or 0) / (1024 ** 2), 3),
            "bytes_per_event": round((storage.get("bytes_written") or 0) / max(1, storage.get("events_written") or 1), 1),
            "batches": storage.get("batches"),
            "write_latency_ms": _pct(storage.get("write_latency_ms")),
            "queue": storage.get("queue"),
            "disk_free_mb": (storage.get("disk") or {}).get("free_mb"),
            "recovery": storage.get("recovery"),
            "events_written_after_stop": store_after_stop.get("events_written"),
        },
        "resources": {
            "process_rss_mb_mean": round(sum(rss_vals) / len(rss_vals), 2) if rss_vals else None,
            "process_rss_mb_peak": max(rss_vals) if rss_vals else None,
            "process_cpu_pct_mean": round(sum(cpu_vals) / len(cpu_vals), 2) if cpu_vals else None,
            "process_cpu_pct_peak": max(cpu_vals) if cpu_vals else None,
            "samples": len(samples),
            "note": "Process CPU percent from psutil (single process; can exceed 100 on multi-core).",
        },
    })

    # ---- replay determinism from what was just recorded
    try:
        reader = MarketDataStore(root=store_root, cfg={}, start_writer=False)
        try:
            recorded = sum(1 for _ in reader.replay_dataset(symbols=symbols))
            r1 = ReplayEngine(reader, feature_sample_limit=5).run(symbols=symbols, dataset_label="live-smoke")
            r2 = ReplayEngine(reader, feature_sample_limit=5).run(symbols=symbols, dataset_label="live-smoke")
            result["replay"] = {
                "label": r1.get("label"), "mode": r1.get("mode"), "source": r1.get("source"),
                "recorded_events": recorded, "events_replayed": r1.get("events_replayed"),
                "by_type": r1.get("by_type"),
                "digest_run1": r1.get("feature_digest_sha256"),
                "digest_run2": r2.get("feature_digest_sha256"),
                "deterministic": r1.get("feature_digest_sha256") == r2.get("feature_digest_sha256"),
                "wall_duration_ms_run1": r1.get("wall_duration_ms"),
                "feature_snapshots": r1.get("feature_snapshots"),
                "book_sequence_gaps": r1.get("book_sequence_gaps"),
                "book_resync_requests": r1.get("book_resync_requests"),
                "trade_sequence_gaps": r1.get("trade_sequence_gaps"),
                "invalid_events": r1.get("invalid_events"),
                "missing_timestamp_events": r1.get("missing_timestamp_events"),
                "final_book_status": {s: (b or {}).get("status") for s, b in (r1.get("final_books") or {}).items()},
                "final_book_valid": {s: (b or {}).get("valid") for s, b in (r1.get("final_books") or {}).items()},
            }
        finally:
            reader.stop()
    except Exception as exc:  # replay measurement must not hide the live result
        result["replay"] = {"error": f"{type(exc).__name__}: {exc}"}

    result["finished_at_ms"] = int(time.time() * 1000)
    result["smoke_dir"] = str(smoke_dir)
    out_path = ROOT / "docs" / "PHASE2_SMOKE_RESULTS.json"
    out_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, indent=2, default=str))
    if not args.no_cleanup:
        shutil.rmtree(smoke_dir, ignore_errors=True)
    return 0 if healthy_now else 2


if __name__ == "__main__":
    raise SystemExit(main())
