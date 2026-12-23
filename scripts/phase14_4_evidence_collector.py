#!/usr/bin/env python
"""Phase 14.4 - CLI for the read-only continuous evidence collector.

Collects public Binance USD-M streams (aggTrade, bookTicker, depth@100ms,
markPrice@1s, forceOrder), REST backfill (klines, funding, open interest), and
probes the local order-flow-mcp endpoint. No API keys, no order calls.

Usage:
  PYTHONPATH=python python scripts/phase14_4_evidence_collector.py --duration-sec 300
  ... --symbols BTCUSDT ETHUSDT --no-rest --enable-mcp
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

from yq import paths  # noqa: E402
from yq.data.evidence_factory import (  # noqa: E402
    DEFAULT_QUOTA,
    EvidenceCollector,
    resource_snapshot,
)


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 14.4 read-only evidence collector")
    ap.add_argument("--duration-sec", type=float, default=300.0)
    ap.add_argument("--symbols", nargs="+", default=None,
                    help="Symbols (default: canonical config/default.json)")
    ap.add_argument("--intervals", nargs="+", default=["1m", "5m", "15m", "1h"])
    ap.add_argument("--root", default=None, help="Evidence store root (default: data/evidence)")
    ap.add_argument("--enable-mcp", action="store_true")
    ap.add_argument("--no-ws", action="store_true")
    ap.add_argument("--no-rest", action="store_true")
    ap.add_argument("--rest-lookback-ms", type=int, default=2 * 86400000)
    ap.add_argument("--mcp-endpoint", default=None)
    ap.add_argument("--batch-rows", type=int, default=DEFAULT_QUOTA["batch_rows"])
    args = ap.parse_args()

    symbols = [s.upper() for s in (args.symbols or paths.resolve_symbols_or_env())]
    if not symbols:
        print(json.dumps({"ok": False, "error": "NO_SYMBOLS_CONFIGURED"}, indent=2))
        return 2
    quota = {**DEFAULT_QUOTA, "batch_rows": max(10, args.batch_rows)}
    collector = EvidenceCollector(
        symbols, root=args.root, quota=quota, intervals=args.intervals,
        rest_lookback_ms=args.rest_lookback_ms,
        enable_ws=not args.no_ws, enable_rest=not args.no_rest,
        enable_mcp=args.enable_mcp, mcp_endpoint=args.mcp_endpoint,
    )

    def _stop(signum, frame):  # noqa: ARG001
        collector.stop_event.set()

    for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
        if sig is not None:
            try:
                signal.signal(sig, _stop)
            except (ValueError, OSError):
                pass

    print(f"[evidence] symbols={symbols} root={collector.root} duration={args.duration_sec}s "
          f"ws={not args.no_ws} rest={not args.no_rest} mcp={args.enable_mcp}")
    result = collector.run(args.duration_sec)
    summary = {
        "ok": result["status"] == "COMPLETE",
        "status": result["status"], "elapsed_s": result["elapsed_s"],
        "symbols": result["symbols"], "root": result["root"],
        "ws": result["ws"], "rest": result["rest"], "mcp": result["mcp"],
        "writer": result["writer"], "manifest_ok": result["manifest_check"]["ok"],
        "resources": result["resources"],
        "live_authorized": "UNREACHABLE", "research_only": True,
    }
    print(json.dumps(summary, indent=2, default=str))
    return 0 if result["status"] == "COMPLETE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
