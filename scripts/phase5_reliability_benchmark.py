"""Phase 5 reliability benchmark on a deterministic synthetic workload.

This is an OFFLINE benchmark. It measures this machine and this build only; it is
not a live-exchange measurement and it is not comparable, one-to-one, with the
Phase 3 live 30 s smoke numbers (different workload, different network).

Usage:
    .venv/Scripts/python.exe scripts/phase5_reliability_benchmark.py --events 20000
    .venv/Scripts/python.exe scripts/phase5_reliability_benchmark.py --compare docs/PHASE3_SMOKE_RESULTS.json
"""
from __future__ import annotations

import argparse
import json
import math
import platform
import random
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import psutil  # noqa: E402

from yq.core import make_event, now_ms  # noqa: E402
from yq.reliability import QueueMonitor, resource_snapshot  # noqa: E402
from yq.replay import replay_dataset  # noqa: E402
from yq.storage import MarketDataStore  # noqa: E402

BASE_TS = 1_700_000_000_000
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT"]


def _events(n: int, symbols: list[str]) -> list[dict]:
    rng = random.Random(42)
    out: list[dict] = []
    px = {s: 100.0 + i * 25.0 for i, s in enumerate(symbols)}
    # Timestamps close to wall clock so event->write latency is meaningful, and one
    # BOOK_SNAPSHOT per symbol so replay can build VALID books.
    start = now_ms() - n * 10 - 5_000
    for i, sym in enumerate(symbols):
        p = px[sym]
        out.append(make_event("BOOK_SNAPSHOT", "BINANCE", "PERP_USDT", sym,
                              {"last_update_id": 0, "bids": [[f"{p:.2f}", "5.0"], [f"{p - 0.5:.2f}", "4.0"]],
                               "asks": [[f"{p + 0.5:.2f}", "5.0"], [f"{p + 1.0:.2f}", "4.0"]],
                               "depth": 2, "source": "benchmark_snapshot"},
                              stream="rest_snapshot", source="rest_snapshot",
                              exchange_ts_ms=start - 1_000, sequence_id=0,
                              receive_ts_ms=start - 1_000))
    seq = {s: 0 for s in symbols}
    for i in range(n):
        sym = symbols[i % len(symbols)]
        ts = start + i * 10
        kind = i % 10
        if kind < 5:
            # Fixed two-level book per symbol (only quantity changes) so the synthetic
            # book stays structurally valid; a random walk would legitimately cross it.
            # Per-symbol continuous update sequence: the first delta has u == snapshot id (0)
            # so it can bridge the snapshot (U <= lastUpdateId <= u) and later u must follow pu.
            u = seq[sym]
            seq[sym] += 1
            out.append(make_event("BOOK_DELTA", "BINANCE", "PERP_USDT", sym,
                                  {"first_update_id": u, "last_update_id": u, "prev_update_id": u - 1,
                                   "bids": [[f"{px[sym]:.2f}", f"{1.0 + (i % 3) * 0.1:.1f}"]],
                                   "asks": [[f"{px[sym] + 0.5:.2f}", f"{1.0 + (i % 4) * 0.1:.1f}"]],
                                   "event_ts_ms": ts, "transaction_ts_ms": ts},
                                  stream=f"{sym.lower()}@depth@100ms", source="ws_native",
                                  exchange_ts_ms=ts, sequence_id=u, prev_sequence_id=u - 1,
                                  receive_ts_ms=ts + 3, receive_mono_ns=1_000_000_000 + i))
        elif kind < 8:
            # trade prices move around the fixed book; they must not move the book levels
            tp = px[sym] * (1.0 + (0.0001 if rng.random() > 0.5 else -0.0001))
            out.append(make_event("TRADE", "BINANCE", "PERP_USDT", sym,
                                  {"trade_id": i, "agg_trade_id": i, "px": tp, "qty": 0.01,
                                   "quote_qty": tp * 0.01, "aggressor": "BUY", "buyer_maker": False,
                                   "aggressor_source": "exchange_flag", "first_trade_id": i, "last_trade_id": i,
                                   "event_ts_ms": ts},
                                  stream=f"{sym.lower()}@aggTrade", source="ws_native",
                                  exchange_ts_ms=ts, sequence_id=i, receive_ts_ms=ts + 3,
                                  receive_mono_ns=1_000_000_000 + i))
        elif kind < 9:
            out.append(make_event("BBO", "BINANCE", "PERP_USDT", sym,
                                  {"bid_px": px[sym], "bid_qty": 1.0, "ask_px": px[sym] + 0.5, "ask_qty": 1.0,
                                   "update_id": i, "transaction_ts_ms": ts, "event_ts_ms": ts},
                                  stream=f"{sym.lower()}@bookTicker", source="ws_native",
                                  exchange_ts_ms=ts, sequence_id=i, receive_ts_ms=ts + 3))
        else:
            out.append(make_event("MARK_PRICE", "BINANCE", "PERP_USDT", sym,
                                  {"mark_px": px[sym], "index_px": px[sym], "estimated_settle_px": px[sym],
                                   "funding_rate": 0.0001, "mark_avg_px": px[sym],
                                   "next_funding_ts_ms": ts + 3_600_000, "event_ts_ms": ts},
                                  stream=f"{sym.lower()}@markPrice@1s", source="ws_native",
                                  exchange_ts_ms=ts, receive_ts_ms=ts + 3))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", type=int, default=20_000)
    ap.add_argument("--batch-size", type=int, default=500)
    ap.add_argument("--flush-interval-ms", type=int, default=2000)
    ap.add_argument("--out", default=str(ROOT / "docs" / "PHASE5_BENCHMARK_RESULTS.json"))
    ap.add_argument("--compare", default=None,
                    help="optional previous results JSON (e.g. docs/PHASE3_SMOKE_RESULTS.json)")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    events = _events(max(1000, args.events), SYMBOLS)
    root = Path(tempfile.mkdtemp(prefix="yq-bench-"))
    store_dir = root / "market"
    proc = psutil.Process()
    res0 = resource_snapshot(cache_ms=0)
    cpu0 = proc.cpu_times()
    t0 = time.perf_counter()

    store = MarketDataStore(root=store_dir, cfg={"batch_size": args.batch_size,
                                                 "flush_interval_ms": args.flush_interval_ms,
                                                 "raw_enabled": False})
    for ev in events:
        store.write_event(ev)
    flushed = store.flush(timeout=30.0)
    write_s = time.perf_counter() - t0
    status = store.get_storage_status()
    store.stop(timeout=10.0)
    cpu1 = proc.cpu_times()
    res1 = resource_snapshot(cache_ms=0)
    cpu_total_s = (cpu1.user + cpu1.system) - (cpu0.user + cpu0.system)

    reader = MarketDataStore(root=store_dir, cfg={"raw_enabled": False}, start_writer=False)
    t1 = time.perf_counter()
    r1 = replay_dataset(reader, symbols=SYMBOLS, feature_sample_limit=0)
    replay_s1 = time.perf_counter() - t1
    t2 = time.perf_counter()
    r2 = replay_dataset(reader, symbols=SYMBOLS, feature_sample_limit=0)
    replay_s2 = time.perf_counter() - t2
    deterministic = r1["feature_digest_sha256"] == r2["feature_digest_sha256"]

    qm = QueueMonitor(20_000)
    qsample = qm.observe(1000, (status.get("write_latency_ms") or {}))

    report = {
        "phase": 5,
        "kind": "OFFLINE_SYNTHETIC_BENCHMARK_NOT_LIVE",
        "workload": {"events": len(events), "symbols": SYMBOLS,
                     "event_mix": "50% BOOK_DELTA, 30% TRADE, 10% BBO, 10% MARK_PRICE",
                     "batch_size": args.batch_size, "flush_interval_ms": args.flush_interval_ms,
                     "storage_enabled": True, "raw_enabled": False},
        "machine": {"platform": platform.platform(), "python": platform.python_version(),
                    "cpu_logical": psutil.cpu_count(logical=True),
                    "ram_gb": round(psutil.virtual_memory().total / (1024 ** 3), 2)},
        "results": {
            "flush_confirmed": bool(flushed),
            "write_elapsed_s": round(write_s, 3),
            "events_per_sec": round(len(events) / write_s, 1) if write_s > 0 else None,
            "process_cpu_s": round(cpu_total_s, 3),
            "process_cpu_pct_of_one_core": round(cpu_total_s / write_s * 100.0, 2) if write_s > 0 else None,
            "rss_mb_before": res0.get("rss_mb"), "rss_mb_after": res1.get("rss_mb"),
            "storage": {
                "status": status.get("status"),
                "events_written": status.get("events_written"),
                "dropped_events": status.get("dropped_events"),
                "rejected_events": status.get("rejected_events"),
                "files": status.get("files"),
                "avg_file_bytes": status.get("avg_file_bytes"),
                "dataset_bytes": status.get("dataset_bytes"),
                "write_latency_ms": {k: (status.get("write_latency_ms") or {}).get(k)
                                     for k in ("count", "p50_ms", "p95_ms", "p99_ms")},
                "event_to_write_latency_ms": {k: (status.get("event_to_write_latency_ms") or {}).get(k)
                                              for k in ("count", "p50_ms", "p95_ms", "p99_ms")},
                "queue": status.get("queue"),
            },
            "replay": {
                "events": r1["events_replayed"], "run1_s": round(replay_s1, 3),
                "run2_s": round(replay_s2, 3), "digest": r1["feature_digest_sha256"],
                "deterministic": deterministic, "out_of_order_events": r1["out_of_order_events"],
                "final_books_valid": sum(1 for b in r1["final_books"].values()
                                         if str((b or {}).get("status") or (b or {}).get("book_status")) == "VALID"),
            },
            "queue_monitor_sample": qsample,
        },
        "note": ("Offline synthetic workload measured on this machine. Phase 3 numbers came from a "
                 "30 s live public-stream smoke and are provided for context only, not as a like-for-like "
                 "baseline."),
    }

    if args.compare:
        try:
            prev = json.loads(Path(args.compare).read_text(encoding="utf-8"))
            report["context_previous_run"] = {
                "file": args.compare,
                "kind": prev.get("phase") or prev.get("kind"),
                "live_smoke": {k: prev.get(k) for k in ("duration_sec", "messages_received", "events",
                                                       "storage", "replay", "latency_ms", "resources")
                               if k in prev},
                "comparable": False,
                "why_not_comparable": ("different workload (live exchange feed vs synthetic events), "
                                       "different duration, and different network conditions"),
            }
        except Exception as exc:
            report["context_previous_run"] = {"file": args.compare, "error": f"{type(exc).__name__}: {exc}"}

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("kind", "workload", "results")}, indent=2))
    print(f"[benchmark] written to {out}")
    if not args.keep:
        shutil.rmtree(root, ignore_errors=True)
    ok = bool(flushed) and deterministic and (status.get("dropped_events") or 0) == 0
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
