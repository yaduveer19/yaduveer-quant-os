"""Delta Exchange India (v2) execution and public-market-data adapter (Phase 22).

Primary venue for YADUVEER QUANT OS.

Endpoints:
- Production: https://api.india.delta.exchange  (NEVER api.delta.exchange Global)
- Testnet:    https://cdn-ind.testnet.deltaex.org

Auth (HMAC-SHA256):
  signature_data = method + timestamp + path + query_string + payload
  headers: api-key, signature, timestamp, User-Agent, Content-Type

Safety:
- Every entry order immediately attaches an exchange-native protective
  ``stop_market_order`` (reduce_only=True) and an optional
  ``take_profit_market`` (reduce_only=True).
- Fail-safe rollback: if the protective stop fails, the adapter immediately
  submits a reduce_only=True market close and returns ok=False.
- ``activate_kill_switch`` cancels all orders and flattens all positions,
  returning ``verified_flat`` after re-reading open positions.
- Keys are only read from gitignored config/local_secrets.json by callers and
  are never logged or returned.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ..core import safe_float

log = logging.getLogger(__name__)

DELTA_INDIA_LIVE_BASE_URL = "https://api.india.delta.exchange"
DELTA_INDIA_TESTNET_BASE_URL = "https://cdn-ind.testnet.deltaex.org"
DELTA_GLOBAL_BLOCKED_HOST = "api.delta.exchange"

USER_AGENT = "YADUVEER-QUANT-OS/2.0"

# Canonical symbol mapping: internal USDT symbols -> Delta India USD products.
DELTA_SYMBOL_MAP = {
    "BTCUSDT": "BTCUSD",
    "ETHUSDT": "ETHUSD",
    "SOLUSDT": "SOLUSD",
    "XRPUSDT": "XRPUSD",
    "BNBUSDT": "BNBUSD",
    "DOGEUSDT": "DOGEUSD",
    "BTCUSD": "BTCUSD",
    "ETHUSD": "ETHUSD",
    "SOLUSD": "SOLUSD",
    "XRPUSD": "XRPUSD",
    "BNBUSD": "BNBUSD",
    "DOGEUSD": "DOGEUSD",
}

PRODUCTS_CACHE_TTL = 600.0


class DeltaApiError(Exception):
    """Raised when a Delta Exchange India API call fails."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class DeltaIndiaClient:
    def __init__(
        self,
        base_url: str = DELTA_INDIA_LIVE_BASE_URL,
        api_key: str = "",
        api_secret: str = "",
        http_client: Any = None,
        timeout: float = 10.0,
    ):
        bu = (base_url or "").strip().rstrip("/")
        parsed = urllib.parse.urlparse(bu)
        host = (parsed.hostname or "").lower()
        if host == DELTA_GLOBAL_BLOCKED_HOST or host.endswith("." + DELTA_GLOBAL_BLOCKED_HOST):
            raise ValueError(
                "Delta Exchange Global (api.delta.exchange) is blocked. Use https://api.india.delta.exchange."
            )
        if bu not in (DELTA_INDIA_LIVE_BASE_URL, DELTA_INDIA_TESTNET_BASE_URL):
            raise ValueError(
                f"Unsupported Delta India base URL: {base_url!r}. "
                f"Allowed: {DELTA_INDIA_LIVE_BASE_URL} or {DELTA_INDIA_TESTNET_BASE_URL}."
            )
        self.base_url = bu
        self.api_key = (api_key or "").strip()
        self.api_secret = (api_secret or "").strip()
        self.is_testnet = bu == DELTA_INDIA_TESTNET_BASE_URL
        self._owns_http = http_client is None
        self._http = http_client if http_client is not None else httpx.Client(timeout=timeout)
        self._products_cache: Optional[List[Dict[str, Any]]] = None
        self._products_ts = 0.0

    # ------------------------------------------------------------------ auth
    @staticmethod
    def canonical_symbol(symbol: str) -> str:
        s = (symbol or "").upper().strip()
        if s in DELTA_SYMBOL_MAP:
            return DELTA_SYMBOL_MAP[s]
        if s.endswith("USDT"):
            return s[:-1]
        if "/" in s:
            base = s.split("/")[0].split(":")[0]
            return base + "USD" if not base.endswith("USD") else base
        return s

    @staticmethod
    def sign(api_secret: str, method: str, timestamp: str, path: str, query_string: str = "", payload: str = "") -> str:
        """Delta v2 HMAC-SHA256 signature."""
        data = f"{method.upper()}{timestamp}{path}{query_string}{payload}"
        return hmac.new(api_secret.encode("utf-8"), data.encode("utf-8"), hashlib.sha256).hexdigest()

    def _signed_request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
        auth: bool = True,
    ) -> Any:
        method_u = method.upper()
        query_string = urllib.parse.urlencode(params) if params else ""
        payload = json.dumps(body, separators=(",", ":")) if body is not None else ""
        headers: Dict[str, str] = {
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if auth:
            timestamp = str(int(time.time()))
            signature = self.sign(self.api_secret, method_u, timestamp, path, query_string, payload)
            headers["api-key"] = self.api_key
            headers["signature"] = signature
            headers["timestamp"] = timestamp
        url = self.base_url + path + (("?" + query_string) if query_string else "")
        return self._http.request(method_u, url, headers=headers, content=payload if payload else None)

    def _request_json(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
        auth: bool = True,
    ) -> Dict[str, Any]:
        r = self._signed_request(method, path, params=params, body=body, auth=auth)
        status = int(getattr(r, "status_code", 0) or 0)
        text = getattr(r, "text", "") or ""
        if status < 200 or status >= 300:
            raise DeltaApiError(status, f"HTTP {status}: {text[:200]}")
        try:
            data = r.json()
        except Exception as exc:
            raise DeltaApiError(status, f"Invalid JSON: {exc}")
        return data if isinstance(data, dict) else {"result": data}

    # --------------------------------------------------------- public data
    def get_products(self, force: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        if not force and self._products_cache is not None and (now - self._products_ts) < PRODUCTS_CACHE_TTL:
            return self._products_cache
        data = self._request_json("GET", "/v2/products", auth=False)
        result = data.get("result") if isinstance(data, dict) else data
        products = result if isinstance(result, list) else []
        self._products_cache = products
        self._products_ts = now
        return products

    def get_product_id(self, symbol: str) -> Optional[int]:
        canonical = self.canonical_symbol(symbol)
        try:
            products = self.get_products()
        except Exception as exc:
            log.warning("Delta products lookup failed: %s", exc)
            return None
        matches = []
        for p in products:
            if not isinstance(p, dict):
                continue
            if str(p.get("symbol") or "").upper() == canonical:
                matches.append(p)
        if not matches:
            return None
        # Prefer live perpetual products.
        for p in matches:
            state = str(p.get("state") or "").lower()
            ctype = str(p.get("contract_type") or "").lower()
            if state in ("live", "") and ("perpetual" in ctype or ctype == ""):
                pid = p.get("id")
                return int(pid) if pid is not None else None
        pid = matches[0].get("id")
        return int(pid) if pid is not None else None

    def get_ticker(self, symbol: str) -> Dict[str, Any]:
        canonical = self.canonical_symbol(symbol)
        data = self._request_json("GET", f"/v2/tickers/{canonical}", auth=False)
        return parse_delta_ticker(data, canonical)

    def get_orderbook(self, symbol: str) -> Dict[str, Any]:
        canonical = self.canonical_symbol(symbol)
        data = self._request_json("GET", f"/v2/l2orderbook/{canonical}", auth=False)
        return parse_delta_orderbook(data, canonical)

    # ----------------------------------------------------------- account
    def get_wallet_balances(self) -> Any:
        data = self._request_json("GET", "/v2/wallet/balances", auth=True)
        return data.get("result", [])

    def get_open_positions(self) -> List[Dict[str, Any]]:
        data = self._request_json("GET", "/v2/positions/margined", auth=True)
        result = data.get("result", [])
        if isinstance(result, list):
            return result
        if isinstance(result, dict):
            for key in ("positions", "data", "items"):
                if isinstance(result.get(key), list):
                    return result[key]
        return []

    # ----------------------------------------------------------- trading
    def _submit_order(self, body: Dict[str, Any]) -> Tuple[bool, Optional[str], Optional[Dict[str, Any]], Optional[str]]:
        try:
            data = self._request_json("POST", "/v2/orders", body=body, auth=True)
        except Exception as exc:
            return False, None, None, f"{type(exc).__name__}: {exc}"[:200]
        result = data.get("result")
        if not isinstance(result, dict):
            result = data if isinstance(data, dict) else {}
        order_id = result.get("id") or result.get("order_id") or data.get("id")
        ok = bool(result.get("success", True)) and order_id is not None
        if not ok:
            err = result.get("error") or data.get("error") or "order rejected"
            return False, None, result, str(err)[:200]
        return True, str(order_id), result, None

    def place_order(
        self,
        symbol: str,
        side: str,
        quantity: float = 1.0,
        order_type: str = "market_order",
        price: Optional[float] = None,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
        reduce_only: bool = False,
    ) -> Dict[str, Any]:
        """Place an order and immediately attach exchange-native SL/TP.

        Fail-safe rollback: if the protective stop fails, submit a reduce_only
        market close immediately and return ok=False.
        """
        canonical = self.canonical_symbol(symbol)
        side_u = (side or "").upper().strip()
        if side_u in ("BUY", "LONG"):
            order_side = "buy"
        elif side_u in ("SELL", "SHORT"):
            order_side = "sell"
        else:
            return {"ok": False, "venue": "delta_india", "error": f"Invalid side: {side}"}

        product_id = self.get_product_id(canonical)
        if product_id is None:
            return {"ok": False, "venue": "delta_india", "symbol": canonical, "error": "product_id not found"}

        try:
            size = max(1, int(round(float(quantity))))
        except Exception:
            return {"ok": False, "venue": "delta_india", "symbol": canonical, "error": "Invalid quantity"}

        body: Dict[str, Any] = {
            "product_id": product_id,
            "size": size,
            "side": order_side,
            "order_type": order_type or "market_order",
        }
        if price is not None and str(order_type or "").lower() in ("limit_order", "limit"):
            body["limit_price"] = str(price)
        if reduce_only:
            body["reduce_only"] = True

        ok, order_id, _result, err = self._submit_order(body)
        if not ok:
            return {"ok": False, "venue": "delta_india", "symbol": canonical, "error": err or "order failed"}

        out: Dict[str, Any] = {
            "ok": True,
            "venue": "delta_india",
            "order_id": order_id,
            "symbol": canonical,
            "side": order_side,
            "quantity": size,
            "product_id": product_id,
            "reduce_only": bool(reduce_only),
            "testnet": bool(self.is_testnet),
        }
        if reduce_only:
            return out

        close_side = "sell" if order_side == "buy" else "buy"

        # Protective stop-loss (mandatory when stop_loss is provided).
        if stop_loss is not None:
            sl_body = {
                "product_id": product_id,
                "size": size,
                "side": close_side,
                "order_type": "stop_market_order",
                "stop_price": str(stop_loss),
                "reduce_only": True,
            }
            sl_ok, sl_id, _sl_res, sl_err = self._submit_order(sl_body)
            if not sl_ok:
                # Fail-safe rollback: close the just-opened position immediately.
                rb_body = {
                    "product_id": product_id,
                    "size": size,
                    "side": close_side,
                    "order_type": "market_order",
                    "reduce_only": True,
                }
                rb_ok, rb_id, _rb_res, rb_err = self._submit_order(rb_body)
                out["ok"] = False
                out["error"] = "Protective stop-loss failed; position rolled back."
                out["stop_loss_error"] = sl_err
                out["rollback"] = {"ok": rb_ok, "order_id": rb_id, "error": rb_err}
                out["position_closed"] = bool(rb_ok)
                return out
            out["stop_loss_order_id"] = sl_id

        # Optional take-profit.
        if take_profit is not None:
            tp_body = {
                "product_id": product_id,
                "size": size,
                "side": close_side,
                "order_type": "take_profit_market",
                "stop_price": str(take_profit),
                "reduce_only": True,
            }
            tp_ok, tp_id, _tp_res, tp_err = self._submit_order(tp_body)
            if tp_ok:
                out["take_profit_order_id"] = tp_id
            else:
                out["take_profit_error"] = tp_err
        return out

    def cancel_all_orders(self) -> Dict[str, Any]:
        try:
            data = self._request_json("DELETE", "/v2/orders/all", auth=True)
            return {"ok": True, "venue": "delta_india", "response": data.get("result", data)}
        except Exception as exc:
            return {"ok": False, "venue": "delta_india", "error": f"{type(exc).__name__}: {exc}"[:200]}

    @staticmethod
    def _position_size_and_close_side(pos: Dict[str, Any]) -> Tuple[float, Optional[str], Optional[int]]:
        try:
            size = float(pos.get("size") or 0.0)
        except Exception:
            size = 0.0
        pid = pos.get("product_id")
        side_raw = str(pos.get("side") or "").lower().strip()
        if abs(size) <= 1e-12:
            return 0.0, None, (int(pid) if pid is not None else None)
        if size < 0:
            close_side = "buy"
            size = abs(size)
        elif side_raw in ("sell", "short"):
            close_side = "buy"
        elif side_raw in ("buy", "long"):
            close_side = "sell"
        else:
            close_side = "sell"
        return size, close_side, (int(pid) if pid is not None else None)

    def flatten_all_positions(self) -> Dict[str, Any]:
        """Close all open positions and verify flat."""
        close_all_resp: Dict[str, Any] = {}
        try:
            data = self._request_json("POST", "/v2/positions/close_all", auth=True)
            close_all_resp = {"ok": True, "response": data.get("result", data)}
        except Exception as exc:
            close_all_resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

        closed: List[Dict[str, Any]] = []
        errors: List[str] = []
        try:
            positions = self.get_open_positions()
        except Exception as exc:
            return {
                "ok": False,
                "venue": "delta_india",
                "verified_flat": False,
                "close_all": close_all_resp,
                "closed": [],
                "remaining": [],
                "error": f"position read failed: {type(exc).__name__}: {exc}"[:200],
            }

        remaining = []
        for pos in positions:
            if not isinstance(pos, dict):
                continue
            size, close_side, pid = self._position_size_and_close_side(pos)
            if size <= 0:
                continue
            if pid is None:
                errors.append("position missing product_id")
                remaining.append(pos)
                continue
            body = {
                "product_id": pid,
                "size": int(round(size)),
                "side": close_side or "sell",
                "order_type": "market_order",
                "reduce_only": True,
            }
            ok, order_id, _res, err = self._submit_order(body)
            if ok:
                closed.append({"product_id": pid, "order_id": order_id, "side": close_side, "size": body["size"]})
            else:
                errors.append(err or "close failed")
                remaining.append(pos)

        # Verify flat by re-reading open positions.
        verified_flat = False
        try:
            after = self.get_open_positions()
            still_open = [
                p for p in (after or [])
                if isinstance(p, dict) and abs(float(p.get("size") or 0.0)) > 1e-12
            ]
            remaining = still_open
            verified_flat = len(still_open) == 0
        except Exception as exc:
            errors.append(f"verify failed: {type(exc).__name__}: {exc}"[:200])

        return {
            "ok": verified_flat,
            "venue": "delta_india",
            "verified_flat": verified_flat,
            "close_all": close_all_resp,
            "closed": closed,
            "remaining": remaining,
            "errors": errors,
        }

    def activate_kill_switch(self) -> Dict[str, Any]:
        cancel = self.cancel_all_orders()
        flat = self.flatten_all_positions()
        out = {
            "ok": bool(flat.get("verified_flat")),
            "kill_switch_active": True,
            "venue": "delta_india",
            "cancel_all_orders": cancel,
            "flatten": flat,
            "verified_flat": bool(flat.get("verified_flat")),
        }
        return out

    def close(self) -> None:
        if self._owns_http:
            try:
                self._http.close()
            except Exception:
                pass


def parse_delta_ticker(payload: Any, canonical_symbol: str = "") -> Dict[str, Any]:
    """Normalize a Delta v2 ticker payload into the hub schema."""
    result: Dict[str, Any] = {}
    if isinstance(payload, dict):
        r = payload.get("result")
        if isinstance(r, dict):
            result = r
        elif isinstance(r, list) and r and isinstance(r[0], dict):
            result = r[0]
        else:
            result = payload
    symbol = str(result.get("symbol") or canonical_symbol or "").upper()
    quotes = result.get("quotes") if isinstance(result.get("quotes"), dict) else {}
    bid = safe_float(quotes.get("best_bid") if quotes else result.get("best_bid"))
    if bid is None:
        bid = safe_float(result.get("bid"))
    ask = safe_float(quotes.get("best_ask") if quotes else result.get("best_ask"))
    if ask is None:
        ask = safe_float(result.get("ask"))
    last = safe_float(result.get("last_price"))
    if last is None:
        last = safe_float(result.get("close"))
    mark = safe_float(result.get("mark_price"))
    spot = safe_float(result.get("spot_price"))
    if last is None:
        last = mark if mark is not None else spot
    if last is None and bid is not None and ask is not None:
        last = (bid + ask) / 2.0
    spread_bps = None
    if bid and ask and bid > 0 and ask > 0:
        spread_bps = ((ask - bid) / ((ask + bid) / 2.0)) * 10000.0
    volume = safe_float(result.get("turnover_usd"))
    if volume is None:
        volume = safe_float(result.get("volume"))
    funding = safe_float(result.get("funding_rate"))
    return {
        "symbol": symbol,
        "last": last,
        "bid": bid,
        "ask": ask,
        "bid_ask_spread_bps": spread_bps,
        "volume_24h": volume,
        "funding_rate": funding,
        "mark_price": mark,
        "source": "delta_india_public",
    }


def parse_delta_orderbook(payload: Any, canonical_symbol: str = "") -> Dict[str, Any]:
    """Normalize a Delta v2 L2 orderbook payload into float [[price, size], ...]."""
    result: Dict[str, Any] = {}
    if isinstance(payload, dict):
        r = payload.get("result")
        result = r if isinstance(r, dict) else payload
    bids = []
    asks = []
    for side_key, target in (("bids", bids), ("asks", asks)):
        levels = result.get(side_key) or []
        for lvl in levels:
            try:
                if isinstance(lvl, dict):
                    px = safe_float(lvl.get("price"))
                    sz = safe_float(lvl.get("size"))
                else:
                    px = safe_float(lvl[0])
                    sz = safe_float(lvl[1])
                if px is not None and sz is not None:
                    target.append([px, sz])
            except Exception:
                continue
    return {"symbol": canonical_symbol, "bids": bids, "asks": asks}
