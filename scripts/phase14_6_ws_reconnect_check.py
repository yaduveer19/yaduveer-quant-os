#!/usr/bin/env python
"""Phase 14.6 — live 2-minute public Binance WS reconnect verification.

Runs the Phase 14.5 hardened ``BinancePublicStreamCollector`` against public
Binance USD-M streams for a short window and records measured reconnect, queue,
gap, event-rate and RSS metrics. Read-only public data only; no API keys.
LIVE_AUTHORIZED = UNREACHABLE.

Usage:
  PYTHONPATH=python python scripts/phase14_6_ws_reconnect_check.py \
      --duration-sec 120 --output reports/phase14_6/ws_reconnect_check_2m.json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

import psutil  # noqa: E402

from yq import paths  # noqa: E402
from yq.data.evidence_factory import (  # noqa: E402
    BinancePublicStreamCollector,
    ParquetBatchWriter,
    utc_now_iso,
)

PHASE14_4_REFERENCE = {
    "source": "reports/phase14_4/soak_5m.json",
    "window_seconds": 307.805,
    "ws_connections": 2,
    "reconnects": 10,
    "reconnects_per_minute": round(10 / (307.805 / 60.0), 3),
    "events_per_sec": 1804.62,
    "queue_drops": 0,
    "depth_gaps": 2,
    "depth_resyncs": 8,
    "process_rss_mb_avg": 135.68,
    "process_rss_mb_peak": 222.2,
    "mcp_status": "MCP_UNAVAILABLE",
}


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, sort_keys=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 14.6 live 2m WS reconnect check (public read-only).")
    ap.add_argument("--duration-sec", type=float, default=120.0)
    ap.add_argument("--symbols", nargs="+", default=None)
    ap.add_argument("--root", default=str(paths.DATA_ROOT / "ws_check_2m"))
    ap.add_argument("--output", default=str(paths.REPORTS_ROOT / "phase14_6" / "ws_reconnect_check_2m.json"))
    ap.add_argument("--sample-interval-s", type=float, default=2.0)
    args = ap.parse_args()

    symbols = [s.upper() for s in (args.symbols or paths.resolve_symbols())]
    root = Path(args.root)
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.output)

    writer = ParquetBatchWriter(root)
    collector = BinancePublicStreamCollector(symbols, writer)
    proc = psutil.Process()
    proc.cpu_percent(interval=None)
    samples: list[dict] = []
    stop_sampling = {"v": False}

    def _sample() -> None:
        while not stop_sampling["v"]:
            try:
                samples.append({
                    "ts": time.time(),
                    "cpu_percent": proc.cpu_percent(interval=None),
                    "rss_mb": round(proc.memory_info().rss / 1048576.0, 2),
                    "system_ram_pct": psutil.virtual_memory().percent,
                })
            except Exception:
                pass
            time.sleep(max(0.5, args.sample_interval_s))

    sampler = threading.Thread(target=_sample, name="ws-check-sampler", daemon=True)
    t0 = time.monotonic()
    started = utc_now_iso()
    sampler.start()
    try:
        stats = collector.run(args.duration_sec)
    finally:
        stop_sampling["v"] = True
        sampler.join(timeout=3.0)
        elapsed = time.monotonic() - t0

    flush_info = writer.flush(force=True)
    manifest_check = writer.verify_manifest()
    writer_stats = dict(getattr(writer, "stats", {}) or {})
    manifest = {}
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    except Exception:
        manifest = {}

    rss_vals = [s["rss_mb"] for s in samples if s.get("rss_mb") is not None]
    cpu_vals = [s["cpu_percent"] for s in samples if s.get("cpu_percent") is not None]
    events = int(stats.get("events_written") or 0)
    metrics = {
        "elapsed_seconds": round(elapsed, 3),
        "symbols": symbols,
        "stream_events": list(collector.stream_events),
        "events_written": events,
        "events_per_sec": round(events / elapsed, 2) if elapsed > 0 else None,
        "messages_received": int(stats.get("messages") or 0),
        "ws_connections": int(stats.get("connections") or 0),
        "connects_by_endpoint": stats.get("connects_by_endpoint") or {},
        "reconnects": int(stats.get("reconnects") or 0),
        "reconnects_per_minute": round(int(stats.get("reconnects") or 0) / (elapsed / 60.0), 3) if elapsed > 0 else None,
        "reconnect_reasons": stats.get("reconnect_reasons") or [],
        "last_error": stats.get("last_error"),
        "queue_drops": int(stats.get("queue_drops") or 0),
        "parse_errors": int(stats.get("parse_errors") or 0),
        "malformed_events": int(stats.get("malformed_events") or 0),
        "unknown_events": int(stats.get("unknown_events") or 0),
        "depth_gaps": int(stats.get("depth_gaps") or 0),
        "depth_resyncs": int(stats.get("depth_resyncs") or 0),
        "depth_snapshots_fetched": int(stats.get("depth_snapshots_fetched") or 0),
        "depth_snapshot_errors": int(stats.get("depth_snapshot_errors") or 0),
        "per_symbol_events": stats.get("per_symbol_events") or {},
        "per_event_type_events": stats.get("per_event_type_events") or {},
        "l2_stats": stats.get("l2_stats") or {},
        "process_rss_mb_avg": round(sum(rss_vals) / len(rss_vals), 2) if rss_vals else None,
        "process_rss_mb_peak": max(rss_vals) if rss_vals else None,
        "cpu_percent_process_avg": round(sum(cpu_vals) / len(cpu_vals), 2) if cpu_vals else None,
        "cpu_percent_process_peak": max(cpu_vals) if cpu_vals else None,
        "system_ram_used_pct_peak": max((s["system_ram_pct"] for s in samples), default=None),
        "samples": len(samples),
        "writer_stats": writer_stats,
        "flush": flush_info,
        "manifest_files": len(manifest.get("files") or {}),
        "manifest_rows": (manifest.get("counts") or {}).get("rows"),
        "manifest_check": manifest_check,
        "complete": bool(elapsed >= 0.95 * args.duration_sec),
    }
    ref = PHASE14_4_REFERENCE
    comparison = {
        "phase14_4_reference": ref,
        "observed": {
            "window_seconds": metrics["elapsed_seconds"],
            "reconnects": metrics["reconnects"],
            "reconnects_per_minute": metrics["reconnects_per_minute"],
            "events_per_sec": metrics["events_per_sec"],
            "queue_drops": metrics["queue_drops"],
            "depth_gaps": metrics["depth_gaps"],
            "depth_resyncs": metrics["depth_resyncs"],
            "process_rss_mb_peak": metrics["process_rss_mb_peak"],
        },
        "reconnect_rate_improved": (
            metrics["reconnects_per_minute"] is not None
            and metrics["reconnects_per_minute"] < ref["reconnects_per_minute"]
        ),
        "notes": [
            "Reconnects are normalized per minute because the Phase 14.4 window was 5 minutes and this check is 2 minutes.",
            "Phase 14.5 removed the inline blocking flush from the recv loop; reconnect reasons are recorded in reconnect_reasons.",
        ],
    }
    result = {
        "phase": "phase14_6",
        "check": "ws_reconnect_check_2m",
        "status": "COMPLETE" if metrics["complete"] else "INCOMPLETE",
        "started_at_utc": started,
        "finished_at_utc": utc_now_iso(),
        "live_authorized": "UNREACHABLE",
        "research_only": True,
        "read_only_public_data": True,
        "metrics": metrics,
        "comparison_vs_phase14_4": comparison,
    }
    _atomic_write_json(out_path, result)
    print(json.dumps({
        "status": result["status"],
        "elapsed_s": metrics["elapsed_seconds"],
        "events": metrics["events_written"],
        "events_per_sec": metrics["events_per_sec"],
        "reconnects": metrics["reconnects"],
        "reconnect_reasons": metrics["reconnect_reasons"][:5],
        "queue_drops": metrics["queue_drops"],
        "depth_gaps": metrics["depth_gaps"],
        "rss_peak_mb": metrics["process_rss_mb_peak"],
        "manifest_ok": manifest_check.get("ok"),
        "output": str(out_path),
    }, indent=2), flush=True)
    return 0 if result["status"] == "COMPLETE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
