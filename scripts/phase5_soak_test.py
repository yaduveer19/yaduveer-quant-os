"""Phase 5 soak test: long-running READ-ONLY public market data reliability run.

This script never places orders, never uses API keys and never writes outside
the chosen output/store directories. It samples the runtime reliability report at
a fixed interval, prints periodic health summaries, and writes a final JSON
report.

Usage (from the project root):
    .venv/Scripts/python.exe scripts/phase5_soak_test.py --minutes 10
    .venv/Scripts/python.exe scripts/phase5_soak_test.py --hours 24 --symbols BTCUSDT,ETHUSDT

Honesty rules:
  * status is COMPLETE only when the loop actually ran for >= 95% of the target.
  * an interrupted run is INCOMPLETE (reported, never hidden).
  * a short development run must not be described as a 24 h soak.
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
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import psutil  # noqa: E402

from yq.core import load_config, now_ms  # noqa: E402
from yq.market_runtime import MarketDataRuntime  # noqa: E402

DEFAULT_SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT"]


def _pct(stats: dict | None) -> dict:
    stats = stats or {}
    return {k: stats.get(k) for k in ("count", "p50_ms", "p95_ms", "p99_ms", "min_ms", "max_ms", "mean_ms")}


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 5 read-only soak test")
    ap.add_argument("--hours", type=float, default=0.0)
    ap.add_argument("--minutes", type=float, default=0.0)
    ap.add_argument("--seconds", type=float, default=0.0)
    ap.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    ap.add_argument("--sample-interval", type=float, default=15.0, help="seconds between samples")
    ap.add_argument("--out-dir", default=str(ROOT / "docs"))
    ap.add_argument("--store-dir", default=None, help="persistent store dir (default: temp)")
    ap.add_argument("--book-ticker", choices=("on", "off"), default="off")
    ap.add_argument("--keep-store", action="store_true")
    ap.add_argument("--label", default="")
    args = ap.parse_args()

    target_s = args.hours * 3600 + args.minutes * 60 + args.seconds
    if target_s <= 0:
        ap.error("set --seconds, --minutes or --hours")
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    cfg = load_config()
    cfg["stream"]["symbols"] = symbols
    cfg["stream"]["max_symbols"] = max(1, len(symbols))
    cfg["stream"]["book_ticker_enabled"] = args.book_ticker == "on"
    cfg["stream"]["reliability"] = cfg["stream"].get("reliability") or {}

    tmp_root = None
    store_dir = Path(args.store_dir) if args.store_dir else None
    if store_dir is None:
        tmp_root = Path(tempfile.mkdtemp(prefix="yq-soak-"))
        store_dir = tmp_root / "market"
    store_dir.mkdir(parents=True, exist_ok=True)
    cfg["stream"]["storage"] = {**cfg["stream"].get("storage", {}), "enabled": True}

    started_ms = now_ms()
    started_mono = time.monotonic()
    deadline = started_mono + target_s
    rt = MarketDataRuntime(cfg, store_root=str(store_dir))
    samples: list[dict] = []
    health_counts: dict[str, int] = {}
    status = "INCOMPLETE"
    error: str | None = None
    first_healthy_s: float | None = None

    print(f"[soak] target {target_s:.0f}s · symbols {','.join(symbols)} · store {store_dir}", flush=True)
    try:
        rt.start()
        while True:
            elapsed = time.monotonic() - started_mono
            if elapsed >= target_s:
                break
            time.sleep(min(max(1.0, args.sample_interval), max(0.5, deadline - time.monotonic())))
            st = rt.status()
            try:
                rep = rt.reliability()
            except Exception as exc:  # the soak must survive a reporting error
                rep = {"overall": "UNKNOWN", "error": f"{type(exc).__name__}: {exc}"}
            overall = str(rep.get("overall") or "UNKNOWN")
            health_counts[overall] = health_counts.get(overall, 0) + 1
            conn = (st.get("connector") or {})
            storage = st.get("storage") or {}
            sample = {
                "t_s": round(time.monotonic() - started_mono, 2),
                "ts_ms": now_ms(),
                "overall": overall,
                "feed_status": st.get("overall_status"),
                "connector_state": conn.get("state"),
                "reconnects": conn.get("reconnects"),
                "messages": conn.get("messages_received"),
                "events": conn.get("events_emitted"),
                "throughput": st.get("throughput"),
                "queue": st.get("queue"),
                "dropped_events": st.get("dropped_events"),
                "books": {k: v.get("book_status") for k, v in (st.get("symbols_summary") or {}).items()},
                "dq_status": {k: v.get("feed_status") for k, v in (st.get("symbols_summary") or {}).items()},
                "storage_status": storage.get("status"),
                "storage_files": storage.get("files"),
                "latency": {
                    "queue_delay": _pct(((st.get("latency_ms") or {}).get("queue_delay"))),
                    "processing": _pct(((st.get("latency_ms") or {}).get("processing"))),
                    "feed": _pct(((st.get("latency_ms") or {}).get("feed_exchange_to_receive"))),
                    "storage_write": _pct((storage.get("write_latency_ms"))),
                },
                "resources": ((rep.get("subsystems") or {}).get("resources") or {}),
                "accounting": (rep.get("accounting") or {}).get("counts"),
            }
            samples.append(sample)
            if first_healthy_s is None and sample["feed_status"] == "HEALTHY":
                first_healthy_s = sample["t_s"]
            if len(samples) % 4 == 0 or sample["overall"] != "HEALTHY":
                print(f"[soak] t={sample['t_s']:.0f}s overall={overall} feed={sample['feed_status']} "
                      f"msgs={sample['messages']} books={sum(1 for b in sample['books'].values() if b == 'VALID')}"
                      f"/{len(sample['books'])} dropped={sample['dropped_events']}", flush=True)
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
        elapsed = time.monotonic() - started_mono
        try:
            rt.stop(timeout=10.0)
        except Exception:
            pass

    coverage = min(1.0, elapsed / target_s) if target_s else 0.0
    if status == "COMPLETE" and coverage < 0.95:
        status = "INCOMPLETE"
        error = error or "COVERAGE_BELOW_95_PERCENT"

    gaps = [round(b["t_s"] - a["t_s"], 2) for a, b in zip(samples, samples[1:])]
    final_status = rt.storage_status() if rt.store is not None else {"status": "DISABLED"}
    # collect expected symbols / books from the last sample
    last = samples[-1] if samples else {}
    report = {
        "phase": 5,
        "kind": "LIVE_PUBLIC_READ_ONLY_SOAK",
        "label": args.label or "development smoke (not a 24 h soak)",
        "status": status,
        "error": error,
        "started_at": datetime.fromtimestamp(started_ms / 1000, tz=timezone.utc).isoformat(),
        "target_seconds": target_s,
        "elapsed_seconds": round(elapsed, 2),
        "coverage_pct": round(coverage * 100.0, 2),
        "sample_interval_s": args.sample_interval,
        "sample_count": len(samples),
        "max_sample_gap_s": max(gaps) if gaps else None,
        "first_healthy_s": first_healthy_s,
        "health_counts": health_counts,
        "symbols": symbols,
        "book_ticker_enabled": args.book_ticker == "on",
        "machine": {"platform": platform.platform(), "python": platform.python_version(),
                    "cpu_logical": psutil.cpu_count(logical=True),
                    "ram_gb": round(psutil.virtual_memory().total / (1024 ** 3), 2)},
        "final": {"feed_status": last.get("feed_status"), "books": last.get("books"),
                  "dq_status": last.get("dq_status"), "reconnects": last.get("reconnects"),
                  "messages": last.get("messages"), "events": last.get("events"),
                  "dropped_events": last.get("dropped_events"),
                  "accounting": last.get("accounting")},
        "storage_final": {
            "status": final_status.get("status"), "events_written": final_status.get("events_written"),
            "raw_written": final_status.get("raw_written"), "files": final_status.get("files"),
            "avg_file_bytes": final_status.get("avg_file_bytes"),
            "dataset_bytes": final_status.get("dataset_bytes"),
            "dropped_events": final_status.get("dropped_events"),
            "rejected_events": final_status.get("rejected_events"),
            "queue": final_status.get("queue"),
            "write_latency_ms": _pct(final_status.get("write_latency_ms")),
            "incidents": (final_status.get("incidents") or [])[:10],
        },
        "samples": samples if len(samples) <= 500 else samples[:: max(1, len(samples) // 500)],
        "note": ("Live public Binance USD-M streams, read-only. Not a profitability test. "
                 "Only a COMPLETE run of >= 95% coverage may be called a soak."),
    }
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "PHASE5_SOAK_RESULTS.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[soak] {status} · {report['elapsed_seconds']}s · coverage {report['coverage_pct']}% "
          f"· health {health_counts} · report {out}", flush=True)
    if tmp_root is not None and not args.keep_store:
        shutil.rmtree(tmp_root, ignore_errors=True)
    return 0 if status == "COMPLETE" else 1


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    raise SystemExit(main())
