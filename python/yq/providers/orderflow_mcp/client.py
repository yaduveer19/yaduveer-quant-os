"""Order Flow MCP client: lifecycle, discovery, invocation, health.

Verified protocol facts (zadescoxp/order-flow-mcp v0.1.0):
  * Streamable HTTP POST /mcp, JSON-RPC 2.0, stateless (no session id).
  * initialize -> protocolVersion / capabilities / serverInfo / instructions.
  * notifications/initialized (best effort, 202 on HTTP).
  * tools/list -> {result: {tools: [{name, description, inputSchema, annotations}]}}
  * tools/call -> {result: {content: [{type: "text", text: "<json>"}], isError?: bool}}
  * GET /health -> {ok, version, markets}

All tool calls are read-only market-data requests. No order execution exists.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from typing import Any, Callable

from .config import get_token, redact
from .transport import HttpMCPTransport, MCPTransport, StdioMCPTransport, TransportError

logger = logging.getLogger("yq.orderflow_mcp")

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "yaduveer-quant-os", "version": "0.1.0"}

# Tools verified in order-flow-mcp/src/server.ts that only read market data or
# manage which markets stream. No order execution tools exist in the server.
READ_ONLY_TOOLS = frozenset({
    "list_markets", "get_market_snapshot", "get_footprint", "get_volume_profile",
    "get_order_book", "get_trades", "get_big_trades", "get_flow_series",
    "get_derivatives", "get_liquidations", "get_microstructure_events",
    "get_venue_comparison", "get_liquidity_heatmap", "get_spot_perp_flow",
    "get_liquidation_levels", "get_surface", "scan_markets", "watch_markets",
    "list_active_markets",
})
# Tools intentionally never called by this client (interactive / browser / blocking).
BLOCKED_TOOLS = frozenset({"open_screener", "wait_for", "unwatch_market"})

CLIENT_STATES = ("DISCONNECTED", "CONNECTING", "CONNECTED", "RECONNECTING", "STOPPED")
RETRYABLE_KINDS = frozenset({"TIMEOUT", "CONNECTION", "RATE_LIMIT", "HTTP"})


class MCPError(Exception):
    def __init__(self, kind: str, message: str, *, status_code: int | None = None,
                 retry_after_ms: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.status_code = status_code
        self.retry_after_ms = retry_after_ms


def _classify_rpc_error(err: Any) -> MCPError:
    code = None
    msg = ""
    if isinstance(err, dict):
        code = err.get("code")
        msg = str(err.get("message") or "")
    low = msg.lower()
    if "unauthor" in low or "token" in low:
        kind = "AUTH"
    elif "rate" in low or "limit" in low:
        kind = "RATE_LIMIT"
    else:
        kind = "PROTOCOL"
    return MCPError(kind, f"JSON-RPC error {code}: {msg[:240]}")


def build_transport(cfg: dict | None = None, *, cfg_full: dict | None = None,
                    client: Any = None) -> MCPTransport:
    """Build the verified transport from config. HTTP is the recommended mode."""
    base = cfg or {}
    transport = str(base.get("transport") or "http").lower()
    token = get_token(base)
    if transport == "stdio":
        cmd = list((base.get("stdio") or {}).get("command") or ["npx", "-y", "github:zadescoxp/order-flow-mcp"])
        return StdioMCPTransport(cmd, cfg=base)
    return HttpMCPTransport(
        str(base.get("endpoint") or "http://127.0.0.1:3333/mcp"),
        health_endpoint=base.get("health_endpoint"),
        token=token,
        timeout_sec=float(base.get("timeout_sec", 8.0)),
        connect_timeout_sec=float(base.get("connect_timeout_sec", 3.0)),
        cfg=base, client=client,
    )


class OrderFlowMCPClient:
    """Connection manager for the Order Flow MCP server."""

    def __init__(self, cfg: dict, *, transport: MCPTransport | None = None,
                 clock: Callable[[], int] | None = None,
                 sleep_fn: Callable[[float], None] | None = None) -> None:
        self.cfg = dict(cfg or {})
        self.clock = clock or (lambda: int(time.time() * 1000))
        self._sleep = sleep_fn or time.sleep
        self.transport = transport or build_transport(self.cfg)
        self.timeout_sec = float(self.cfg.get("timeout_sec", 8.0))
        self.connect_timeout_sec = float(self.cfg.get("connect_timeout_sec", 3.0))
        self.retry_attempts = max(0, int(self.cfg.get("retry_attempts", 2)))
        backoffs = self.cfg.get("retry_backoff_ms") or [300, 800]
        self.retry_backoff_s = [max(0.0, float(x) / 1000.0) for x in backoffs] or [0.3]
        self.reconnect_interval_s = max(0.0, float(self.cfg.get("reconnect_interval_ms", 5000)) / 1000.0)
        self.reconnect_max_backoff_s = max(self.reconnect_interval_s,
                                          float(self.cfg.get("reconnect_max_backoff_ms", 60000)) / 1000.0)
        self._lock = threading.RLock()
        self.state = "DISCONNECTED"
        self._ever_connected = False
        self._next_id = 1
        self.tools: dict[str, dict] = {}
        self.tools_discovered = False
        self.protocol_version: str | None = None
        self.server_info: dict | None = None
        self.capabilities: dict = {}
        self.instructions: str = ""
        self.health_payload: dict | None = None
        self.connected_since_ms: int | None = None
        self._ever_connected = False
        self.last_ok_ms: int | None = None
        self.last_error: str | None = None
        self.last_error_kind: str | None = None
        self.consecutive_failures = 0
        self.reconnect_attempts = 0
        self.reconnects = 0
        self._last_connect_try_ms = 0
        self._reconnect_backoff_s = self.reconnect_interval_s
        self._own_open = False
        self._cooldown_until = 0.0
        self._tool_metrics: dict[str, dict] = {}
        self._latencies: deque[float] = deque(maxlen=200)
        self.requests = 0
        self.errors = 0
        self.rate_limited = 0
        self.timeouts = 0
        self.tool_errors = 0
        self.total_tool_calls = 0

    # ------------------------------------------------------------- helpers
    def _log(self, level: int, msg: str) -> None:
        logger.log(level, "[orderflow_mcp] %s", redact(msg, self.cfg))

    def _record_error(self, kind: str, message: str) -> None:
        with self._lock:
            self.errors += 1
            self.consecutive_failures += 1
            self.last_error_kind = kind
            self.last_error = redact(message, self.cfg)[:300]
            if kind == "TIMEOUT":
                self.timeouts += 1
            elif kind == "RATE_LIMIT":
                self.rate_limited += 1
            if self.state == "CONNECTED" and kind in ("AUTH", "CONNECTION", "TIMEOUT", "RATE_LIMIT"):
                self.state = "RECONNECTING"
        self._log(logging.WARNING, f"error kind={kind} message={message}")

    def _record_latency(self, ms: float) -> None:
        if ms >= 0:
            self._latencies.append(ms)

    def _require_connected(self) -> None:
        if self.state != "CONNECTED":
            raise MCPError("NOT_CONNECTED", f"provider not connected (state={self.state})")

    # ------------------------------------------------------------- connection
    def connect(self) -> bool:
        """Initialize the MCP session. Returns True when CONNECTED."""
        with self._lock:
            if self.state == "CONNECTED":
                return True
            self.state = "CONNECTING"
            self.reconnect_attempts += 1
            self._last_connect_try_ms = self.clock()
        try:
            if not self._own_open:
                self.transport.open()
                self._own_open = True
            result = self._rpc_raw("initialize", {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            }, timeout=self.connect_timeout_sec, retries=self.retry_attempts, allow_disconnected=True)
            if not isinstance(result, dict) or "protocolVersion" not in result:
                raise MCPError("PROTOCOL", "initialize result missing protocolVersion")
            if not isinstance(result.get("serverInfo"), dict):
                raise MCPError("PROTOCOL", "initialize result missing serverInfo")
            with self._lock:
                self.protocol_version = str(result.get("protocolVersion"))
                self.server_info = dict(result.get("serverInfo") or {})
                self.capabilities = dict(result.get("capabilities") or {})
                self.instructions = str(result.get("instructions") or "")[:4000]
                already = self._ever_connected
                self.state = "CONNECTED"
                self._ever_connected = True
                self.connected_since_ms = self.connected_since_ms or self.clock()
                self.last_ok_ms = self.clock()
                self.last_error = None
                self.last_error_kind = None
                self.consecutive_failures = 0
                if already:
                    self.reconnects += 1
            try:
                self.transport.send_notification({"jsonrpc": "2.0", "method": "notifications/initialized"})
            except Exception:
                pass  # best effort; stateless HTTP server returns 202
            self._reconnect_backoff_s = self.reconnect_interval_s
            self._log(logging.INFO, f"connected server={self.server_info} protocol={self.protocol_version}")
            return True
        except (TransportError, MCPError) as exc:
            kind = getattr(exc, "kind", "PROTOCOL")
            msg = getattr(exc, "message", str(exc))
            self._record_error(kind, msg)
            with self._lock:
                self.state = "RECONNECTING" if self.state != "STOPPED" else "STOPPED"
            return False
        except Exception as exc:
            self._record_error("PROTOCOL", f"{type(exc).__name__}: {exc}")
            with self._lock:
                self.state = "RECONNECTING"
            return False

    def ensure_connected(self) -> bool:
        """Reconnect with bounded exponential backoff if the connection is down."""
        if self.state == "CONNECTED":
            return True
        if self.state == "STOPPED":
            return False
        now = self.clock()
        wait_ms = (self.reconnect_interval_s + self._reconnect_backoff_s) * 1000
        if self._last_connect_try_ms and (now - self._last_connect_try_ms) < max(
                self.reconnect_interval_s * 1000, self._reconnect_backoff_s * 1000):
            return False
        if self.connect():
            return True
        self._reconnect_backoff_s = min(self.reconnect_max_backoff_s,
                                        max(self.reconnect_interval_s, self._reconnect_backoff_s * 2.0))
        return False

    def close(self) -> None:
        with self._lock:
            self.state = "STOPPED"
        try:
            self.transport.close()
        except Exception:
            pass
        self._own_open = False
        self._log(logging.INFO, "closed")

    def reconnect(self) -> bool:
        """Force close + connect (used by tests and runtime on repeated failures)."""
        try:
            self.transport.close()
        except Exception:
            pass
        self._own_open = False
        with self._lock:
            self.state = "RECONNECTING"
            self.connected_since_ms = None
        return self.connect()

    # ------------------------------------------------------------- RPC
    def _rpc_raw(self, method: str, params: dict, *, timeout: float | None = None,
                 retries: int | None = None, allow_disconnected: bool = False) -> dict:
        """Send one JSON-RPC request with correlation check and bounded retries."""
        if not allow_disconnected and self.state != "CONNECTED":
            raise MCPError("NOT_CONNECTED", f"provider not connected (state={self.state})")
        attempts = self.retry_attempts if retries is None else max(0, int(retries))
        last: Exception | None = None
        for attempt in range(attempts + 1):
            # Respect server rate-limit cooldown (bounded).
            cool = self._cooldown_until - time.monotonic()
            if cool > 0:
                self._sleep(min(cool, 2.0))
            with self._lock:
                req_id = self._next_id
                self._next_id += 1
                self.requests += 1
            payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
            t0 = time.monotonic()
            try:
                resp = self.transport.send_request(payload, float(timeout or self.timeout_sec))
                self._record_latency((time.monotonic() - t0) * 1000.0)
                if not isinstance(resp, dict):
                    raise MCPError("PROTOCOL", "response is not an object")
                if resp.get("id") != req_id:
                    raise MCPError("PROTOCOL", f"request/response id mismatch: sent {req_id} got {resp.get('id')}")
                if "error" in resp and resp.get("error") is not None:
                    raise _classify_rpc_error(resp.get("error"))
                if "result" not in resp:
                    raise MCPError("PROTOCOL", "response missing result")
                with self._lock:
                    self.last_ok_ms = self.clock()
                    self.consecutive_failures = 0
                return resp.get("result")
            except TransportError as exc:
                if exc.kind == "RATE_LIMIT":
                    retry_ms = exc.retry_after_ms if exc.retry_after_ms is not None else 1000
                    self._cooldown_until = time.monotonic() + min(max(retry_ms, 100), 5000) / 1000.0
                last = MCPError(exc.kind, redact(exc.message, self.cfg))
            except MCPError as exc:
                last = exc
            except Exception as exc:
                last = MCPError("PROTOCOL", f"{type(exc).__name__}: {exc}")
            err = last if isinstance(last, MCPError) else MCPError("PROTOCOL", str(last))
            self._log(logging.DEBUG, f"{method} attempt={attempt + 1} failed kind={err.kind}: {err.message}")
            if err.kind not in RETRYABLE_KINDS or attempt >= attempts:
                break
            delay = self.retry_backoff_s[min(attempt, len(self.retry_backoff_s) - 1)]
            if err.kind == "RATE_LIMIT" and err.retry_after_ms:
                delay = min(5.0, err.retry_after_ms / 1000.0)
            if delay > 0:
                self._sleep(delay)
        assert last is not None
        if isinstance(last, MCPError):
            raise last
        raise MCPError("PROTOCOL", str(last))

    def rpc(self, method: str, params: dict | None = None, **kw: Any) -> dict:
        return self._rpc_raw(method, params or {}, **kw)

    # ------------------------------------------------------------- discovery
    def discover_tools(self) -> dict[str, dict]:
        """tools/list (paginated). Stores tool schemas discovered from the server."""
        tools: dict[str, dict] = {}
        cursor: str | None = None
        for _ in range(10):
            params = {"cursor": cursor} if cursor else {}
            try:
                res = self._rpc_raw("tools/list", params)
            except MCPError as exc:
                self._record_error(exc.kind, exc.message)
                raise
            if not isinstance(res, dict) or not isinstance(res.get("tools"), list):
                raise MCPError("PROTOCOL", "tools/list result missing tools list")
            for t in res.get("tools") or []:
                if not isinstance(t, dict) or not isinstance(t.get("name"), str):
                    continue
                tools[t["name"]] = {
                    "name": t["name"],
                    "title": t.get("title"),
                    "description": str(t.get("description") or "")[:2000],
                    "inputSchema": t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {},
                    "annotations": t.get("annotations") if isinstance(t.get("annotations"), dict) else {},
                }
            cursor = res.get("nextCursor")
            if not cursor:
                break
        with self._lock:
            self.tools = tools
            self.tools_discovered = True
        self._log(logging.INFO, f"discovered {len(tools)} tools: {sorted(tools)[:30]}")
        return tools

    def has_tool(self, name: str) -> bool:
        return name in self.tools

    def tool_names(self) -> list[str]:
        return sorted(self.tools.keys())

    def is_allowed_tool(self, name: str) -> bool:
        if name in BLOCKED_TOOLS:
            return False
        if name not in self.tools:
            return False
        if name in READ_ONLY_TOOLS:
            return True
        ann = (self.tools.get(name) or {}).get("annotations") or {}
        return bool(ann.get("readOnlyHint"))

    # ------------------------------------------------------------- tool calls
    def call_tool(self, name: str, arguments: dict | None = None, *,
                  timeout: float | None = None) -> dict:
        """Invoke a discovered read-only tool; parse the compact JSON text result."""
        if not self.tools_discovered:
            raise MCPError("TOOL_NOT_DISCOVERED", "tools have not been discovered yet")
        if name not in self.tools:
            raise MCPError("TOOL_NOT_DISCOVERED", f"tool {name!r} was not discovered from the server")
        if not self.is_allowed_tool(name):
            raise MCPError("TOOL_NOT_ALLOWED", f"tool {name!r} is not an allowed read-only data tool")
        t0 = time.monotonic()
        with self._lock:
            self.total_tool_calls += 1
            tm = self._tool_metrics.setdefault(name, {"count": 0, "errors": 0, "last_latency_ms": None,
                                                     "last_ok_ms": None, "last_error": None})
            tm["count"] += 1
        try:
            result = self._rpc_raw("tools/call", {"name": name, "arguments": dict(arguments or {})},
                                   timeout=timeout)
            parsed = self._parse_tool_result(result)
            with self._lock:
                tm["last_latency_ms"] = round((time.monotonic() - t0) * 1000.0, 2)
                tm["last_ok_ms"] = self.clock()
                tm["last_error"] = None
            return parsed
        except MCPError as exc:
            with self._lock:
                tm["errors"] += 1
                tm["last_error"] = redact(exc.message, self.cfg)[:200]
                if exc.kind == "TOOL_ERROR":
                    self.tool_errors += 1
            if exc.kind not in ("TOOL_NOT_DISCOVERED", "TOOL_NOT_ALLOWED", "TOOL_ERROR"):
                self._record_error(exc.kind, exc.message)
            raise

    def _parse_tool_result(self, result: Any) -> dict:
        if not isinstance(result, dict):
            raise MCPError("PROTOCOL", "tools/call result is not an object")
        content = result.get("content")
        if not isinstance(content, list) or not content:
            raise MCPError("PROTOCOL", "tools/call result missing content")
        text_parts = [c.get("text") for c in content
                      if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str)]
        if not text_parts:
            raise MCPError("PROTOCOL", "tools/call result has no text content")
        text = "\n".join(text_parts)
        if result.get("isError"):
            raise MCPError("TOOL_ERROR", text[:300])
        try:
            obj = json.loads(text)
        except (ValueError, TypeError) as exc:
            raise MCPError("PROTOCOL", f"malformed tool JSON: {exc}")
        if not isinstance(obj, dict):
            return {"value": obj}
        return obj

    # ------------------------------------------------------------- health
    def check_health(self) -> dict:
        """Probe the provider. Uses GET /health when available, else tools/list."""
        health: dict = {"ok": False, "checked_at_ms": self.clock()}
        try:
            transport = self.transport
            if isinstance(transport, HttpMCPTransport) and transport.health_endpoint:
                data = transport.get_health(timeout=min(self.timeout_sec, 5.0))
                self.health_payload = data
                with self._lock:
                    self.last_ok_ms = self.clock()
                    self.consecutive_failures = 0
                health.update({"ok": bool(data.get("ok", True)), "source": "http_health",
                               "version": data.get("version"), "markets": data.get("markets")})
                return health
            res = self._rpc_raw("tools/list", {})
            ok = isinstance(res, dict) and isinstance(res.get("tools"), list)
            health.update({"ok": ok, "source": "tools_list", "tools": len(res.get("tools", [])) if ok else 0})
            return health
        except Exception as exc:
            kind = getattr(exc, "kind", "PROTOCOL")
            msg = getattr(exc, "message", str(exc))
            self._record_error(kind, msg)
            health.update({"ok": False, "error_kind": kind,
                           "error": redact(msg, self.cfg)[:200]})
            return health

    def health(self) -> dict:
        lat = sorted(self._latencies)
        n = len(lat)
        with self._lock:
            return {
                "provider": "orderflow_mcp",
                "state": self.state,
                "connected": self.state == "CONNECTED",
                "transport": str(self.cfg.get("transport") or "http"),
                "endpoint": redact(self.cfg.get("endpoint") or "", self.cfg),
                "connected_since_ms": self.connected_since_ms,
                "last_ok_ms": self.last_ok_ms,
                "last_error": self.last_error,
                "last_error_kind": self.last_error_kind,
                "consecutive_failures": self.consecutive_failures,
                "reconnect_attempts": self.reconnect_attempts,
                "reconnects": self.reconnects,
                "requests": self.requests,
                "errors": self.errors,
                "timeouts": self.timeouts,
                "rate_limited": self.rate_limited,
                "tool_errors": self.tool_errors,
                "tool_calls": self.total_tool_calls,
                "tools_discovered": len(self.tools),
                "tools_discovered_flag": self.tools_discovered,
                "tool_names": sorted(self.tools.keys()),
                "server_info": self.server_info,
                "protocol_version": self.protocol_version,
                "capabilities": self.capabilities,
                "health_payload": self.health_payload,
                "latency_ms": {
                    "count": n,
                    "p50": round(lat[n // 2], 2) if n else None,
                    "p95": round(lat[min(n - 1, int(n * 0.95))], 2) if n else None,
                    "max": round(lat[-1], 2) if n else None,
                },
                "tool_metrics": {k: dict(v) for k, v in self._tool_metrics.items()},
                "read_only_tools": True,
                "order_execution": False,
                "live_authorized": "UNREACHABLE",
            }
