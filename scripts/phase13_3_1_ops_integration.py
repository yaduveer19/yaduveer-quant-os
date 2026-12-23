#!/usr/bin/env python
"""Phase 13.3.1 — Ops Center backend integration layer.

Connects to the existing local backend through its documented read-only API.
Uses configurable backend URL, defaulting to http://127.0.0.1:8765.
Does not start duplicate trading or scanning loops.
Does not create duplicate runtime instances.
Handles backend unavailable, timeout and malformed responses.
Shows NOT_AVAILABLE when a metric is missing.
Never fabricates data.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))

DEFAULT_BACKEND_URL = "http://127.0.0.1:8765"
OPS_HOST = "127.0.0.1"
OPS_PORT = 8087

# Connection state tracking
_connection_state = {"state": "DISCONNECTED", "last_check_ms": 0, "errors": 0}


def _fetch_backend(path: str, backend_url: str, timeout: float = 5.0) -> tuple[dict | None, str]:
    """Fetch from backend. Returns (data, error_message). Never fabricates."""
    url = f"{backend_url.rstrip('/')}{path}"
    try:
        req = Request(url, headers={"Accept": "application/json"})
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data, ""
    except HTTPError as e:
        return None, f"HTTP {e.code}: {e.reason}"
    except URLError as e:
        return None, f"URLError: {e.reason}"
    except (json.JSONDecodeError, ValueError) as e:
        return None, f"Malformed response: {e}"
    except Exception as e:
        return None, f"Error: {type(e).__name__}: {e}"


def _get_backend_health(backend_url: str) -> dict:
    """Get backend health status."""
    data, err = _fetch_backend("/api/health", backend_url)
    if data is not None:
        _connection_state["state"] = "CONNECTED"
        _connection_state["errors"] = 0
        return {"status": "CONNECTED", "data": data}
    _connection_state["errors"] += 1
    if _connection_state["errors"] >= 3:
        _connection_state["state"] = "DISCONNECTED"
    else:
        _connection_state["state"] = "DEGRADED"
    return {"status": _connection_state["state"], "error": err}


def _get_stream_status(backend_url: str) -> dict:
    """Get stream status from backend."""
    data, err = _fetch_backend("/api/stream/status", backend_url)
    if data is not None:
        return data
    return {"status": "NOT_AVAILABLE", "error": err}


def _get_storage_status(backend_url: str) -> dict:
    """Get storage status from backend."""
    data, err = _fetch_backend("/api/storage/status", backend_url)
    if data is not None:
        return data
    return {"status": "NOT_AVAILABLE", "error": err}


def _get_reliability(backend_url: str) -> dict:
    """Get reliability status from backend."""
    data, err = _fetch_backend("/api/reliability", backend_url)
    if data is not None:
        return data
    return {"status": "NOT_AVAILABLE", "error": err}


def _get_state(backend_url: str) -> dict:
    """Get state from backend."""
    data, err = _fetch_backend("/api/state", backend_url)
    if data is not None:
        return data
    return {"status": "NOT_AVAILABLE", "error": err}


def _get_orderflow_status(backend_url: str) -> dict:
    """Phase 14.1 Order Flow MCP multi-pair monitor (read-only)."""
    data, err = _fetch_backend("/api/orderflow/status", backend_url)
    if data is not None:
        return data
    return {"status": "NOT_AVAILABLE", "error": err}


def _get_evidence_status(backend_url: str) -> dict:
    """Phase 14.4 evidence factory status (read-only, never fabricates)."""
    data, err = _fetch_backend("/api/evidence/status", backend_url)
    if data is not None:
        return data
    return {"status": "NOT_AVAILABLE", "error": err}


def _get_evidence_readiness(backend_url: str) -> dict:
    """Phase 14.4 per-symbol data readiness (read-only)."""
    data, err = _fetch_backend("/api/evidence/readiness", backend_url)
    if data is not None:
        return data
    return {"status": "NOT_AVAILABLE", "error": err}


RESEARCH_ENDPOINTS = ("/api/research/features", "/api/research/regime",
                      "/api/research/strategies", "/api/research/signals",
                      "/api/research/data-quality")
DATA_DISTINCTIONS = [
    "LIVE PUBLIC MARKET DATA", "HISTORICAL DATA", "REPLAY DATA",
    "SYNTHETIC DATA", "PAPER RESEARCH", "UNAVAILABLE DATA",
]


def _get_research_endpoint(backend_url: str, endpoint: str, symbol: str = "BTCUSDT") -> dict:
    """Phase 14.2 read-only research endpoint (never fabricates data)."""
    from urllib.parse import quote
    sym = (symbol or "BTCUSDT").strip().upper()[:24]
    data, err = _fetch_backend(f"{endpoint}?symbol={quote(sym)}", backend_url)
    if data is not None:
        return data
    return {"status": "NOT_AVAILABLE", "error": err}


def _get_research_bundle(backend_url: str, symbol: str = "BTCUSDT") -> dict:
    """Collect the five Phase 14.2 read-only research endpoints for one symbol."""
    out = {"symbol": symbol}
    for ep in RESEARCH_ENDPOINTS:
        key = ep.rsplit("/", 1)[-1].replace("-", "_")
        out[key] = _get_research_endpoint(backend_url, ep, symbol)
    return out


def _get_full_status(backend_url: str) -> dict:
    """Aggregate all backend data. Never fabricates."""
    now = int(time.time() * 1000)
    _connection_state["last_check_ms"] = now

    health = _get_backend_health(backend_url)
    if health["status"] != "CONNECTED":
        return {
            "connection_state": health["status"],
            "backend_url": backend_url,
            "last_check_ms": now,
            "error": health.get("error", ""),
            "system": {"status": "NOT_AVAILABLE"},
            "feed": {"status": "NOT_AVAILABLE"},
            "storage": {"status": "NOT_AVAILABLE"},
            "reliability": {"status": "NOT_AVAILABLE"},
            "state": {"status": "NOT_AVAILABLE"},
            "research": {"status": "NOT_AVAILABLE"},
            "evidence": {"status": "NOT_AVAILABLE"},
            "data_distinctions": DATA_DISTINCTIONS,
            "safety": {
                "production_auth_trading": "BLOCKED",
                "real_money_orders": "DISABLED",
                "withdrawal": "DISABLED",
                "transfer": "DISABLED",
                "LIVE_AUTHORIZED": "UNREACHABLE",
            },
        }

    stream = _get_stream_status(backend_url)
    storage = _get_storage_status(backend_url)
    reliability = _get_reliability(backend_url)
    state = _get_state(backend_url)
    orderflow = _get_orderflow_status(backend_url)

    return {
        "connection_state": "CONNECTED",
        "backend_url": backend_url,
        "last_check_ms": now,
        "system": {
            "status": stream.get("overall_status", "NOT_AVAILABLE"),
            "data_mode": stream.get("data_mode", "NOT_AVAILABLE"),
            "label": stream.get("label", "NOT_AVAILABLE"),
            "symbols": stream.get("symbols", []),
        },
        "feed": {
            "overall_status": stream.get("overall_status", "NOT_AVAILABLE"),
            "connector": stream.get("connector", {}),
            "dq": stream.get("dq", {}),
            "reconnects": stream.get("connector", {}).get("reconnect_count", "NOT_AVAILABLE"),
        },
        "storage": storage,
        "reliability": reliability,
        "state": state,
                    "orderflow": orderflow,
            "research": _get_research_bundle(backend_url, "BTCUSDT"),
            "evidence": _get_evidence_status(backend_url),
            "data_distinctions": DATA_DISTINCTIONS,
            "safety": {
                "production_auth_trading": "BLOCKED",
                "real_money_orders": "DISABLED",
                "withdrawal": "DISABLED",
                "transfer": "DISABLED",
                "LIVE_AUTHORIZED": "UNREACHABLE",
            },
        }


class OpsCenterHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, data, status=200):
        body = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html):
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/health":
            self._send_json({"ok": True, "timestamp_ms": int(time.time() * 1000)})
        elif path == "/api/status":
            backend_url = getattr(self.server, "backend_url", DEFAULT_BACKEND_URL)
            self._send_json(_get_full_status(backend_url))
        elif path == "/api/orderflow":
            backend_url = getattr(self.server, "backend_url", DEFAULT_BACKEND_URL)
            self._send_json(_get_orderflow_status(backend_url))
        elif path in RESEARCH_ENDPOINTS:
            backend_url = getattr(self.server, "backend_url", DEFAULT_BACKEND_URL)
            sym = "BTCUSDT"
            for part in (parsed.query or "").split("&"):
                if part.startswith("symbol="):
                    sym = part.split("=", 1)[1] or "BTCUSDT"
            self._send_json(_get_research_endpoint(backend_url, path, sym))
        elif path == "/api/research":
            backend_url = getattr(self.server, "backend_url", DEFAULT_BACKEND_URL)
            sym = "BTCUSDT"
            for part in (parsed.query or "").split("&"):
                if part.startswith("symbol="):
                    sym = part.split("=", 1)[1] or "BTCUSDT"
            self._send_json(_get_research_bundle(backend_url, sym))
        elif path == "/api/evidence":
            backend_url = getattr(self.server, "backend_url", DEFAULT_BACKEND_URL)
            self._send_json(_get_evidence_status(backend_url))
        elif path == "/api/evidence/readiness":
            backend_url = getattr(self.server, "backend_url", DEFAULT_BACKEND_URL)
            self._send_json(_get_evidence_readiness(backend_url))
        elif path == "/api/connection":
            self._send_json({
                "state": _connection_state["state"],
                "last_check_ms": _connection_state["last_check_ms"],
                "errors": _connection_state["errors"],
            })
        elif self.path == "/":
            html_path = Path(ROOT) / "desktop" / "ops_center" / "index.html"
            if html_path.exists():
                self._send_html(html_path.read_text(encoding="utf-8"))
            else:
                self._send_html("<html><body><h1>Ops Center</h1></body></html>")
        else:
            self.send_response(404)
            self.end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "http://127.0.0.1")
        self.send_header("Access-Control-Allow-Methods", "GET")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()


def main():
    ap = argparse.ArgumentParser(description="Phase 13.3.1 Ops Center with backend integration")
    ap.add_argument("--host", default=OPS_HOST)
    ap.add_argument("--port", type=int, default=OPS_PORT)
    ap.add_argument("--backend-url", default=DEFAULT_BACKEND_URL,
                    help=f"Backend URL (default: {DEFAULT_BACKEND_URL})")
    args = ap.parse_args()

    server = HTTPServer((args.host, args.port), OpsCenterHandler)
    server.backend_url = args.backend_url

    print(f"[ops_center] Serving at http://{args.host}:{args.port}")
    print(f"[ops_center] Backend: {args.backend_url}")
    print(f"[ops_center] Press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[ops_center] Stopped.")
        server.server_close()


if __name__ == "__main__":
    main()
