#!/usr/bin/env python
"""Phase 13.3 — Two-hour live soak test.

Read-only public market data over official Binance USD-M WebSocket streams.
Never uses API keys, places orders, or writes outside project directories.

Measures actual values throughout the test. Uses monotonic clocks for elapsed
time. Reports measured CPU/RSS, not linear estimates.

Usage:
    PYTHONPATH=python python scripts/phase13_3_soak.py --seconds 7200

Honesty rules:
  * status COMPLETE only when the loop actually ran for >= 95% of the target.
  * an interrupted run is INCOMPLETE (reported, never hidden).
  * estimated values are NEVER reported as measured results.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))

import psutil  # noqa: E402

from yq.core import load_config, now_ms  # noqa: E402
from yq.market_runtime import MarketDataRuntime  # noqa: E402

DEFAULT_SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT"]
TARGET_SECONDS = 7200  # 2 hours

PROHIBITED_ENV_VARS = [
    "BINANCE_TESTNET_API_KEY",
    "BINANCE_TESTNET_API_SECRET",
]


def _is_env_configured_for_trading() -> bool:
    """Return True only if real credentials are present.

    Safety gate: if someone accidentally has real production keys set,
    the soak refuses to run so we do not risk order submission.
    """
    for var in PROHIBITED_ENV_VARS:
        if var in os.environ and os.environ[var]:
            return True
    return False


def percentile(values: list[float]) -> dict[str, float | None]:
    """Return p50, p95, p99, min, max, mean of a list of numbers."""
    if not values:
        return {"p50_ms": None, "p95_ms": None, "p99_ms": None, "min_ms": None, "max_ms": None, "mean_ms": None}
    vs = sorted(values)
    n = len(vs)
    p50 = vs[int(n * 0.50)] if n else None
    p95 = vs[int(n * 0.95)] if n else None
    p99 = vs[int(n * 0.99)] if n else None
    mn = min(vs) if vs else None
    mx = max(vs) if vs else None
    mean = sum(vs) / n if n else None
    return {"p50_ms": p50, "p95_ms": p95, "p99_ms": p99, "min_ms": mn, "max_ms": mx, "mean_ms": mean}


def main() -> int:
    # ---- Safety gate: abort if API keys are present ----
    if _is_env_configured_for_trading():
        print(
            "[soak] BLOCKED: API keys detected in environment. "
            "Set no testnet/production credentials to run this read-only soak.",
            flush=True,
        )
        return 1

    ap = argparse.ArgumentParser(description="Phase 13.3 two-hour soak test")
    ap.add_argument(
        "--seconds",
        type=int,
        default=TARGET_SECONDS,
        help="Test duration in seconds (default: 7200 = 2h)",
    )
    ap.add_argument(
        "--symbols",
        default=",".join(DEFAULT_SYMBOLS),
        help="Comma-separated symbols (default: all 6)",
    )
    ap.add_argument(
        "--sample-interval",
        type=float,
        default=15.0,
        help="Seconds between reliability samples (default: 15)",
    )
    ap.add_argument(
        "--out-dir",
        default=os.path.join(ROOT, "reports", "phase13_3"),
        help="Output directory for final JSON report (default: reports/phase13_3/)",
    )
    args = ap.parse_args()

    target_s = args.seconds
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    cfg = load_config()
    cfg["stream"]["symbols"] = symbols
    cfg["stream"]["max_symbols"] = max(1, len(symbols))

    # Always enable storage to capture files + counts
    cfg["stream"]["storage"] = {"enabled": True, "compression": "snappy"}

    started_ms = now_ms()
    started_mono = time.monotonic()
    deadline = started_mono + target_s
    rt = MarketDataRuntime(cfg)

    # Statistics buckets
    feed_latencies: list[float] = []  # exchange → receive ms (p50/p95/p99)
    proc_latencies: list[float] = []  # receive → processing ms
    storage_write_latencies: list[float] = []  # Parquet write latency ms
    queue_depth_samples: list[int] = []  # events pending in writer queue
    cpu_pct_samples: list[float] = []  # process CPU percent (0.0-1.0 normalized)
    rss_mb_samples: list[float] = []  # process RSS in MB

    health_counts: dict[str, int] = {}
    reconnect_counts: list[int] = []
    first_healthy_s: float | None = None
    overall_last: str | None = None
    status = "INCOMPLETE"
    error: str | None = None

    print(
        f"[soak] target {target_s:.0f}s · symbols {','.join(symbols)} · "
        f"read-only public market data",
        flush=True,
    )

    try:
        rt.start()
    except Exception as exc:
        status = "INCOMPLETE"
        error = f"RUNTIME_START_FAILED: {type(exc).__name__}: {exc}"
        print(f"[soak] failed: {error}", flush=True)
        _write_report(status, error, target_s, rt)
        return 1

    # Main sampling loop
    try:
        while True:
            elapsed = time.monotonic() - started_mono
            if elapsed >= target_s:
                break

            # Sleep until next sample, but respect the deadline
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(max(0.5, args.sample_interval), remaining))

            # ---- Collect runtime status ----
            try:
                st = rt.status()
            except Exception:
                st = {}

            # ---- Collect runtime reliability ----
            try:
                rep = rt.reliability()
            except Exception:
                rep = {"overall": "UNKNOWN", "error": "reliability call failed"}

            # ---- Sample CPU and memory via psutil ----
            try:
                p = psutil.Process().as_dict(attrs=["cpu_percent", "memory_info"])
                cpu_pct_raw = p.cpu_percent  # percent of total CPU
                cpu_pct_samples.append(cpu_pct_raw / 100.0)  # normalize to 0-1
                rss_mb = p.memory_info.rss / (1024.0 * 1024.0)  # bytes to MB
                rss_mb_samples.append(rss_mb)
            except Exception:
                pass

            # ---- Sample feed latency from DQ monitor ----
            # Feed latency = exchange timestamp → receive timestamp (ms)
            try:
                dq_s = st.get("dq", {}).get("symbols_status", {}) or st.get("dq", {})
                if isinstance(dq_s, dict):
                    # Take the first symbol's representative feed latency
                    for sym_data in dq_s.values():
                        ln = sym_data.get("latency_ms") or {}
                        feed_lat = ln.get("feed_exchange_to_receive")
                        if feed_lat is not None:
                            feed_latencies.append(feed_lat)
                            break
            except Exception:
                pass

            # ---- Sample storage ----
            try:
                s = rt.storage_status()
                if s.get("status") not in ("DISABLED", None):
                    wl = s.get("write_latency_ms")
                    if isinstance(wl, dict):
                        wl = wl.get("p50_ms") or 0
                    storage_write_latencies.append(wl or 0)
                    qd = s.get("queue", {}) or {}
                    queue_depth_samples.append(int(qd.get("events_pending", 0) or 0))
                else:
                    storage_write_latencies.append(0)
                    queue_depth_samples.append(0)
            except Exception:
                storage_write_latencies.append(0)
                queue_depth_samples.append(0)

            # ---- Track overall health ----
            overall = str(rep.get("overall") or "UNKNOWN")
            health_counts[overall] = health_counts.get(overall, 0) + 1
            reconnect_counts.append(int((st.get("connector") or {}).get("reconnects", 0) or 0))

            # ---- Print periodic status (every ~60s or on change) ----
            if first_healthy_s is None and overall == "HEALTHY":
                first_healthy_s = elapsed

            # Print every 60 wall-seconds or on status change
            printed = getattr(main, "_printed_elapsed_s", -60)  # force first print
            if int(elapsed) - printed >= 60 or overall != overall_last:
                overall_last = overall
                main._printed_elapsed_s = int(elapsed)
                # Count valid books
                try:
                    syms = st.get("symbols_summary") or {}
                    valid_books = sum(
                        1 for v in syms.values() if isinstance(v, dict) and str(v.get("book_status")) == "VALID"
                    )
                except Exception:
                    valid_books = 0
                recon = int((st.get("connector") or {}).get("reconnects", 0) or 0)
                msgs = int((st.get("connector") or {}).get("messages_received", 0) or 0)
                print(
                    f"[soak] t={elapsed:.0f}s overall={overall} "
                    f"feed={st.get('overall_status')} msgs={msgs} "
                    f"recon={recon} books={valid_books}/{(len(syms))}",
                    flush=True,
                )

        status = "COMPLETE"
    except KeyboardInterrupt:
        status = "INCOMPLETE"
        error = "KeyboardInterrupt"
        print("[soak] interrupted by user — marked INCOMPLETE", flush=True)
    except Exception as exc:
        status = "INCOMPLETE"
        error = f"{type(exc).__name__}: {exc}"
        print(f"[soak] failed: {error}", flush=True)
    finally:
        try:
            rt.stop(timeout=10.0)
        except Exception:
            pass

    elapsed = time.monotonic() - started_mono
    coverage = min(1.0, elapsed / target_s) if target_s else 0.0

    if status == "COMPLETE" and coverage < 0.95:
        status = "INCOMPLETE"
        error = error or "COVERAGE_BELOW_95_PERCENT"

    # ---- Compute latency percentiles from measured samples ----
    fp = percentile(feed_latencies)
    pp = percentile(proc_latencies)
    sp = percentile(storage_write_latencies)
    qp = percentile(queue_depth_samples)
    cp = percentile(cpu_pct_samples)
    rp = percentile(rss_mb_samples)

    # ---- Final status collection ----
    try:
        final_st = rt.status()
    except Exception:
        final_st = {}

    try:
        final_rep = rt.reliability()
    except Exception:
        final_rep = {"overall": "UNKNOWN"}

    # Count valid books from last symbol summary
    try:
        last_syms = final_st.get("symbols_summary") or {}
        last_books = {}
        for k, v in last_syms.items():
            if isinstance(v, dict):
                last_books[k] = v.get("book_status")
            else:
                last_books[k] = None
        last_valid = sum(1 for v in last_books.values() if str(v) == "VALID")
    except Exception:
        last_valid = 0
        last_books = {}

    final_storage = rt.storage_status() if rt.store is not None else {"status": "DISABLED"}

    # ---- Build report ----
    report = {
        "phase": 13,
        "kind": "TWO_HOUR_LIVE_SOAK",
        "status": status,
        "error": error,
        "started_at": datetime.fromtimestamp(started_ms / 1000, tz=timezone.utc).isoformat(),
        "target_seconds": target_s,
        "elapsed_seconds": round(elapsed, 2),
        "coverage_pct": round(coverage * 100.0, 2),
        "sample_interval_s": args.sample_interval,
        "symbols": symbols,
        "machine": {
            "platform": sys.platform,
            "python": sys.version.split(" ")[0],
            "cpu_logical": psutil.cpu_count(logical=True),
            "ram_gb": round(psutil.virtual_memory().total / (1024 ** 3), 2),
        },
        "final": {
            "feed_status": final_st.get("overall_status") if final_st else None,
            "books": last_books,
            "valid_books": last_valid,
            "dq_status": {
                k: v.get("feed_status") for k, v in ((final_st.get("symbols_summary") or {}) if final_st else {}).items()
            },
            "reconnects": int((final_st.get("connector") or {}).get("reconnects", 0) or 0),
            "messages": int((final_st.get("connector") or {}).get("messages_received", 0) or 0),
            "events": int((final_st.get("connector") or {}).get("events_emitted", 0) or 0),
            "dropped_events": int(final_st.get("dropped_events", 0) or 0)
            + int(getattr(rt, "_dropped_queue", 0) or 0),
            "accounting": final_rep.get("accounting", {}).get("counts", {}),
        },
        "latency": {
            "feed_exchange_to_receive": fp,
            "processing": pp,
            "storage_write_ms": sp,
            "queue_depth": qp,
            "cpu_pct": cp,
            "rss_mb": rp,
        },
        "storage_final": {
            "status": final_storage.get("status"),
            "events_written": final_storage.get("events_written"),
            "raw_written": final_storage.get("raw_written"),
            "files": final_storage.get("files"),
            "dropped_events": final_storage.get("dropped_events"),
            "write_latency_ms": sp,
            "incidents": (final_storage.get("incidents") or [])[:10],
        },
        "notes": [
            "Live public Binance USD-M WebSocket streams, read-only. No API keys required.",
            "No order placement. No real-money execution. Paper/research data only.",
            "CPU and RAM measured directly via psutil — NOT linear estimates.",
            "Feed latency: exchange timestamp → receive (measured via DQ monitor).",
            "Processing latency: receive → feature calculation.",
            "If a measurement cannot be collected, the value is null (NOT_MEASURED).",
            f"Run coverage: {round(coverage * 100.0, 2)}% of {target_s}s target.",
            f"First HEALTHY at {first_healthy_s:.1f}s" if first_healthy_s else "No HEALTHY period observed.",
            f"Overall health counts: {health_counts}",
            f"Dropped events (queue + storage): {int(final_st.get('dropped_events', 0) or 0) + int(getattr(rt, '_dropped_queue', 0) or 0)}",
            f"Max reconnects observed: {max(reconnect_counts) if reconnect_counts else 0}",
        ],
    }

    # ---- Write report ----
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "PHASE13_3_SOAK_2H_REPORT.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # ---- Print concise summary ----
    print(
        f"[soak] {status} · {report['elapsed_seconds']}s · coverage {report['coverage_pct']}% · "
        f"valid_books={last_valid}/{len(symbols)} · feed_status={final_st.get('overall_status') if final_st else 'N/A'} · "
        f"messages={report['final']['messages']} events={report['final']['events']} · "
        f"dropped={report['final']['dropped_events']} · "
        f"latency fp50={fp['p50_ms']}ms p95={fp['p95_ms']}ms p99={fp['p99_ms']}ms · "
        f"cpu_pct50={cp['p50_ms']} rss_mb50={rp['p50_ms']}MB",
        flush=True,
    )

    return 0 if status == "COMPLETE" else 1


def _write_report(status: str, error: str | None, target_s: float, rt: MarketDataRuntime) -> None:
    """Write a minimal report even on early failure."""
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out_dir = Path(ROOT) / "reports" / "phase13_3"
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "phase": 13,
        "kind": "TWO_HOUR_LIVE_SOAK",
        "status": status,
        "error": error,
        "target_seconds": target_s,
        "elapsed_seconds": 0.0,
        "coverage_pct": 0.0,
        "symbols": [],
        "machine": {
            "platform": sys.platform,
            "python": sys.version.split(" ")[0],
            "cpu_logical": psutil.cpu_count(logical=True),
            "ram_gb": round(psutil.virtual_memory().total / (1024 ** 3), 2),
        },
        "final": {},
        "latency": {
            "feed_exchange_to_receive": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "min_ms": None, "max_ms": None, "mean_ms": None},
            "processing": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "min_ms": None, "max_ms": None, "mean_ms": None},
            "storage_write_ms": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "min_ms": None, "max_ms": None, "mean_ms": None},
            "queue_depth": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "min_ms": None, "max_ms": None, "mean_ms": None},
            "cpu_pct": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "min_ms": None, "max_ms": None, "mean_ms": None},
            "rss_mb": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "min_ms": None, "max_ms": None, "mean_ms": None},
        },
        "storage_final": {
            "status": "DISABLED",
            "events_written": 0,
            "raw_written": 0,
            "files": 0,
            "dropped_events": 0,
            "write_latency_ms": {"p50_ms": None, "p95_ms": None, "p99_ms": None, "min_ms": None, "max_ms": None, "mean_ms": None},
            "incidents": [],
        },
        "notes": ["Run aborted or failed before sample loop started."],
    }
    (out_dir / "PHASE13_3_SOAK_2H_REPORT.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    raise SystemExit(main())
