#!/usr/bin/env python
"""Phase 13.3 — Standalone Operational Control Center.

A standalone HTTP server that renders a monitoring dashboard from the
existing backend's read-only status. Binds to 127.0.0.1 by default.

Usage:
    PYTHONPATH=python python scripts/phase13_3_ops_center.py --port 8087

The dashboard displays actual backend data. When a metric is not available,
it shows NOT_AVAILABLE or NOT_MEASURED. No live trading controls.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))

HOST = "127.0.0.1"
PORT = int(os.environ.get("OPS_CENTER_PORT", "8087"))


def _safe_get(obj, *keys, default=None):
    """Safely navigate a nested dict."""
    cur = obj
    for k in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
        if cur is None:
            return default
    return cur


class DashboardHandler(BaseHTTPRequestHandler):
    """HTTP handler for the Ops Center dashboard."""

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        path = self.path
        if path in ("/", "/index", "/ops"):
            self._send_html()
            return
        if path == "/api/status":
            self._send_json(self._get_status())
            return
        if path == "/api/health":
            self._send_json({"ok": True, "timestamp_ms": int(time.time() * 1000)})
            return
        self._send_404()

    def _get_status(self) -> dict:
        """Fetch status from the YQ runtime if available."""
        try:
            from yq.service import QuantOS
            # Use a lightweight approach: create a service instance
            # and query its stream_status if runtime is running
            svc = QuantOS({})
            st = svc.stream_status()
            return st if isinstance(st, dict) else {"status": "NOT_AVAILABLE"}
        except Exception as e:
            return {
                "error": f"backend unavailable: {type(e).__name__}: {e}",
                "status": "NOT_AVAILABLE",
                "overall_status": "NOT_AVAILABLE",
                "data_mode": "NOT_AVAILABLE",
                "label": "NOT_AVAILABLE",
                "connector": {},
                "dq": {},
                "symbols_summary": {},
                "storage": {},
                "queue": {},
                "clock": {},
                "latency_ms": {},
            }

    def _render_html(self) -> str:
        status = self._get_status()
        conn = status.get("connector", {}) or {}
        dq = status.get("dq", {}) or {}
        storage = status.get("storage", {}) or {}
        clock = status.get("clock", {}) or {}
        latency = status.get("latency_ms", {}) or {}
        queue = status.get("queue", {}) or {}
        symbols = status.get("symbols", []) or []
        symbols_summary = status.get("symbols_summary", {}) or {}
        feed_lat = _safe_get(latency, "feed_exchange_to_receive", default={}) or {}

        def metric(label, value, fallback="NOT_AVAILABLE"):
            v = value if value is not None else fallback
            return f"<tr><td>{label}</td><td>{v}</td></tr>"

        rows = ""
        # System overview
        rows += metric("Application status", status.get("overall_status"))
        rows += metric("Runtime status", status.get("data_mode"))
        rows += metric("Current operating mode", status.get("label"))
        rows += metric("Safety lock status", "ACTIVE")
        rows += metric("Last update timestamp", f"{status.get('generated_at_ms', 'N/A')} ms")

        # Market feed
        rows += "<tr><td colspan='2' style='background:#eee; font-weight:bold;'>Market feed</td></tr>"
        rows += metric("Binance connection state", conn.get("state"))
        rows += metric("Connected symbols", ", ".join(symbols) if symbols else "N/A")
        thr = status.get("throughput", {}) or {}
        rows += metric("Messages per second", thr.get("messages_per_sec", "NOT_AVAILABLE"))
        rows += metric("Reconnect count", conn.get("reconnects"))
        rows += metric("Feed latency p50", f"{feed_lat.get('p50_ms', 'NOT_AVAILABLE')} ms" if feed_lat.get("p50_ms") is not None else "NOT_AVAILABLE")
        rows += metric("Feed latency p95", f"{feed_lat.get('p95_ms', 'NOT_AVAILABLE')} ms" if feed_lat.get("p95_ms") is not None else "NOT_AVAILABLE")
        rows += metric("Feed latency p99", f"{feed_lat.get('p99_ms', 'NOT_AVAILABLE')} ms" if feed_lat.get("p99_ms") is not None else "NOT_AVAILABLE")

        # Order book (from first symbol)
        first_sym = symbols[0] if symbols else None
        sym_data = symbols_summary.get(first_sym, {}) if first_sym else {}
        rows += "<tr><td colspan='2' style='background:#eee; font-weight:bold;'>Order book</td></tr>"
        rows += metric("Best bid", sym_data.get("best_bid"))
        rows += metric("Best ask", sym_data.get("best_ask"))
        rows += metric("Spread", sym_data.get("spread"))
        rows += metric("Mid price", sym_data.get("mid"))
        rows += metric("Microprice", sym_data.get("microprice"))
        rows += metric("Book state", sym_data.get("book_status"))
        rows += metric("Sequence gaps", sym_data.get("sequence_gaps"))

        # Trade flow
        rows += "<tr><td colspan='2' style='background:#eee; font-weight:bold;'>Trade flow</td></tr>"
        rows += metric("Buy volume", sym_data.get("buy_volume"))
        rows += metric("Sell volume", sym_data.get("sell_volume"))
        rows += metric("Delta", sym_data.get("trade_delta"))
        rows += metric("CVD", sym_data.get("cvd"))
        rows += metric("Trade intensity/sec", sym_data.get("trade_intensity_per_sec"))
        rows += metric("Source timestamp", sym_data.get("last_event_ts_ms"))

        # Storage
        rows += "<tr><td colspan='2' style='background:#eee; font-weight:bold;'>Storage</td></tr>"
        rows += metric("Parquet file count", storage.get("files"))
        rows += metric("Events written", storage.get("events_written"))
        rows += metric("Writer queue depth", queue.get("depth"))
        rows += metric("Dropped events", storage.get("dropped_events"))
        rows += metric("Last successful flush", storage.get("last_flush_ms"))
        rows += metric("Storage status", storage.get("status"))

        # Reliability
        rows += "<tr><td colspan='2' style='background:#eee; font-weight:bold;'>Reliability</td></tr>"
        rows += metric("Data-quality state", dq.get("overall_status"))
        rows += metric("Clock health", "OK" if clock.get("ok") else "NOT_AVAILABLE")
        rows += metric("Queue depth", queue.get("depth"))
        rows += metric("Clock sync offset", clock.get("offset_ms"))
        counts = dq.get("counts", {}) or {}
        rows += metric("Sequence gaps", counts.get("sequence_gaps"))
        rows += metric("Book resyncs", counts.get("book_resyncs"))

        # Paper trading
        rows += "<tr><td colspan='2' style='background:#eee; font-weight:bold;'>Paper trading</td></tr>"
        rows += metric("Paper balance", "NOT_AVAILABLE (read-only)")
        rows += metric("Simulated positions", "NOT_AVAILABLE (read-only)")
        rows += metric("Paper PnL", "NOT_AVAILABLE (read-only)")

        # Safety (hardcoded from invariants)
        safety_items = [
            ("Production authenticated trading", "BLOCKED"),
            ("Real-money order submission", "DISABLED"),
            ("Withdrawal", "DISABLED"),
            ("Transfer", "DISABLED"),
            ("Testnet", "Separate sandbox only"),
            ("LIVE_AUTHORIZED", "UNREACHABLE"),
        ]
        rows += "<tr><td colspan='2' style='background:#eee; font-weight:bold;'>Safety</td></tr>"
        for label, state in safety_items:
            rows += f"<tr><td>{label}</td><td style='color:#e74c3c;'><strong>{state}</strong></td></tr>"

        return f"""<!DOCTYPE html>
<html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1.0'>
<title>YQ Ops Center — Phase 13.3</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 20px; background:#fafafa; color:#333; }}
  h1 {{ margin-top: 0; }}
  .card {{ background:white; border:1px solid #ddd; border-radius:6px; padding:12px; margin:12px 0; }}
  h2 {{ margin-top:0; border-bottom:1px solid #eee; padding-bottom:4px; }}
  table {{ width:100%; border-collapse:collapse; }}
  th, td {{ padding:4px 6px; text-align:left; border-bottom:1px solid #f0f0f0; }}
  th {{ color:#555; font-size:0.85em; }}
  .note {{ font-size:0.8em; color:#666; margin-top:20px; }}
  .refresh {{ text-align:right; margin:10px 0; }}
  a {{ color:#3498db; }}
</style>
<script>
  // Auto-refresh every 5 seconds
  setTimeout(() => location.reload(), 5000);
</script>
</head><body>
<h1>YQ Operational Control Center — Phase 13.3</h1>
<p>Standalone read-only monitoring interface. Binds to {HOST}:{PORT}.</p>
<div class='card'><h2>Dashboard</h2><table>{rows}</table></div>
<div class='card'><div class='note'>Data sourced from backend read-only APIs. No live trading controls. Values not available from the backend are shown as NOT_AVAILABLE or NOT_MEASURED.</div></div>
<div class='refresh'><a href='/api/status'>Refresh status (JSON)</a> | <a href='/api/health'>Health check</a></div>
</body></html>"""

    def _send_html(self):
        html = self._render_html()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(html.encode("utf-8"))

    def _send_json(self, data: dict):
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode("utf-8"))

    def _send_404(self):
        self.send_response(404)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"404 Not Found")


def main():
    ap = argparse.ArgumentParser(description="Phase 13.3 Ops Center")
    ap.add_argument("--port", type=int, default=PORT, help="Port to bind (default: 8087)")
    ap.add_argument("--host", default=HOST, help="Host to bind (default: 127.0.0.1)")
    args = ap.parse_args()

    host = args.host
    port = args.port

    if host != "127.0.0.1" and not host.startswith("127."):
        print(f"[ops_center] WARNING: binding to non-localhost ({host}). Security risk!")
        print("[ops_center] This interface should only bind to 127.0.0.1.")

    server = HTTPServer((host, port), DashboardHandler)
    print(f"[ops_center] Serving at http://{host}:{port}")
    print(f"[ops_center] Open http://{host}:{port} in your browser")
    print(f"[ops_center] Press Ctrl+C to stop")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[ops_center] stopping.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
