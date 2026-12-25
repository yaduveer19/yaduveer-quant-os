"""Binance Futures Testnet execution adapter (Phase 16).

SAFETY INVARIANT: LIVE_AUTHORIZED = UNREACHABLE.

This module provides a *testnet-only* execution client for Binance USD-M Futures.
It hard-blocks any non-testnet base URL (raises LiveExecutionBlockedError) and
reads credentials ONLY from environment variables. When credentials are absent it
operates cleanly in SHADOW_DRY_RUN mode (simulated orders, full risk guards,
JSONL audit log).

No real-money orders are ever placed. Production endpoints are blocked.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from ..core import DATA_DIR, now_ms, safe_float

log = logging.getLogger(__name__)

TESTNET_BASE_URL = "https://testnet.binancefuture.com"
CANONICAL_SYMBOLS = {"BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT"}


class LiveExecutionBlockedError(Exception):
    """Raised when a non-testnet (live) endpoint or action is attempted."""
    pass


class RiskGuardRejectedError(Exception):
    """Raised (or returned) when the pre-trade risk guard rejects an order."""
    pass


@dataclass
class RiskLimits:
    max_order_notional_usd: float = 100.0
    max_open_positions: int = 5
    max_daily_loss_pct: float = 2.0
    starting_equity_usd: float = 1000.0


class BinanceFuturesTestnetClient:
    """Testnet-only futures execution client with built-in risk guards."""

    def __init__(
        self,
        base_url: str = TESTNET_BASE_URL,
        api_key: Optional[str] = None,
        api_secret: Optional[str] = None,
        max_order_notional_usd: float = 100.0,
        max_open_positions: int = 5,
        max_daily_loss_pct: float = 2.0,
        starting_equity_usd: float = 1000.0,
        data_dir: Optional[str] = None,
        http_client: Optional[httpx.Client] = None,
    ):
        # Strict endpoint allowlist: ONLY testnet.
        bu = (base_url or "").rstrip("/")
        if bu != TESTNET_BASE_URL:
            raise LiveExecutionBlockedError(
                f"Non-testnet base URL blocked: {base_url!r}. Only {TESTNET_BASE_URL} is allowed."
            )
        self.base_url = bu

        # Credentials from env if not explicitly provided.
        if api_key is None:
            api_key = os.environ.get("BINANCE_TESTNET_API_KEY", "")
        if api_secret is None:
            api_secret = os.environ.get("BINANCE_TESTNET_API_SECRET", "")
        self.api_key = (api_key or "").strip()
        self.api_secret = (api_secret or "").strip()

        self.limits = RiskLimits(
            max_order_notional_usd=float(max_order_notional_usd),
            max_open_positions=int(max_open_positions),
            max_daily_loss_pct=float(max_daily_loss_pct),
            starting_equity_usd=float(starting_equity_usd),
        )

        self.mode = "TESTNET_READY" if (self.api_key and self.api_secret) else "SHADOW_DRY_RUN"

        # State
        self.kill_switch_active: bool = False
        self._positions: Dict[str, float] = {}  # symbol -> net quantity
        self._open_orders: List[Dict[str, Any]] = []
        self._daily_realized_loss_usd: float = 0.0
        self._daily_unrealized_loss_usd: float = 0.0
        self._order_counter: int = 0

        # Audit log
        root = Path(data_dir) if data_dir else DATA_DIR
        self._audit_dir = root / "testnet_audit"
        self._audit_dir.mkdir(parents=True, exist_ok=True)
        self._audit_path = self._audit_dir / "orders.jsonl"

        self._http = http_client or httpx.Client(timeout=10.0, follow_redirects=True)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _sign(self, params: Dict[str, Any]) -> str:
        qs = urllib.parse.urlencode(params)
        return hmac.new(
            self.api_secret.encode("utf-8"),
            qs.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def _signed_params(self, params: Dict[str, Any]) -> Dict[str, Any]:
        p = dict(params or {})
        p["timestamp"] = now_ms()
        p["recvWindow"] = 5000
        p["signature"] = self._sign(p)
        return p

    def _audit(self, record: Dict[str, Any]) -> None:
        try:
            rec = {"ts_ms": now_ms(), **record}
            with open(self._audit_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, default=str) + "\n")
        except Exception as exc:
            log.warning("testnet audit write failed: %s", exc)

    def _read_audit(self, limit: int = 50) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        try:
            if not self._audit_path.exists():
                return out
            lines = self._audit_path.read_text(encoding="utf-8").splitlines()
            for ln in lines[-limit:]:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    out.append(json.loads(ln))
                except json.JSONDecodeError:
                    continue
        except Exception:
            pass
        return out

    # ------------------------------------------------------------------
    # Risk guard
    # ------------------------------------------------------------------
    def _daily_loss_pct(self) -> float:
        loss = self._daily_realized_loss_usd + self._daily_unrealized_loss_usd
        eq = self.limits.starting_equity_usd or 1.0
        return (loss / eq) * 100.0

    def _open_positions_count(self) -> int:
        return sum(1 for q in self._positions.values() if abs(q) > 1e-12)

    def _risk_check(self, symbol: str, side: str, quantity: float, price: Optional[float]) -> Optional[str]:
        """Return None if OK, else a rejection reason string."""
        if self.kill_switch_active:
            return "KILL_SWITCH_ACTIVE"
        if symbol not in CANONICAL_SYMBOLS:
            return "NON_CANONICAL_SYMBOL"
        # notional
        px = price if price is not None else 0.0
        notional = abs(float(quantity)) * float(px)
        if notional > self.limits.max_order_notional_usd + 1e-9:
            return "NOTIONAL_CAP_EXCEEDED"
        # max open positions (only for new entries increasing exposure)
        side_u = (side or "").upper()
        is_entry = False
        cur = self._positions.get(symbol, 0.0)
        if side_u == "BUY" and cur >= 0:
            is_entry = True
        if side_u == "SELL" and cur <= 0:
            is_entry = True
        if is_entry and self._open_positions_count() >= self.limits.max_open_positions:
            # allow if already has position in this symbol
            if abs(cur) <= 1e-12:
                return "MAX_OPEN_POSITIONS_EXCEEDED"
        # daily loss breaker
        if self._daily_loss_pct() >= self.limits.max_daily_loss_pct:
            return "DAILY_LOSS_CIRCUIT_BREAKER"
        return None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def get_server_time(self) -> Dict[str, Any]:
        try:
            r = self._http.get(f"{self.base_url}/fapi/v1/time")
            if r.status_code == 200:
                return r.json()
        except Exception as exc:
            log.debug("get_server_time failed: %s", exc)
        return {"serverTime": now_ms()}

    def get_account_summary(self) -> Dict[str, Any]:
        if self.mode == "SHADOW_DRY_RUN":
            return {
                "mode": self.mode,
                "totalWalletBalance": str(self.limits.starting_equity_usd),
                "availableBalance": str(self.limits.starting_equity_usd),
                "positions": list(self._positions.items()),
                "kill_switch_active": self.kill_switch_active,
            }
        # testnet
        try:
            params = self._signed_params({})
            r = self._http.get(f"{self.base_url}/fapi/v2/account", params=params, headers={"X-MBX-APIKEY": self.api_key})
            if r.status_code == 200:
                return r.json()
            return {"ok": False, "status_code": r.status_code, "error": r.text}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_open_positions(self) -> List[Dict[str, Any]]:
        if self.mode == "SHADOW_DRY_RUN":
            return [{"symbol": s, "positionAmt": str(q)} for s, q in self._positions.items() if abs(q) > 1e-12]
        try:
            params = self._signed_params({})
            r = self._http.get(f"{self.base_url}/fapi/v2/positionRisk", params=params, headers={"X-MBX-APIKEY": self.api_key})
            if r.status_code == 200:
                data = r.json()
                return data if isinstance(data, list) else [data]
            return []
        except Exception:
            return []

    def place_order(
        self,
        symbol: str,
        side: str,
        order_type: str = "MARKET",
        quantity: float = 0.0,
        price: Optional[float] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        symbol = (symbol or "").upper().strip()
        side_u = (side or "").upper().strip()
        # Risk guard first (before any order, even testnet).
        reason = self._risk_check(symbol, side_u, quantity, price)
        if reason is not None:
            result = {"ok": False, "mode": self.mode, "reason": reason, "blocked": True}
            self._audit({"action": "place_order", "symbol": symbol, "side": side_u,
                        "type": order_type, "quantity": quantity, "price": price,
                        "result": "REJECTED", "reason": reason})
            return result

        self._order_counter += 1
        order_id = f"SIM-{self._order_counter}" if self.mode == "SHADOW_DRY_RUN" else None

        if self.mode == "SHADOW_DRY_RUN":
            # Simulate immediate fill for market orders.
            qty = float(quantity)
            if side_u == "BUY":
                self._positions[symbol] = self._positions.get(symbol, 0.0) + qty
            else:
                self._positions[symbol] = self._positions.get(symbol, 0.0) - qty
            order_id = order_id or f"SIM-{self._order_counter}"
            result = {
                "ok": True,
                "mode": self.mode,
                "order_id": order_id,
                "symbol": symbol,
                "side": side_u,
                "type": order_type,
                "quantity": quantity,
                "price": price,
                "status": "FILLED",
            }
            self._audit({"action": "place_order", "symbol": symbol, "side": side_u,
                        "type": order_type, "quantity": quantity, "price": price,
                        "result": "FILLED", "order_id": order_id, "mode": self.mode})
            return result

        # Testnet mode: real signed request.
        try:
            params = {
                "symbol": symbol,
                "side": side_u,
                "type": order_type,
                "quantity": quantity,
            }
            if price is not None and order_type.upper() != "MARKET":
                params["price"] = price
                params["timeInForce"] = kwargs.get("time_in_force", "GTC")
            if price is not None and order_type.upper() == "MARKET":
                pass
            params = self._signed_params(params)
            r = self._http.post(
                f"{self.base_url}/fapi/v1/order",
                params=params,
                headers={"X-MBX-APIKEY": self.api_key},
            )
            data = {}
            try:
                data = r.json()
            except Exception:
                data = {"raw": r.text}
            ok = r.status_code == 200
            result = {"ok": ok, "mode": self.mode, "status_code": r.status_code,
                      "response": data}
            if ok and isinstance(data, dict) and "orderId" in data:
                result["order_id"] = data["orderId"]
            self._audit({"action": "place_order", "symbol": symbol, "side": side_u,
                        "type": order_type, "quantity": quantity, "price": price,
                        "result": "OK" if ok else "ERROR", "status_code": r.status_code,
                        "mode": self.mode})
            return result
        except Exception as exc:
            self._audit({"action": "place_order", "symbol": symbol, "side": side_u,
                        "type": order_type, "quantity": quantity, "price": price,
                        "result": "EXCEPTION", "error": str(exc)})
            return {"ok": False, "mode": self.mode, "error": str(exc)}

    def cancel_order(self, symbol: str, order_id: Optional[Any] = None) -> Dict[str, Any]:
        symbol = (symbol or "").upper().strip()
        if self.mode == "SHADOW_DRY_RUN":
            before = len(self._open_orders)
            self._open_orders = [o for o in self._open_orders if not (o.get("symbol") == symbol and (order_id is None or o.get("order_id") == order_id))]
            self._audit({"action": "cancel_order", "symbol": symbol, "order_id": order_id,
                        "result": "SIMULATED", "mode": self.mode})
            return {"ok": True, "mode": self.mode, "cancelled": before - len(self._open_orders)}
        try:
            params = {"symbol": symbol}
            if order_id is not None:
                params["orderId"] = order_id
            params = self._signed_params(params)
            r = self._http.delete(f"{self.base_url}/fapi/v1/order", params=params,
                                  headers={"X-MBX-APIKEY": self.api_key})
            data = {}
            try:
                data = r.json()
            except Exception:
                data = {"raw": r.text}
            ok = r.status_code == 200
            self._audit({"action": "cancel_order", "symbol": symbol, "order_id": order_id,
                        "result": "OK" if ok else "ERROR", "status_code": r.status_code})
            return {"ok": ok, "mode": self.mode, "status_code": r.status_code, "response": data}
        except Exception as exc:
            self._audit({"action": "cancel_order", "symbol": symbol, "order_id": order_id,
                        "result": "EXCEPTION", "error": str(exc)})
            return {"ok": False, "mode": self.mode, "error": str(exc)}

    def cancel_all_orders(self, symbol: str) -> Dict[str, Any]:
        symbol = (symbol or "").upper().strip()
        if self.mode == "SHADOW_DRY_RUN":
            before = len(self._open_orders)
            self._open_orders = [o for o in self._open_orders if o.get("symbol") != symbol]
            self._audit({"action": "cancel_all_orders", "symbol": symbol, "result": "SIMULATED",
                        "cancelled": before - len(self._open_orders), "mode": self.mode})
            return {"ok": True, "mode": self.mode, "cancelled": before - len(self._open_orders)}
        try:
            params = self._signed_params({"symbol": symbol})
            r = self._http.delete(f"{self.base_url}/fapi/v1/allOpenOrders", params=params,
                                  headers={"X-MBX-APIKEY": self.api_key})
            data = {}
            try:
                data = r.json()
            except Exception:
                data = {"raw": r.text}
            ok = r.status_code == 200
            self._audit({"action": "cancel_all_orders", "symbol": symbol,
                        "result": "OK" if ok else "ERROR", "status_code": r.status_code})
            return {"ok": ok, "mode": self.mode, "status_code": r.status_code, "response": data}
        except Exception as exc:
            return {"ok": False, "mode": self.mode, "error": str(exc)}

    def flatten_all_positions(self) -> Dict[str, Any]:
        """Emergency kill-switch: cancel all orders and close all positions."""
        self.kill_switch_active = True
        cancelled = 0
        closed = []
        # cancel all open orders across symbols
        symbols = set([o.get("symbol") for o in self._open_orders] + list(self._positions.keys()))
        for sym in symbols:
            res = self.cancel_all_orders(sym)
            cancelled += res.get("cancelled", 0) if isinstance(res, dict) else 0
        # close positions with market orders (shadow: just zero them)
        for sym, qty in list(self._positions.items()):
            if abs(qty) > 1e-12:
                side = "SELL" if qty > 0 else "BUY"
                # bypass risk guard for emergency flatten by directly adjusting state in shadow
                if self.mode == "SHADOW_DRY_RUN":
                    self._positions[sym] = 0.0
                    closed.append({"symbol": sym, "quantity": qty, "side": side})
                else:
                    r = self.place_order(sym, side, "MARKET", abs(qty))
                    closed.append({"symbol": sym, "quantity": qty, "result": r})
        self._open_orders = []
        self._audit({"action": "flatten_all_positions", "kill_switch": True,
                    "cancelled_orders": cancelled, "closed": closed, "mode": self.mode})
        return {"ok": True, "mode": self.mode, "kill_switch_active": True,
                "cancelled_orders": cancelled, "closed_positions": closed}

    def activate_kill_switch(self) -> Dict[str, Any]:
        self.kill_switch_active = True
        # cancel all open orders
        for sym in set(o.get("symbol") for o in self._open_orders):
            self.cancel_all_orders(sym)
        self._open_orders = []
        self._audit({"action": "activate_kill_switch", "mode": self.mode})
        return {"ok": True, "kill_switch_active": True, "mode": self.mode}

    def reset_kill_switch(self) -> Dict[str, Any]:
        self.kill_switch_active = False
        self._audit({"action": "reset_kill_switch", "mode": self.mode})
        return {"ok": True, "kill_switch_active": False, "mode": self.mode}

    def status(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "base_url": self.base_url,
            "live_authorized": "UNREACHABLE",
            "kill_switch_active": self.kill_switch_active,
            "limits": {
                "max_order_notional_usd": self.limits.max_order_notional_usd,
                "max_open_positions": self.limits.max_open_positions,
                "max_daily_loss_pct": self.limits.max_daily_loss_pct,
                "starting_equity_usd": self.limits.starting_equity_usd,
            },
            "open_positions": self._positions,
            "open_orders_count": len(self._open_orders),
            "daily_loss_pct": self._daily_loss_pct(),
            "daily_realized_loss_usd": self._daily_realized_loss_usd,
            "credentials_configured": bool(self.api_key and self.api_secret),
        }

    def recent_audit(self, limit: int = 20) -> List[Dict[str, Any]]:
        return self._read_audit(limit)

    def close(self) -> None:
        try:
            self._http.close()
        except Exception:
            pass

    def __del__(self):
        self.close()


# Module-level singleton
_client_singleton: Optional[BinanceFuturesTestnetClient] = None


def get_testnet_client() -> BinanceFuturesTestnetClient:
    global _client_singleton
    if _client_singleton is None:
        _client_singleton = BinanceFuturesTestnetClient()
    return _client_singleton


def reset_testnet_client() -> None:
    global _client_singleton
    _client_singleton = None
