#!/usr/bin/env python
"""Phase 14.4 - Read-only soak test harness (5m / 30m / 2h / 24h profiles).

Measures real values only: elapsed time, events/sec, CPU, RAM, disk deltas,
reconnects, sequence gaps, resyncs, queue drops, manifest verification.
Status is COMPLETE only when >= 95% of the target duration actually ran.
No API keys; read-only public market data only; LIVE_AUTHORIZED = UNREACHABLE.

Usage:
  PYTHONPATH=python python scripts/phase14_4_soak.py --profile 5m \
      --output reports/phase14_4/soak_5m.json
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

import psutil  # noqa: E402

from yq import paths  # noqa: E402
from yq.data.evidence_factory import (  # noqa: E402
    DEFAULT_QUOTA,
    EvidenceCollector,
    resource_snapshot,
)

PROFILES = {"5m": 300, "30m": 1800, "2h": 7200, "24h": 86400}
TARGET_SECONDS = PROFILES


def _dir_bytes(path: Path) -> int:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 14.4 read-only soak runner")
    ap.add_argument("--profile", choices=sorted(PROFILES) + ["custom"], default="5m")
    ap.add_argument("--duration-sec", type=float, default=None)
    ap.add_argument("--symbols", nargs="+", default=None)
    ap.add_argument("--root", default=None)
    ap.add_argument("--output", default=None)
    ap.add_argument("--no-rest", action="store_true")
    ap.add_argument("--enable-mcp", action="store_true")
    ap.add_argument("--sample-interval-s", type=float, default=5.0)
    args = ap.parse_args()

    target = (args.duration_sec if args.duration_sec is not None
              else PROFILES.get(args.profile, 300))
    symbols = [s.upper() for s in (args.symbols or paths.resolve_symbols_or_env())]
    root = Path(args.root) if args.root else paths.EVIDENCE_ROOT
    out_path = Path(args.output) if args.output else paths.REPORTS_ROOT / "phase14_4" / f"soak_{args.profile}.json"

    start_ts = datetime.now(timezone.utc)
    t0 = time.monotonic()
    proc = psutil.Process()
    cpu_samples: list[float] = []
    rss_samples_mb: list[float] = []
    sys_cpu_samples: list[float] = []
    sys_ram_samples: list[float] = []
    disk_start = _dir_bytes(root) if root.exists() else 0
    free_start = psutil.disk_usage(str(paths.REPO_ROOT)).free

    collector = EvidenceCollector(
        symbols, root=root, quota=DEFAULT_QUOTA,
        enable_ws=True, enable_rest=not args.no_rest, enable_mcp=args.enable_mcp,
    )

    def _stop(signum, frame):  # noqa: ARG001
        collector.stop_event.set()

    for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
        if sig is not None:
            try:
                signal.signal(sig, _stop)
            except (ValueError, OSError):
                pass

    stop_sampling = {"v": False}

    def _sample() -> None:
        while not stop_sampling["v"]:
            try:
                cpu_samples.append(proc.cpu_percent(interval=None))
                rss_samples_mb.append(round(proc.memory_info().rss / (1024 * 1024), 2))
                sys_cpu_samples.append(psutil.cpu_percent(interval=None))
                sys_ram_samples.append(psutil.virtual_memory().percent)
            except Exception:
                pass
            time.sleep(max(0.5, args.sample_interval_s))

    import threading
    sampler = threading.Thread(target=_sample, name="soak-sampler", daemon=True)
    sampler.start()
    print(f"[soak] profile={args.profile} target={target}s symbols={symbols} root={root}", flush=True)
    try:
        result = collector.run(target)
    finally:
        stop_sampling["v"] = True
        sampler.join(timeout=2.0)

    elapsed = round(time.monotonic() - t0, 3)
    disk_end = _dir_bytes(root) if root.exists() else 0
    free_end = psutil.disk_usage(str(paths.REPO_ROOT)).free
    ws = result.get("ws") or {}
    events = int((result.get("writer") or {}).get("rows") or 0)
    completed = elapsed >= 0.95 * float(target) and result.get("status") == "COMPLETE"

    def _pct(vals: list[float], q: float):
        if not vals:
            return None
        s = sorted(vals)
        idx = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
        return round(s[idx], 2)

    payload = {
        "phase": "phase14_4",
        "profile": args.profile,
        "status": "COMPLETE" if completed else "INCOMPLETE",
        "target_seconds": target,
        "elapsed_seconds": elapsed,
        "started_at_utc": start_ts.isoformat(),
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "symbols": symbols,
        "evidence_root": str(root),
        "collector_status": result.get("status"),
        "metrics": {
            "total_events_written": events,
            "events_per_sec": round(events / max(1e-9, elapsed), 2),
            "messages_received": ws.get("messages"),
            "ws_connections": ws.get("connections"),
            "reconnects": ws.get("reconnects"),
            "depth_gaps": ws.get("depth_gaps"),
            "depth_resyncs": ws.get("depth_resyncs"),
            "depth_snapshots_fetched": ws.get("depth_snapshots_fetched"),
            "depth_snapshot_errors": ws.get("depth_snapshot_errors"),
            "queue_drops": ws.get("queue_drops"),
            "parse_errors": ws.get("parse_errors"),
            "unknown_events": ws.get("unknown_events"),
            "malformed_events": ws.get("malformed_events"),
            "per_symbol_events": ws.get("per_symbol_events"),
            "per_event_type_events": ws.get("per_event_type_events"),
            "l2_stats": ws.get("l2_stats"),
            "rest": result.get("rest"),
            "mcp": result.get("mcp"),
            "cpu_percent_process_avg": round(sum(cpu_samples) / len(cpu_samples), 2) if cpu_samples else None,
            "cpu_percent_process_p95": _pct(cpu_samples, 0.95),
            "cpu_percent_process_max": round(max(cpu_samples), 2) if cpu_samples else None,
            "cpu_percent_system_avg": round(sum(sys_cpu_samples) / len(sys_cpu_samples), 2) if sys_cpu_samples else None,
            "process_rss_mb_avg": round(sum(rss_samples_mb) / len(rss_samples_mb), 2) if rss_samples_mb else None,
            "process_rss_mb_peak": round(max(rss_samples_mb), 2) if rss_samples_mb else None,
            "system_ram_used_pct_avg": round(sum(sys_ram_samples) / len(sys_ram_samples), 2) if sys_ram_samples else None,
            "system_ram_used_pct_peak": round(max(sys_ram_samples), 2) if sys_ram_samples else None,
            "disk_evidence_bytes_start": disk_start,
            "disk_evidence_bytes_end": disk_end,
            "disk_evidence_bytes_delta": max(0, disk_end - disk_start),
            "disk_free_gb_start": round(free_start / (1024 ** 3), 2),
            "disk_free_gb_end": round(free_end / (1024 ** 3), 2),
            "samples": len(cpu_samples),
        },
        "writer": result.get("writer"),
        "manifest_check": result.get("manifest_check"),
        "resources_end": resource_snapshot(root),
        "live_authorized": "UNREACHABLE",
        "research_only": True,
        "order_execution": False,
        "hardware_note": "Measured on local Windows 11 laptop (AMD Ryzen 3 7320U, 8 GB RAM).",
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    os.replace(tmp, out_path)
    print(json.dumps({"status": payload["status"], "elapsed_s": elapsed,
                      "events": events, "events_per_sec": payload["metrics"]["events_per_sec"],
                      "output": str(out_path)}, indent=2))
    return 0 if completed else 1


if __name__ == "__main__":
    raise SystemExit(main())
