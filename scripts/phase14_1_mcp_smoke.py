#!/usr/bin/env python
"""Phase 14.1 — bounded real Order Flow MCP connectivity smoke test.

Read-only public data. No orders. Records request/response evidence without
credentials or secrets. Never fabricates results: if the MCP server is not
reachable the report says BLOCKED.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))

from yq.providers.orderflow_mcp.client import OrderFlowMCPClient  # noqa: E402
from yq.providers.orderflow_mcp.config import load_orderflow_config, redact  # noqa: E402
from yq.providers.orderflow_mcp.normalizer import CanonicalNormalizer  # noqa: E402
from yq.providers.orderflow_mcp.universe import MarketUniverse  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Bounded real Order Flow MCP smoke test")
    ap.add_argument("--endpoint", default=os.environ.get("ORDERFLOW_MCP_URL", "http://127.0.0.1:3333/mcp"))
    ap.add_argument("--health-url", default=os.environ.get("ORDERFLOW_MCP_HEALTH_URL", "http://127.0.0.1:3333/health"))
    ap.add_argument("--symbols", default="BTC,ETH")
    ap.add_argument("--timeout", type=float, default=15.0)
    ap.add_argument("--out", default=os.path.join(ROOT, "reports", "phase14_1", "LIVE_SMOKE.json"))
    args = ap.parse_args()

    cfg = load_orderflow_config()
    cfg["endpoint"] = args.endpoint
    cfg["health_endpoint"] = args.health_url
    cfg["timeout_sec"] = args.timeout
    cfg["connect_timeout_sec"] = min(args.timeout, 5.0)
    report: dict = {
        "phase": "14.1", "kind": "ORDERFLOW_MCP_LIVE_SMOKE",
        "checked_at_ms": int(time.time() * 1000),
        "endpoint": redact(args.endpoint, cfg),
        "live_connectivity": "BLOCKED",
        "tools_discovered": [],
        "tools_count": 0,
        "symbols_requested": [s.strip().upper() for s in args.symbols.split(",") if s.strip()],
        "snapshots": {},
        "actions": [],
        "errors": [],
    }
    client = OrderFlowMCPClient(cfg)
    t0 = time.time()
    try:
        connected = client.connect()
        report["actions"].append({"step": "initialize", "ok": bool(connected),
                                  "state": client.state, "last_error": client.last_error})
        if not connected:
            report["errors"].append(f"connect failed: {client.last_error_kind}: {client.last_error}")
            raise SystemExit(_finish(report, args.out))
        report["protocol_version"] = client.protocol_version
        report["server_info"] = client.server_info
        report["capabilities"] = client.capabilities
        tools = client.discover_tools()
        report["tools_discovered"] = sorted(tools.keys())
        report["tools_count"] = len(tools)
        report["actions"].append({"step": "tools/list", "ok": True, "count": len(tools)})

        # list_markets -> dynamic symbol discovery evidence (bounded)
        lm = client.call_tool("list_markets", {"limit": 30})
        assets = lm.get("assets") or []
        report["list_markets"] = {"count": lm.get("count"), "returned": len(assets),
                                  "columns": lm.get("columns"),
                                  "perp_venues": lm.get("perp_venues"),
                                  "spot_venues": lm.get("spot_venues"),
                                  "sample_assets": assets[:5]}
        report["actions"].append({"step": "tools/call list_markets", "ok": True, "count": lm.get("count")})

        universe = MarketUniverse(cfg)
        disc = universe.apply_discovery(lm)
        report["universe_discovery"] = {"checked": disc.get("checked"),
                                        "supported": disc.get("supported"),
                                        "unsupported": disc.get("unsupported")}
        normalizer = CanonicalNormalizer(stale_ms=120000, clock_skew_ms=15000,
                                         symbol_map=universe.symbol_map)
        for sym in report["symbols_requested"]:
            s0 = time.time()
            try:
                snap = client.call_tool("get_market_snapshot", {"symbol": sym, "wait_seconds": 3})
                latency_ms = round((time.time() - s0) * 1000.0, 1)
                outcome = normalizer.normalize("get_market_snapshot", {"symbol": sym}, snap)
                price = snap.get("price") or {}
                conns = snap.get("connections") or []
                report["snapshots"][sym] = {
                    "ok": bool(outcome.get("events")),
                    "latency_ms": latency_ms,
                    "provider_status": snap.get("status"),
                    "warming_up": snap.get("warming_up"),
                    "stream_age_s": snap.get("stream_age_s"),
                    "market": snap.get("market"),
                    "price": {k: price.get(k) for k in ("last", "mid", "spread_bps")},
                    "vwap": (snap.get("session") or {}).get("vwap"),
                    "delta": (snap.get("session") or {}).get("delta"),
                    "connections_live": sum(1 for c in conns if c.get("status") == "live"),
                    "connections_total": len(conns),
                    "venues": [(c.get("venue"), c.get("status")) for c in conns][:12],
                    "normalized_event_type": outcome.get("meta", {}).get("event_type"),
                    "quality": outcome.get("quality"),
                    "flags": outcome.get("flags"),
                    "errors": outcome.get("errors"),
                }
                report["actions"].append({"step": f"tools/call get_market_snapshot {sym}",
                                          "ok": bool(outcome.get("events")), "latency_ms": latency_ms})
            except Exception as exc:
                report["errors"].append(f"{sym}: {getattr(exc, 'kind', '')} {getattr(exc, 'message', str(exc))}"[:300])
                report["actions"].append({"step": f"tools/call get_market_snapshot {sym}", "ok": False})
        if any(v.get("ok") for v in report["snapshots"].values()):
            report["live_connectivity"] = "VERIFIED"
        report["health_probe"] = client.check_health()
    except SystemExit:
        raise
    except Exception as exc:
        report["errors"].append(f"{type(exc).__name__}: {getattr(exc, 'message', str(exc))}"[:300])
    finally:
        try:
            client.close()
        except Exception:
            pass
        report["duration_ms"] = round((time.time() - t0) * 1000.0, 1)
    return _finish(report, args.out)


def _finish(report: dict, out_path: str) -> int:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"[smoke] live_connectivity={report.get('live_connectivity')} "
          f"tools={report.get('tools_count')} endpoint={report.get('endpoint')}")
    for sym, snap in (report.get("snapshots") or {}).items():
        if snap.get("ok"):
            print(f"[smoke] {sym}: mid={snap.get('price', {}).get('mid')} "
                  f"live_venues={snap.get('connections_live')}/{snap.get('connections_total')} "
                  f"latency_ms={snap.get('latency_ms')}")
    if report.get("errors"):
        print(f"[smoke] errors: {report['errors'][:3]}")
    print(f"[smoke] report: {out_path}")
    return 0 if report.get("live_connectivity") == "VERIFIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
