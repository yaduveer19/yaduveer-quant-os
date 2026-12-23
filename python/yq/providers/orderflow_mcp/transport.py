"""Transports for the Order Flow MCP client.

Verified against zadescoxp/order-flow-mcp src/index.ts (v0.1.0, Apache-2.0):
  * HTTP mode serves a stateless Streamable HTTP endpoint at POST /mcp
    (sessionIdGenerator undefined, enableJsonResponse true) and GET /health.
  * Stdio mode serves JSON-RPC 2.0 newline-delimited messages on stdin/stdout.

Both transports only carry read-only market-data JSON-RPC requests.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from typing import Any

from .config import redact

try:
    import httpx
except Exception:  # pragma: no cover - httpx is a project dependency
    httpx = None  # type: ignore

MCP_PROTOCOL_VERSION = "2025-06-18"


class TransportError(Exception):
    """Classified transport failure. kind is stable for retry decisions."""

    def __init__(self, kind: str, message: str, *, status_code: int | None = None,
                 retry_after_ms: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.status_code = status_code
        self.retry_after_ms = retry_after_ms


class MCPTransport:
    """Minimal transport interface. Another provider transport can replace this."""

    def open(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def is_open(self) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def send_request(self, payload: dict, timeout: float) -> dict:  # pragma: no cover
        raise NotImplementedError

    def send_notification(self, payload: dict, timeout: float = 5.0) -> None:  # pragma: no cover
        raise NotImplementedError


def _parse_sse_json(text: str) -> dict:
    """Extract the last JSON-RPC object from an SSE stream body."""
    last: dict | None = None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if isinstance(obj, dict):
            last = obj
    if last is None:
        raise TransportError("PROTOCOL", "SSE response contained no JSON data")
    return last


class HttpMCPTransport(MCPTransport):
    """Stateless Streamable HTTP transport (POST JSON-RPC to /mcp)."""

    def __init__(self, endpoint: str, *, health_endpoint: str | None = None,
                 token: str | None = None, timeout_sec: float = 8.0,
                 connect_timeout_sec: float = 3.0, cfg: dict | None = None,
                 client: Any = None) -> None:
        self.endpoint = str(endpoint)
        self.health_endpoint = health_endpoint
        self._token = token
        self._cfg = cfg or {}
        self.timeout_sec = float(timeout_sec)
        self.connect_timeout_sec = float(connect_timeout_sec)
        self._client = client
        self._owns_client = client is None
        self._closed = False
        self._lock = threading.Lock()

    def _headers(self) -> dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
        }
        if self._token:
            h["Authorization"] = f"Bearer {self._token}"
        return h

    def _ensure_client(self):
        if self._closed:
            raise TransportError("NOT_OPEN", "transport is closed")
        if self._client is None:
            if httpx is None:
                raise TransportError("CONNECTION", "httpx is not available")
            self._client = httpx.Client(
                timeout=httpx.Timeout(self.timeout_sec, connect=self.connect_timeout_sec),
                headers={"User-Agent": "yq-orderflow-mcp/0.1"},
            )
            self._owns_client = True
        return self._client

    def open(self) -> None:
        self._closed = False
        self._ensure_client()

    def is_open(self) -> bool:
        return not self._closed and (self._client is not None or httpx is not None)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._client is not None and self._owns_client:
                try:
                    self._client.close()
                except Exception:
                    pass
                self._client = None

    def _classify_httpx(self, exc: Exception) -> TransportError:
        if httpx is not None:
            if isinstance(exc, httpx.TimeoutException):
                return TransportError("TIMEOUT", redact(f"timeout: {type(exc).__name__}", self._cfg))
            if isinstance(exc, (httpx.ConnectError, httpx.NetworkError, httpx.ReadError, OSError)):
                return TransportError("CONNECTION", redact(f"connect: {type(exc).__name__}: {exc}", self._cfg))
        return TransportError("CONNECTION", redact(f"{type(exc).__name__}: {exc}", self._cfg))

    def _handle_status(self, resp: Any) -> None:
        code = int(getattr(resp, "status_code", 0) or 0)
        if code == 429:
            retry_after = None
            try:
                ra = resp.headers.get("retry-after")
                if ra is not None:
                    retry_after = int(max(0.0, float(ra)) * 1000)
            except (TypeError, ValueError):
                retry_after = None
            raise TransportError("RATE_LIMIT", f"HTTP 429 rate limited", status_code=429,
                                 retry_after_ms=retry_after)
        if code in (401, 403):
            raise TransportError("AUTH", f"HTTP {code} unauthorized", status_code=code)
        if code >= 400:
            body = ""
            try:
                body = redact((resp.text or "")[:200], self._cfg)
            except Exception:
                pass
            raise TransportError("HTTP", f"HTTP {code}: {body}", status_code=code)

    def _decode_response(self, resp: Any) -> dict:
        text = resp.text or ""
        ctype = str((getattr(resp, "headers", {}) or {}).get("content-type", "")).lower()
        if getattr(resp, "status_code", 0) in (202, 204) or not text.strip():
            return {}
        if "text/event-stream" in ctype:
            return _parse_sse_json(text)
        try:
            obj = json.loads(text)
        except ValueError as exc:
            raise TransportError("PROTOCOL", f"malformed JSON response: {exc}")
        if not isinstance(obj, dict):
            raise TransportError("PROTOCOL", "response is not a JSON object")
        return obj

    def send_request(self, payload: dict, timeout: float) -> dict:
        client = self._ensure_client()
        try:
            resp = client.post(self.endpoint, json=payload, headers=self._headers(),
                               timeout=timeout)
        except TransportError:
            raise
        except Exception as exc:
            raise self._classify_httpx(exc)
        self._handle_status(resp)
        return self._decode_response(resp)

    def send_notification(self, payload: dict, timeout: float = 5.0) -> None:
        client = self._ensure_client()
        try:
            client.post(self.endpoint, json=payload, headers=self._headers(), timeout=timeout)
        except Exception as exc:
            # Notifications are best-effort (stateless HTTP servers may answer 202/405).
            if isinstance(exc, TransportError):
                raise
            raise self._classify_httpx(exc)

    def get_health(self, timeout: float = 5.0) -> dict:
        if not self.health_endpoint:
            raise TransportError("NOT_OPEN", "no health endpoint configured")
        client = self._ensure_client()
        try:
            resp = client.get(self.health_endpoint, timeout=timeout)
        except Exception as exc:
            raise self._classify_httpx(exc)
        if resp.status_code >= 400:
            raise TransportError("HTTP", f"HTTP {resp.status_code} health", status_code=resp.status_code)
        try:
            obj = resp.json()
        except Exception as exc:
            raise TransportError("PROTOCOL", f"malformed health response: {exc}")
        return obj if isinstance(obj, dict) else {"raw": obj}


class StdioMCPTransport(MCPTransport):
    """JSON-RPC over stdio (npx -y github:zadescoxp/order-flow-mcp).

    Development fallback; the HTTP transport is recommended for persistent use.
    """

    def __init__(self, command: list[str], *, env: dict[str, str] | None = None,
                 cfg: dict | None = None) -> None:
        self.command = list(command)
        self._env = env
        self._cfg = cfg or {}
        self._proc: subprocess.Popen | None = None
        self._stderr_tail: list[str] = []
        self._responses: dict[Any, dict] = {}
        self._cv = threading.Condition()
        self._reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self._malformed = 0

    def open(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        env = dict(os.environ)
        if self._env:
            env.update(self._env)
        self._proc = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1, env=env,
        )
        self._reader = threading.Thread(target=self._read_stdout, name="yq-mcp-stdio-out", daemon=True)
        self._stderr_reader = threading.Thread(target=self._read_stderr, name="yq-mcp-stdio-err", daemon=True)
        self._reader.start()
        self._stderr_reader.start()

    def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                self._malformed += 1
                continue
            if isinstance(obj, dict) and obj.get("id") is not None:
                with self._cv:
                    self._responses[obj.get("id")] = obj
                    self._cv.notify_all()

    def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        for line in proc.stderr:
            self._stderr_tail.append(redact(line.strip()[:300], self._cfg))
            if len(self._stderr_tail) > 50:
                self._stderr_tail.pop(0)

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def is_open(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _write(self, payload: dict) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise TransportError("NOT_OPEN", "stdio server is not running")
        try:
            proc.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
            proc.stdin.flush()
        except Exception as exc:
            raise TransportError("CONNECTION", redact(f"stdio write failed: {exc}", self._cfg))

    def send_request(self, payload: dict, timeout: float) -> dict:
        req_id = payload.get("id")
        with self._cv:
            self._responses.pop(req_id, None)
        self._write(payload)
        deadline = time.monotonic() + max(0.05, timeout)
        with self._cv:
            while req_id not in self._responses:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TransportError("TIMEOUT", f"stdio response timeout after {timeout}s")
                if self._proc is not None and self._proc.poll() is not None:
                    raise TransportError("CONNECTION", "stdio server exited")
                self._cv.wait(timeout=min(remaining, 0.25))
            return self._responses.pop(req_id)

    def send_notification(self, payload: dict, timeout: float = 5.0) -> None:
        self._write(payload)
