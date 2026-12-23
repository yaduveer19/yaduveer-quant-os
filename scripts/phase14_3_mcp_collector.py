"""Phase 14.3 — bounded, resumable Order Flow MCP collector script.

Example (local server must already run on 127.0.0.1:3333):
  PYTHONPATH=python python scripts/phase14_3_mcp_collector.py --duration-sec 60 --summary-only
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from yq.research.mcp_collector import DEFAULT_TOOLS, MCPCollector  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Resumable bounded Order Flow MCP collector (research only)")
    ap.add_argument("--duration-sec", type=float, default=60.0)
    ap.add_argument("--max-calls", type=int, default=None)
    ap.add_argument("--rate", type=float, default=1.0, help="max requests per second")
    ap.add_argument("--max-events", type=int, default=10_000)
    ap.add_argument("--output-dir", default=str(ROOT / "data" / "research" / "phase14_3" / "mcp_collector"))
    ap.add_argument("--endpoint", default="http://127.0.0.1:3333/mcp")
    ap.add_argument("--health-endpoint", default="http://127.0.0.1:3333/health")
    ap.add_argument("--symbols", default="", help="comma-separated canonical symbols (default: enabled config pairs)")
    ap.add_argument("--tools", default=",".join(DEFAULT_TOOLS))
    ap.add_argument("--summary-only", action="store_true")
    args = ap.parse_args()

    from yq.providers.orderflow_mcp.config import load_orderflow_config
    cfg = load_orderflow_config(overrides={
        "enabled": True, "transport": "http", "endpoint": args.endpoint,
        "health_endpoint": args.health_endpoint, "max_requests_per_sec": args.rate,
        "max_concurrency": 1, "timeout_sec": 10.0,
    })
    pairs = [p for p in cfg.get("pairs", []) if p.get("enabled")]
    if args.symbols:
        want = {s.strip().upper() for s in args.symbols.split(",") if s.strip()}
        pairs = [p for p in pairs if str(p.get("symbol", "")).upper() in want]
    symbols = [{"symbol": p["symbol"], "mcp_symbol": p.get("mcp_symbol", p["symbol"]),
                "venue": p.get("venue", "all"), "market_type": p.get("market_type", "perp")} for p in pairs]
    tools = [t.strip() for t in args.tools.split(",") if t.strip()]
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    collector = MCPCollector(
        out_dir, symbols=symbols, tools=tools, cfg=cfg,
        max_requests_per_sec=args.rate, max_events=args.max_events,
    )
    state = collector.run(args.duration_sec, max_calls=args.max_calls)
    summary = collector.summary()
    (out_dir / "collector_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True, default=str),
                                                    encoding="utf-8")
    if not summary.get("events_written") and summary.get("status") == "COMPLETED":
        print(json.dumps({
            "ok": False,
            "status": summary["status"],
            "reason": "No MCP provider reachable (endpoint configured but connection failed). "
                      "Start the local Order Flow MCP server or point --endpoint at a reachable server.",
            "events_written": summary["events_written"],
            "errors": summary["errors"],
            "last_error": summary.get("last_error"),
            "summary_path": str(out_dir / "collector_summary.json"),
            "research_only": True, "live_authorized": "UNREACHABLE",
        }, indent=1))
        return 2
    print(json.dumps({
        "ok": True, "status": summary["status"], "events_written": summary["events_written"],
        "last_run_events": state.get("last_run_events"), "requests": summary["requests"],
        "duplicates_skipped": summary["duplicates_skipped"], "reconnects": summary["reconnects"],
        "symbols_covered": len(summary["symbol_coverage"] or {}),
        "tools_seen": len(summary["tool_coverage"] or {}),
        "summary_path": str(out_dir / "collector_summary.json"),
        "research_only": True, "live_authorized": "UNREACHABLE",
    }, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
