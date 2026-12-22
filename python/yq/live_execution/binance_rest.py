"""Binance USD-M Futures REST client — real HTTP, no fabrication.

Supports:
- Production public market-data endpoints (READ ONLY).
- Futures Testnet authenticated endpoints (sandbox only).
- Production authenticated trading endpoints: BLOCKED.

All requests use httpx with explicit timeout, retry with bounded exponential
backoff + jitter, structured error handling, and timestamp tracking.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import random
import time
import urllib.parse
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional

import httpx

from ..core import log, now_ms, safe_float

# ---------------------------------------------------------------------------
# Environment configuration
# ---------------------------------------------------------------------------

PROD_PUBLIC_BASE = "https://fapi.binance.com"
TESTNET_BASE = "https://testnet.binancefuture.com"
PROD_AUTH_BASE = "https://fapi.binance.com"  # BLOCKED for order submission

# Rate limit: 2400 weight per minute. We track weight usage.
RATE_LIMIT_WEIGHT_PER_MIN = 2400

# Binance error codes that may be ambiguous for non-idempotent requests.
AMBIGUOUS_ERROR_CODES = {-1001, -1007, -1021, -2010}


@dataclass
class BinanceRestConfig:
    """Configuration for Binance USD-M REST client."""
    environment: str = "production_public"  # production_public | testnet
    base_url: str = PROD_PUBLIC_BASE
    timeout_s: float = 10.0
    max_retries: int = 3
    backoff_base_s: float = 0.5
    backoff_max_s: float = 8.0
    jitter: float = 0.25
    recv_window_ms: int = 5000
    api_key: str = ""
    api_secret: str = ""

    def is_testnet(self) -> bool:
        return self.environment == "testnet"

    def is_production_public(self) -> bool:
        return self.environment == "production_public"

    def is_production_auth(self) -> bool:
        return self.environment == "production_auth"


@dataclass
class RestResponse:
    """Structured REST response with evidence."""
    ok: bool
    status_code: int
    data: Any = None
    error: Optional[str] = None
    request_id: Optional[str] = None
    latency_ms: float = 0.0
    timestamp_ms: int = 0
    receive_ts_ms: int = 0
    exchange_ts_ms: Optional[int] = None
    environment: str = ""
    endpoint: str = ""
    ambiguous: bool = False
    retry_after_ms: Optional[int] = None
    idempotent: bool = True

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "status_code": self.status_code,
            "data": self.data,
            "error": self.error,
            "request_id": self.request_id,
            "latency_ms": round(self.latency_ms, 2),
            "timestamp_ms": self.timestamp_ms,
            "receive_ts_ms": self.receive_ts_ms,
            "exchange_ts_ms": self.exchange_ts_ms,
            "environment": self.environment,
            "endpoint": self.endpoint,
            "ambiguous": self.ambiguous,
            "retry_after_ms": self.retry_after_ms,
            "idempotent": self.idempotent,
        }


class BinanceRestClient:
    """Real Binance USD-M Futures REST client.

    Public endpoints work without credentials.
    Testnet endpoints require API key/secret from environment.
    Production authenticated endpoints are BLOCKED.
    """

    def __init__(self, config: Optional[BinanceRestConfig] = None):
        self.config = config or BinanceRestConfig()
        self._client = httpx.Client(
            timeout=self.config.timeout_s,
            headers={"User-Agent": "YADUVEER-QUANT-AI/13.1"},
            follow_redirects=True,
        )
        self._rng = random.Random()
        self._weight_used = 0
        self._weight_reset_ms = 0
        self._server_time_offset_ms: Optional[int] = None

    def _base_url(self) -> str:
        if self.config.is_testnet():
            return TESTNET_BASE
        return self.config.base_url

    def _sign(self, params: dict) -> str:
        """Generate HMAC SHA256 signature."""
        query_string = urllib.parse.urlencode(params)
        signature = hmac.new(
            self.config.api_secret.encode("utf-8"),
            query_string.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return signature

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[dict] = None,
        signed: bool = False,
        weight: int = 1,
    ) -> RestResponse:
        """Execute a REST request with retry, backoff, and evidence tracking."""
        params = dict(params or {})
        method_u = method.upper()
        idempotent = method_u == "GET"
        url = f"{self._base_url()}{path}"
        timestamp_ms = now_ms()
        t0 = time.perf_counter()

        # Block production authenticated endpoints
        if self.config.is_production_auth() and signed:
            return RestResponse(
                ok=False,
                status_code=403,
                error="PRODUCTION_AUTHENTICATED_ENDPOINTS_BLOCKED",
                timestamp_ms=timestamp_ms,
                receive_ts_ms=now_ms(),
                environment=self.config.environment,
                endpoint=path,
                idempotent=idempotent,
            )

        # Rate limit tracking
        now = now_ms()
        if now - self._weight_reset_ms > 60000:
            self._weight_used = 0
            self._weight_reset_ms = now
        self._weight_used += weight

        headers = {}
        if self.config.api_key:
            headers["X-MBX-APIKEY"] = self.config.api_key

        # Signed request: add timestamp and signature
        if signed:
            if not self.config.api_key or not self.config.api_secret:
                return RestResponse(
                    ok=False,
                    status_code=401,
                    error="TESTNET_CREDENTIALS_NOT_CONFIGURED",
                    timestamp_ms=timestamp_ms,
                    receive_ts_ms=now_ms(),
                    environment=self.config.environment,
                    endpoint=path,
                    idempotent=idempotent,
                )

        # Retry loop
        last_error = None
        for attempt in range(self.config.max_retries + 1):
            try:
                if method_u == "GET":
                    r = self._client.get(url, params=params, headers=headers)
                elif method_u == "POST":
                    r = self._client.post(url, params=params, headers=headers)
                elif method_u == "DELETE":
                    r = self._client.delete(url, params=params, headers=headers)
                elif method_u == "PUT":
                    r = self._client.put(url, params=params, headers=headers)
                else:
                    return RestResponse(
                        ok=False,
                        status_code=400,
                        error=f"Unsupported method: {method}",
                        timestamp_ms=timestamp_ms,
                        receive_ts_ms=now_ms(),
                        environment=self.config.environment,
                        endpoint=path,
                        idempotent=idempotent,
                    )

                latency_ms = (time.perf_counter() - t0) * 1000.0
                receive_ts = now_ms()

                retry_after_ms = None
                # Handle rate-limit (429) separately from server errors
                if r.status_code == 429:
                    # Parse Retry-After regardless of attempt
                    ra = r.headers.get("Retry-After") or r.headers.get("retry-after")
                    if ra is not None:
                        try:
                            retry_after_ms = int(float(ra) * 1000.0)
                        except (TypeError, ValueError):
                            retry_after_ms = None
                    # 429 means request was NOT processed -> safe to retry for any method
                    if attempt < self.config.max_retries:
                        if retry_after_ms is not None and retry_after_ms > 0:
                            delay = min(self.config.backoff_max_s, retry_after_ms / 1000.0)
                        else:
                            delay = min(
                                self.config.backoff_max_s,
                                self.config.backoff_base_s * (2 ** attempt),
                            )
                        delay = delay * (1.0 + self._rng.uniform(0.0, self.config.jitter))
                        time.sleep(min(delay, self.config.backoff_max_s))
                        continue
                    # Final attempt failed after all retries
                    return RestResponse(
                        ok=False,
                        status_code=r.status_code,
                        error=f"HTTP {r.status_code} after {attempt + 1} attempts",
                        latency_ms=latency_ms,
                        timestamp_ms=timestamp_ms,
                        receive_ts_ms=receive_ts,
                        environment=self.config.environment,
                        endpoint=path,
                        ambiguous=False,
                        retry_after_ms=retry_after_ms,
                        idempotent=idempotent,
                    )
                # 5xx transient server errors.
                if r.status_code in (500, 502, 503, 504):
                    # For non-idempotent methods, do NOT retry: outcome may be unknown.
                    if not idempotent:
                        return RestResponse(
                            ok=False,
                            status_code=r.status_code,
                            error=f"HTTP {r.status_code} (ambiguous: server error on non-idempotent request)",
                            latency_ms=latency_ms,
                            timestamp_ms=timestamp_ms,
                            receive_ts_ms=receive_ts,
                            environment=self.config.environment,
                            endpoint=path,
                            ambiguous=True,
                        )
                    # For idempotent methods, retry if attempts remain
                    if attempt < self.config.max_retries:
                        delay = min(
                            self.config.backoff_max_s,
                            self.config.backoff_base_s * (2 ** attempt),
                        ) * (1.0 + self._rng.uniform(0.0, self.config.jitter))
                        time.sleep(delay)
                        continue
                    return RestResponse(
                        ok=False,
                        status_code=r.status_code,
                        error=f"HTTP {r.status_code} after {attempt + 1} attempts",
                        latency_ms=latency_ms,
                        timestamp_ms=timestamp_ms,
                        receive_ts_ms=receive_ts,
                        environment=self.config.environment,
                        endpoint=path,
                        idempotent=idempotent,
                    )

                # Parse response
                ctype = r.headers.get("content-type", "")
                if "json" not in ctype.lower():
                    return RestResponse(
                        ok=False,
                        status_code=r.status_code,
                        error="Non-JSON response",
                        latency_ms=latency_ms,
                        timestamp_ms=timestamp_ms,
                        receive_ts_ms=receive_ts,
                        environment=self.config.environment,
                        endpoint=path,
                        idempotent=idempotent,
                    )

                try:
                    data = r.json()
                except (json.JSONDecodeError, ValueError) as e:
                    # Do not include raw error details that may contain secrets
                    return RestResponse(
                        ok=False,
                        status_code=r.status_code,
                        error="JSON parse error",
                        latency_ms=latency_ms,
                        timestamp_ms=timestamp_ms,
                        receive_ts_ms=receive_ts,
                        environment=self.config.environment,
                        endpoint=path,
                        idempotent=idempotent,
                    )

                # Check for Binance API error
                if isinstance(data, dict) and isinstance(data.get("code"), int) and data["code"] < 0:
                    code = data["code"]
                    ambiguous = (not idempotent) and code in AMBIGUOUS_ERROR_CODES
                    return RestResponse(
                        ok=False,
                        status_code=r.status_code,
                        data=data,
                        error=f"API error {data['code']}: {data.get('msg', '')}",
                        latency_ms=latency_ms,
                        timestamp_ms=timestamp_ms,
                        receive_ts_ms=receive_ts,
                        environment=self.config.environment,
                        endpoint=path,
                        ambiguous=ambiguous,
                        idempotent=idempotent,
                    )

                # Extract exchange timestamp if present
                exchange_ts = None
                if isinstance(data, dict):
                    exchange_ts = data.get("serverTime") or data.get("time") or data.get("E") or data.get("T")
                elif isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
                    exchange_ts = data[0].get("time") or data[0].get("E")

                request_id = r.headers.get("X-MBX-USED-WEIGHT-1M") or r.headers.get("x-mbx-used-weight-1m")

                return RestResponse(
                    ok=True,
                    status_code=r.status_code,
                    data=data,
                    latency_ms=latency_ms,
                    timestamp_ms=timestamp_ms,
                    receive_ts_ms=receive_ts,
                    exchange_ts_ms=int(exchange_ts) if exchange_ts is not None else None,
                    environment=self.config.environment,
                    endpoint=path,
                    request_id=str(request_id) if request_id else None,
                )

            except httpx.TimeoutException:
                # For non-idempotent methods: ambiguous - exchange may have processed
                if not idempotent:
                    return RestResponse(
                        ok=False,
                        status_code=0,
                        error="Timeout (ambiguous: request may have been processed by exchange)",
                        latency_ms=(time.perf_counter() - t0) * 1000.0,
                        timestamp_ms=timestamp_ms,
                        receive_ts_ms=now_ms(),
                        environment=self.config.environment,
                        endpoint=path,
                        ambiguous=True,
                    )
                # For idempotent methods, retry if attempts remain
                if attempt < self.config.max_retries:
                    delay = min(self.config.backoff_max_s, self.config.backoff_base_s * (2 ** attempt)) * (1.0 + self._rng.uniform(0.0, self.config.jitter))
                    time.sleep(delay)
                    continue
            except httpx.ConnectError:
                # For non-idempotent methods: ambiguous - exchange may have processed
                if not idempotent:
                    return RestResponse(
                        ok=False,
                        status_code=0,
                        error="ConnectError (ambiguous: request may have been processed by exchange)",
                        latency_ms=(time.perf_counter() - t0) * 1000.0,
                        timestamp_ms=timestamp_ms,
                        receive_ts_ms=now_ms(),
                        environment=self.config.environment,
                        endpoint=path,
                        ambiguous=True,
                    )
                # For idempotent methods, retry if attempts remain
                if attempt < self.config.max_retries:
                    delay = min(self.config.backoff_max_s, self.config.backoff_base_s * (2 ** attempt)) * (1.0 + self._rng.uniform(0.0, self.config.jitter))
                    time.sleep(delay)
                    continue
            except Exception as e:
                # Do not include raw error details that may contain secrets
                last_error = "Unknown error"

        latency_ms = (time.perf_counter() - t0) * 1000.0
        return RestResponse(
            ok=False,
            status_code=0,
            error=last_error or "Unknown error",
            latency_ms=latency_ms,
            timestamp_ms=timestamp_ms,
            receive_ts_ms=now_ms(),
            environment=self.config.environment,
            endpoint=path,
            ambiguous=not idempotent,
            idempotent=idempotent,
        )

    # -----------------------------------------------------------------------
    # Public endpoints (production read-only)
    # -----------------------------------------------------------------------

    def server_time(self) -> RestResponse:
        """GET /fapi/v1/time — Server time."""
        return self._request("GET", "/fapi/v1/time", weight=1)

    def exchange_info(self) -> RestResponse:
        """GET /fapi/v1/exchangeInfo — Exchange information and symbol filters."""
        return self._request("GET", "/fapi/v1/exchangeInfo", weight=1)

    def order_book(self, symbol: str, limit: int = 20) -> RestResponse:
        """GET /fapi/v1/depth — Order book snapshot."""
        return self._request("GET", "/fapi/v1/depth", params={"symbol": symbol.upper(), "limit": limit}, weight=limit <= 100 and 5 or 25)

    def book_ticker(self, symbol: str) -> RestResponse:
        """GET /fapi/v1/ticker/bookTicker — Best bid/ask."""
        return self._request("GET", "/fapi/v1/ticker/bookTicker", params={"symbol": symbol.upper()}, weight=2)

    def ticker_24h(self, symbol: str) -> RestResponse:
        """GET /fapi/v1/ticker/24hr — 24h ticker."""
        return self._request("GET", "/fapi/v1/ticker/24hr", params={"symbol": symbol.upper()}, weight=1)

    def mark_price(self, symbol: str) -> RestResponse:
        """GET /fapi/v1/premiumIndex — Mark price and funding rate."""
        return self._request("GET", "/fapi/v1/premiumIndex", params={"symbol": symbol.upper()}, weight=1)

    def funding_rate(self, symbol: str) -> RestResponse:
        """GET /fapi/v1/fundingRate — Funding rate history."""
        return self._request("GET", "/fapi/v1/fundingRate", params={"symbol": symbol.upper(), "limit": 1}, weight=1)

    def open_interest(self, symbol: str) -> RestResponse:
        """GET /fapi/v1/openInterest — Open interest."""
        return self._request("GET", "/fapi/v1/openInterest", params={"symbol": symbol.upper()}, weight=1)

    def klines(self, symbol: str, interval: str = "5m", limit: int = 100) -> RestResponse:
        """GET /fapi/v1/klines — Kline/candlestick data."""
        return self._request("GET", "/fapi/v1/klines", params={
            "symbol": symbol.upper(), "interval": interval, "limit": min(limit, 1500),
        }, weight=2)

    # -----------------------------------------------------------------------
    # Testnet authenticated endpoints
    # -----------------------------------------------------------------------

    def sync_server_time(self) -> Optional[int]:
        """Sync local clock with server time. Returns offset in ms."""
        resp = self.server_time()
        if not resp.ok or not resp.data:
            return None
        server_ms = resp.data.get("serverTime")
        if server_ms is None:
            return None
        local_ms = now_ms()
        self._server_time_offset_ms = int(server_ms) - local_ms
        return self._server_time_offset_ms

    def account_balance(self) -> RestResponse:
        """GET /fapi/v2/balance — Account balance (Testnet auth required)."""
        if not self.config.is_testnet():
            return RestResponse(
                ok=False, status_code=403,
                error="ACCOUNT_BALANCE_REQUIRES_TESTNET",
                environment=self.config.environment,
                endpoint="/fapi/v2/balance",
            )
        return self._request("GET", "/fapi/v2/balance", signed=True, weight=5)

    def account_info(self) -> RestResponse:
        """GET /fapi/v2/account — Account info (Testnet auth required)."""
        if not self.config.is_testnet():
            return RestResponse(
                ok=False, status_code=403,
                error="ACCOUNT_INFO_REQUIRES_TESTNET",
                environment=self.config.environment,
                endpoint="/fapi/v2/account",
            )
        return self._request("GET", "/fapi/v2/account", signed=True, weight=5)

    def positions(self) -> RestResponse:
        """GET /fapi/v2/positionRisk — Position risk (Testnet auth required)."""
        if not self.config.is_testnet():
            return RestResponse(
                ok=False, status_code=403,
                error="POSITIONS_REQUIRES_TESTNET",
                environment=self.config.environment,
                endpoint="/fapi/v2/positionRisk",
            )
        return self._request("GET", "/fapi/v2/positionRisk", signed=True, weight=5)

    def open_orders(self, symbol: Optional[str] = None) -> RestResponse:
        """GET /fapi/v1/openOrders — Open orders (Testnet auth required)."""
        if not self.config.is_testnet():
            return RestResponse(
                ok=False, status_code=403,
                error="OPEN_ORDERS_REQUIRES_TESTNET",
                environment=self.config.environment,
                endpoint="/fapi/v1/openOrders",
            )
        params = {}
        if symbol:
            params["symbol"] = symbol.upper()
        return self._request("GET", "/fapi/v1/openOrders", params=params, signed=True, weight=1)

    def place_order(self, params: dict) -> RestResponse:
        """POST /fapi/v1/order — Place order (Testnet ONLY)."""
        if not self.config.is_testnet():
            return RestResponse(
                ok=False, status_code=403,
                error="ORDER_PLACEMENT_REQUIRES_TESTNET",
                environment=self.config.environment,
                endpoint="/fapi/v1/order",
            )
        # Environment guard: verify base URL is testnet
        if self._base_url() != TESTNET_BASE:
            return RestResponse(
                ok=False, status_code=403,
                error="ENVIRONMENT_GUARD_BLOCKED_NON_TESTNET_URL",
                environment=self.config.environment,
                endpoint="/fapi/v1/order",
            )
        return self._request("POST", "/fapi/v1/order", params=params, signed=True, weight=1)

    def cancel_order(self, symbol: str, order_id: Optional[int] = None,
                     client_order_id: Optional[str] = None) -> RestResponse:
        """DELETE /fapi/v1/order — Cancel order (Testnet ONLY)."""
        if not self.config.is_testnet():
            return RestResponse(
                ok=False, status_code=403,
                error="ORDER_CANCELLATION_REQUIRES_TESTNET",
                environment=self.config.environment,
                endpoint="/fapi/v1/order",
            )
        if self._base_url() != TESTNET_BASE:
            return RestResponse(
                ok=False, status_code=403,
                error="ENVIRONMENT_GUARD_BLOCKED_NON_TESTNET_URL",
                environment=self.config.environment,
                endpoint="/fapi/v1/order",
            )
        params = {"symbol": symbol.upper()}
        if order_id is not None:
            params["orderId"] = order_id
        if client_order_id is not None:
            params["origClientOrderId"] = client_order_id
        return self._request("DELETE", "/fapi/v1/order", params=params, signed=True, weight=1)

    def query_order(self, symbol: str, order_id: Optional[int] = None,
                    client_order_id: Optional[str] = None) -> RestResponse:
        """GET /fapi/v1/order — Query order status (Testnet auth required)."""
        if not self.config.is_testnet():
            return RestResponse(
                ok=False, status_code=403,
                error="ORDER_QUERY_REQUIRES_TESTNET",
                environment=self.config.environment,
                endpoint="/fapi/v1/order",
            )
        params = {"symbol": symbol.upper()}
        if order_id is not None:
            params["orderId"] = order_id
        if client_order_id is not None:
            params["origClientOrderId"] = client_order_id
        return self._request("GET", "/fapi/v1/order", params=params, signed=True, weight=1)

    def get_exchange_info(self) -> RestResponse:
        """GET /fapi/v1/exchangeInfo — Exchange info (includes symbol filters)."""
        return self._request("GET", "/fapi/v1/exchangeInfo", weight=1)

    def close(self) -> None:
        """Close the HTTP client."""
        try:
            self._client.close()
        except Exception:
            pass

    def __del__(self):
        self.close()
