"""Unified Execution Engine (Phase 22).

Three explicit modes:
- SHADOW_DRY_RUN (default; simulates fills against live bid/ask + realistic fees/slippage),
- BINANCE_TESTNET (testnet keys; Delta India testnet when venue == delta_india, else ccxt Binance/Bybit sandbox),
- LIVE_ARMED (mainnet; raises LiveExecutionBlockedError unless YQ_ALLOW_LIVE_TRADING=1 OR the
  2-step UI guard saved LIVE_ARMED, live keys exist, and kill_switch_active == False).

Venues (primary #1 = delta_india, then binance, bybit):
- Entry orders attach exchange-native protective stop-loss (reduce_only=True) and optional
  take-profit (reduce_only=True). If the protective stop fails, the engine immediately
  rolls back with a reduce_only market close and returns ok=False.
- activate_kill_switch cancels all orders and flattens all exchange positions, verifies flat,
  and reverts LIVE_ARMED to SHADOW_DRY_RUN.

Deterministic Pre-Trade Risk Guard before every order in ALL modes.
Append all orders/rejections to data/execution_audit/orders.jsonl.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import ccxt
import httpx

from ..core import DATA_DIR, now_ms, safe_float

log = logging.getLogger(__name__)
from .binance_testnet import (
    LiveExecutionBlockedError,
    CANONICAL_SYMBOLS,
    RiskLimits,
)

MODE_SHADOW_DRY_RUN = "SHADOW_DRY_RUN"
MODE_BINANCE_TESTNET = "BINANCE_TESTNET"
MODE_LIVE_ARMED = "LIVE_ARMED"

_DELTA_TO_CANONICAL = {
    "BTCUSD": "BTCUSDT",
    "ETHUSD": "ETHUSDT",
    "SOLUSD": "SOLUSDT",
    "XRPUSD": "XRPUSDT",
    "BNBUSD": "BNBUSDT",
    "DOGEUSD": "DOGEUSDT",
}


class UnifiedExecutionEngine:
    def __init__(
        self,
        mode=None,
        data_dir=None,
        http_client=None,
        max_order_notional_usd=None,
        max_open_positions=None,
        max_daily_loss_pct=None,
        starting_equity_usd=1000.0,
        max_leverage=None,
        fees_bps=5.0,
        slippage_bps=2.0,
    ):
        # Read stored exchange/risk settings (env overrides respected).
        try:
            from . import exchange_settings as _es
            _cfg = _es.load_exchange_config()
        except Exception:
            _es = None
            _cfg = {"mode": MODE_SHADOW_DRY_RUN, "risk": {
                "max_order_notional_usd": 100.0, "max_open_positions": 5,
                "max_daily_loss_pct": 2.0, "max_leverage": 3.0},
                "profile": "BALANCED", "active_exchange": "delta_india"}
        _risk = _cfg.get("risk") or {}
        self._mode_pinned = mode is not None
        if mode is None:
            stored_mode = str(_cfg.get("mode") or MODE_SHADOW_DRY_RUN).upper().strip()
            mode = stored_mode if stored_mode in (MODE_SHADOW_DRY_RUN, MODE_BINANCE_TESTNET, MODE_LIVE_ARMED) else MODE_SHADOW_DRY_RUN

        self.mode = mode
        self.exchange_venue = str(_cfg.get("active_exchange") or "delta_india").lower()
        self.risk_profile = str(_cfg.get("profile") or "BALANCED").upper()

        self.limits = RiskLimits(
            max_order_notional_usd=float(max_order_notional_usd if max_order_notional_usd is not None else _risk.get("max_order_notional_usd", 100.0)),
            max_open_positions=int(max_open_positions if max_open_positions is not None else _risk.get("max_open_positions", 3)),
            max_daily_loss_pct=float(max_daily_loss_pct if max_daily_loss_pct is not None else _risk.get("max_daily_loss_pct", 2.0)),
            starting_equity_usd=float(starting_equity_usd),
        )
        self.max_leverage = float(max_leverage if max_leverage is not None else _risk.get("max_leverage", 5.0))
        self.fees_bps = float(fees_bps)
        self.slippage_bps = float(slippage_bps)

        self.kill_switch_active = False
        self._positions = {}
        self._open_orders = []
        self._daily_realized_loss_usd = 0.0
        self._daily_unrealized_loss_usd = 0.0
        self._order_counter = 0
        self._last_kill_switch_result = None

        root = Path(data_dir) if data_dir else DATA_DIR
        self._audit_dir = root / "execution_audit"
        self._audit_dir.mkdir(parents=True, exist_ok=True)
        self._audit_path = self._audit_dir / "orders.jsonl"

        self._http = http_client or httpx.Client(timeout=10.0, follow_redirects=True)
        self._exchange = self._build_exchange()

    # ------------------------------------------------------------ helpers
    def _stored_mode_armed(self):
        """True when the 2-step UI guard already saved LIVE_ARMED."""
        try:
            from . import exchange_settings as _es
            return _es.load_exchange_config().get("mode") == MODE_LIVE_ARMED
        except Exception:
            return False

    def _effective_venue_for(self, mode: str) -> str:
        try:
            from . import exchange_settings as _es
            cfg = _es.load_exchange_config()
            return str(_es.effective_venue(mode, cfg)).lower()
        except Exception:
            return self.exchange_venue

    def reload_settings(self):
        """Sync risk limits, mode, venue and credentials from config/local_secrets.json."""
        try:
            from . import exchange_settings as _es
            cfg = _es.load_exchange_config()
        except Exception:
            return
        risk = cfg.get("risk") or {}
        self.limits.max_order_notional_usd = float(risk.get("max_order_notional_usd", self.limits.max_order_notional_usd))
        self.limits.max_open_positions = int(risk.get("max_open_positions", self.limits.max_open_positions))
        self.limits.max_daily_loss_pct = float(risk.get("max_daily_loss_pct", self.limits.max_daily_loss_pct))
        self.max_leverage = float(risk.get("max_leverage", self.max_leverage))
        self.risk_profile = str(cfg.get("profile") or self.risk_profile).upper()
        new_mode = self.mode
        if not self._mode_pinned:
            stored = str(cfg.get("mode") or MODE_SHADOW_DRY_RUN).upper().strip()
            if stored in (MODE_SHADOW_DRY_RUN, MODE_BINANCE_TESTNET, MODE_LIVE_ARMED):
                new_mode = stored
        if self.kill_switch_active and new_mode == MODE_LIVE_ARMED:
            new_mode = MODE_SHADOW_DRY_RUN
            try:
                from . import exchange_settings as _es
                _es.force_shadow_mode()
            except Exception:
                pass
        new_venue = self._effective_venue_for(new_mode) if new_mode != MODE_SHADOW_DRY_RUN else str(cfg.get("active_exchange") or self.exchange_venue).lower()
        if new_mode != self.mode or new_venue != self.exchange_venue:
            self.mode = new_mode
            self.exchange_venue = new_venue
            try:
                if self._exchange is not None and hasattr(self._exchange, "close"):
                    self._exchange.close()
            except Exception:
                pass
            try:
                self._exchange = self._build_exchange()
            except LiveExecutionBlockedError:
                self._exchange = None
                self.mode = MODE_SHADOW_DRY_RUN
        else:
            self.exchange_venue = new_venue

    def _build_exchange(self):
        mode = self.mode
        if mode == MODE_SHADOW_DRY_RUN:
            return None
        venue = self._effective_venue_for(mode)
        self.exchange_venue = venue

        try:
            from . import exchange_settings as _es
            _creds = _es.resolve_credentials(mode, venue=venue)
        except Exception:
            _creds = {"api_key": "", "api_secret": ""}

        if venue == "delta_india":
            api_key = _creds.get("api_key", "")
            api_secret = _creds.get("api_secret", "")
            if mode == MODE_LIVE_ARMED:
                if os.environ.get("YQ_ALLOW_LIVE_TRADING", "") != "1" and not self._stored_mode_armed():
                    raise LiveExecutionBlockedError(
                        "LIVE_ARMED requires YQ_ALLOW_LIVE_TRADING=1 or a 2-step UI arming."
                    )
                if self.kill_switch_active:
                    raise LiveExecutionBlockedError("LIVE_ARMED blocked: kill_switch_active == True.")
                if not (api_key and api_secret):
                    raise LiveExecutionBlockedError(
                        "LIVE_ARMED requires DELTA_LIVE_API_KEY and DELTA_LIVE_API_SECRET."
                    )
            from .delta_india import (
                DeltaIndiaClient,
                DELTA_INDIA_LIVE_BASE_URL,
                DELTA_INDIA_TESTNET_BASE_URL,
            )
            base = DELTA_INDIA_LIVE_BASE_URL if mode == MODE_LIVE_ARMED else DELTA_INDIA_TESTNET_BASE_URL
            try:
                return DeltaIndiaClient(base_url=base, api_key=api_key, api_secret=api_secret, timeout=10.0)
            except Exception as exc:
                log.warning("Failed to init Delta India client: %s", exc)
                return None

        if mode == MODE_BINANCE_TESTNET:
            if venue == "bybit":
                api_key = os.environ.get("BYBIT_API_KEY", "").strip() or _creds.get("api_key", "")
                api_secret = os.environ.get("BYBIT_API_SECRET", "").strip() or _creds.get("api_secret", "")
                try:
                    ex = ccxt.bybit({"apiKey": api_key, "secret": api_secret, "enableRateLimit": True})
                    ex.set_sandbox_mode(True)
                    return ex
                except Exception as exc:
                    log.warning("Failed to init Bybit testnet exchange: %s", exc)
                    return None
            api_key = os.environ.get("BINANCE_TESTNET_API_KEY", "").strip() or _creds.get("api_key", "")
            api_secret = os.environ.get("BINANCE_TESTNET_API_SECRET", "").strip() or _creds.get("api_secret", "")
            try:
                ex = ccxt.binanceusdm({
                    "apiKey": api_key,
                    "secret": api_secret,
                    "enableRateLimit": True,
                })
                ex.set_sandbox_mode(True)
                return ex
            except Exception as exc:
                log.warning("Failed to init testnet exchange: %s", exc)
                return None

        if mode == MODE_LIVE_ARMED:
            if os.environ.get("YQ_ALLOW_LIVE_TRADING", "") != "1" and not self._stored_mode_armed():
                raise LiveExecutionBlockedError(
                    "LIVE_ARMED requires YQ_ALLOW_LIVE_TRADING=1 or a 2-step UI arming."
                )
            if venue == "bybit":
                api_key = os.environ.get("BYBIT_API_KEY", "").strip() or _creds.get("api_key", "")
                api_secret = os.environ.get("BYBIT_API_SECRET", "").strip() or _creds.get("api_secret", "")
                if not (api_key and api_secret):
                    raise LiveExecutionBlockedError("LIVE_ARMED requires BYBIT_API_KEY and BYBIT_API_SECRET.")
                if self.kill_switch_active:
                    raise LiveExecutionBlockedError("LIVE_ARMED blocked: kill_switch_active == True.")
                try:
                    return ccxt.bybit({"apiKey": api_key, "secret": api_secret, "enableRateLimit": True})
                except Exception as exc:
                    log.warning("Failed to init live Bybit exchange: %s", exc)
                    return None
            api_key = os.environ.get("BINANCE_LIVE_API_KEY", "").strip() or _creds.get("api_key", "")
            api_secret = os.environ.get("BINANCE_LIVE_API_SECRET", "").strip() or _creds.get("api_secret", "")
            if not (api_key and api_secret):
                raise LiveExecutionBlockedError(
                    "LIVE_ARMED requires BINANCE_LIVE_API_KEY and BINANCE_LIVE_API_SECRET."
                )
            if self.kill_switch_active:
                raise LiveExecutionBlockedError(
                    "LIVE_ARMED blocked: kill_switch_active == True."
                )
            try:
                ex = ccxt.binanceusdm({
                    "apiKey": api_key,
                    "secret": api_secret,
                    "enableRateLimit": True,
                })
                return ex
            except Exception as exc:
                log.warning("Failed to init live exchange: %s", exc)
                return None
        return None

    def _audit(self, record):
        try:
            rec = {"ts_ms": now_ms(), **record}
            with open(self._audit_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, default=str) + "\n")
        except Exception as exc:
            log.warning("execution audit write failed: %s", exc)

    def _daily_loss_pct(self):
        loss = self._daily_realized_loss_usd + self._daily_unrealized_loss_usd
        eq = self.limits.starting_equity_usd or 1.0
        return (loss / eq) * 100.0

    def _open_positions_count(self):
        return sum(1 for q in self._positions.values() if abs(q) > 1e-12)

    def _risk_check(self, symbol, side, quantity, price, stop_loss=None, leverage=None):
        if self.kill_switch_active:
            return "KILL_SWITCH_ACTIVE"
        if symbol not in CANONICAL_SYMBOLS:
            return "NON_CANONICAL_SYMBOL"
        if leverage is not None and leverage > self.max_leverage:
            return "LEVERAGE_CAP_EXCEEDED"
        if stop_loss is None:
            return "MANDATORY_STOP_LOSS_REQUIRED"
        px = price if price is not None else 0.0
        notional = abs(float(quantity)) * float(px)
        if notional > self.limits.max_order_notional_usd + 1e-9:
            return "NOTIONAL_CAP_EXCEEDED"
        side_u = (side or "").upper()
        cur = self._positions.get(symbol, 0.0)
        is_entry = False
        if side_u == "BUY" and cur >= 0:
            is_entry = True
        if side_u == "SELL" and cur <= 0:
            is_entry = True
        if is_entry and self._open_positions_count() >= self.limits.max_open_positions:
            if abs(cur) <= 1e-12:
                return "MAX_OPEN_POSITIONS_EXCEEDED"
        if self._daily_loss_pct() >= self.limits.max_daily_loss_pct:
            return "DAILY_LOSS_CIRCUIT_BREAKER"
        return None

    # ------------------------------------------------- exchange-native safety
    @staticmethod
    def _close_side(side_u: str) -> str:
        return "sell" if (side_u or "").upper() in ("BUY", "LONG") else "buy"

    def _attach_exchange_protective_orders(self, ex, symbol, side_u, quantity, stop_loss, take_profit):
        """Attach reduce-only SL (mandatory) and optional TP. Rollback on SL failure."""
        close_side = self._close_side(side_u)
        if not hasattr(ex, "create_order"):
            return {"ok": False, "error": "exchange does not support create_order", "rollback": {"ok": False}}
        try:
            sl_order = ex.create_order(
                symbol, "STOP_MARKET", close_side, quantity, None,
                {"stopPrice": stop_loss, "reduceOnly": True},
            )
            sl_id = sl_order.get("id") if isinstance(sl_order, dict) else None
        except Exception as exc:
            # Fail-safe rollback: close the just-opened position with reduceOnly market.
            rb_ok = False
            rb_id = None
            rb_err = None
            try:
                rb = ex.create_order(symbol, "market", close_side, quantity, None, {"reduceOnly": True})
                rb_id = rb.get("id") if isinstance(rb, dict) else None
                rb_ok = True
            except Exception as rb_exc:
                rb_err = f"{type(rb_exc).__name__}: {rb_exc}"[:200]
            return {
                "ok": False,
                "error": f"Protective stop failed: {exc}"[:240],
                "rollback": {"ok": rb_ok, "order_id": rb_id, "error": rb_err},
                "position_closed": rb_ok,
            }
        out: Dict[str, Any] = {"ok": True, "stop_loss_order_id": sl_id, "take_profit_order_id": None}
        if take_profit is not None:
            try:
                tp_order = ex.create_order(
                    symbol, "TAKE_PROFIT_MARKET", close_side, quantity, None,
                    {"stopPrice": take_profit, "reduceOnly": True},
                )
                out["take_profit_order_id"] = tp_order.get("id") if isinstance(tp_order, dict) else None
            except Exception as exc:
                out["take_profit_error"] = f"{type(exc).__name__}: {exc}"[:200]
        return out

    def _delta_contracts(self, ex, symbol, quantity):
        try:
            products = ex.get_products()
            from .delta_india import DeltaIndiaClient
            canonical = DeltaIndiaClient.canonical_symbol(symbol)
            for p in products:
                if isinstance(p, dict) and str(p.get("symbol") or "").upper() == canonical:
                    cv = safe_float(p.get("contract_value"))
                    if cv and cv > 0:
                        return max(1, int(round(float(quantity) / float(cv))))
        except Exception:
            pass
        try:
            q = float(quantity)
            return max(1, int(round(q))) if q >= 1 else 1
        except Exception:
            return 1

    def _place_exchange_order(self, symbol, side_u, order_type, quantity, price, stop_loss, take_profit):
        """Place on the initialized exchange (Delta India or ccxt) with native SL/TP."""
        ex = self._exchange
        if ex is None:
            return {"ok": False, "mode": self.mode, "error": "exchange not initialized"}

        if self.exchange_venue == "delta_india":
            try:
                contracts = self._delta_contracts(ex, symbol, quantity)
                res = ex.place_order(
                    symbol=symbol,
                    side=side_u,
                    quantity=contracts,
                    order_type="market_order" if str(order_type).upper() == "MARKET" else str(order_type).lower(),
                    price=price,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                )
                res = dict(res or {})
                res.setdefault("mode", self.mode)
                res.setdefault("venue", "delta_india")
                res.setdefault("quantity", quantity)
                self._audit({
                    "action": "place_order", "symbol": symbol, "side": side_u,
                    "type": order_type, "quantity": quantity, "price": price,
                    "result": "OK" if res.get("ok") else "FAILED",
                    "order_id": res.get("order_id"), "mode": self.mode, "venue": "delta_india",
                    "stop_loss_order_id": res.get("stop_loss_order_id"),
                    "rollback": res.get("rollback"),
                })
                return res
            except Exception as exc:
                self._audit({"action": "place_order", "symbol": symbol, "side": side_u, "type": order_type,
                             "quantity": quantity, "price": price, "result": "EXCEPTION",
                             "error": str(exc), "mode": self.mode, "venue": "delta_india"})
                return {"ok": False, "mode": self.mode, "venue": "delta_india", "error": str(exc)}

        # ccxt path (Binance / Bybit)
        try:
            params = {}
            if price is not None and str(order_type).upper() != "MARKET":
                params["price"] = price
            order = ex.create_order(symbol, str(order_type).lower(), side_u.lower(), quantity, price, params)
            result = {
                "ok": True, "mode": self.mode, "venue": self.exchange_venue,
                "order_id": order.get("id"), "symbol": symbol, "side": side_u,
                "type": order_type, "quantity": quantity,
                "status": order.get("status", "FILLED"), "response": order,
            }
            protective = self._attach_exchange_protective_orders(ex, symbol, side_u, quantity, stop_loss, take_profit)
            if not protective.get("ok"):
                result["ok"] = False
                result["error"] = protective.get("error")
                result["rollback"] = protective.get("rollback")
                result["position_closed"] = protective.get("position_closed", False)
                self._audit({
                    "action": "place_order", "symbol": symbol, "side": side_u, "type": order_type,
                    "quantity": quantity, "price": price, "result": "ROLLED_BACK",
                    "order_id": order.get("id"), "error": result["error"],
                    "rollback": result["rollback"], "mode": self.mode, "venue": self.exchange_venue,
                })
                return result
            result["stop_loss_order_id"] = protective.get("stop_loss_order_id")
            result["take_profit_order_id"] = protective.get("take_profit_order_id")
            if protective.get("take_profit_error"):
                result["take_profit_error"] = protective.get("take_profit_error")
            self._audit({
                "action": "place_order", "symbol": symbol, "side": side_u, "type": order_type,
                "quantity": quantity, "price": price, "result": "OK",
                "order_id": order.get("id"), "mode": self.mode, "venue": self.exchange_venue,
                "stop_loss_order_id": result.get("stop_loss_order_id"),
            })
            return result
        except Exception as exc:
            self._audit({"action": "place_order", "symbol": symbol, "side": side_u, "type": order_type,
                         "quantity": quantity, "price": price, "result": "EXCEPTION",
                         "error": str(exc), "mode": self.mode, "venue": self.exchange_venue})
            return {"ok": False, "mode": self.mode, "venue": self.exchange_venue, "error": str(exc)}

    def place_order(self, symbol, side, order_type="MARKET", quantity=0.0, price=None, stop_loss=None, take_profit=None, leverage=None):
        self.reload_settings()
        symbol = (symbol or "").upper().strip()
        side_u = (side or "").upper().strip()
        reason = self._risk_check(symbol, side_u, quantity, price, stop_loss, leverage)
        if reason is not None:
            result = {"ok": False, "mode": self.mode, "reason": reason, "blocked": True}
            self._audit({"action": "place_order", "symbol": symbol, "side": side_u, "type": order_type, "quantity": quantity, "price": price, "result": "REJECTED", "reason": reason})
            return result

        self._order_counter += 1

        if self.mode == MODE_SHADOW_DRY_RUN:
            fill_price = price if price is not None else 50000.0
            try:
                ex = ccxt.binance()
                ticker = ex.fetch_ticker(symbol)
                if isinstance(ticker, dict):
                    bid = safe_float(ticker.get("bid"))
                    ask = safe_float(ticker.get("ask"))
                    if side_u == "BUY" and ask is not None:
                        fill_price = ask
                    elif side_u == "SELL" and bid is not None:
                        fill_price = bid
            except Exception:
                pass
            if side_u == "BUY":
                fill_price = fill_price * (1.0 + self.slippage_bps / 10000.0)
            else:
                fill_price = fill_price * (1.0 - self.slippage_bps / 10000.0)
            notional = abs(quantity) * fill_price
            fee = notional * (self.fees_bps / 10000.0)

            qty = float(quantity)
            if side_u == "BUY":
                self._positions[symbol] = self._positions.get(symbol, 0.0) + qty
            else:
                self._positions[symbol] = self._positions.get(symbol, 0.0) - qty

            order_id = "SIM-" + str(self._order_counter)
            result = {
                "ok": True,
                "mode": self.mode,
                "venue": self.exchange_venue,
                "order_id": order_id,
                "symbol": symbol,
                "side": side_u,
                "type": order_type,
                "quantity": quantity,
                "fill_price": fill_price,
                "fees_usd": round(fee, 4),
                "status": "FILLED",
            }
            self._audit({"action": "place_order", "symbol": symbol, "side": side_u, "type": order_type, "quantity": quantity, "price": price, "fill_price": fill_price, "fees_usd": fee, "result": "FILLED", "order_id": order_id, "mode": self.mode})
            return result

        if self.mode == MODE_BINANCE_TESTNET:
            return self._place_exchange_order(symbol, side_u, order_type, quantity, price, stop_loss, take_profit)

        if self.mode == MODE_LIVE_ARMED:
            if os.environ.get("YQ_ALLOW_LIVE_TRADING", "") != "1" and not self._stored_mode_armed():
                raise LiveExecutionBlockedError("LIVE_ARMED requires YQ_ALLOW_LIVE_TRADING=1 or 2-step UI arming.")
            try:
                from . import exchange_settings as _es
                _creds = _es.resolve_credentials(MODE_LIVE_ARMED, venue=self.exchange_venue)
            except Exception:
                _creds = {"api_key": "", "api_secret": ""}
            if not (_creds.get("api_key") and _creds.get("api_secret")):
                raise LiveExecutionBlockedError("LIVE_ARMED requires live keys.")
            if self.kill_switch_active:
                raise LiveExecutionBlockedError("LIVE_ARMED blocked: kill_switch_active == True.")
            return self._place_exchange_order(symbol, side_u, order_type, quantity, price, stop_loss, take_profit)

        return {"ok": False, "mode": self.mode, "error": "unknown mode"}

    # ------------------------------------------------------------- kill-switch
    def _flatten_exchange_positions(self) -> Dict[str, Any]:
        """Cancel exchange orders and flatten positions; verify flat when possible."""
        ex = self._exchange
        if ex is None or self.mode == MODE_SHADOW_DRY_RUN:
            return {"attempted": False, "verified_flat": True, "cancelled": False, "closed": [], "errors": []}

        if self.exchange_venue == "delta_india" and hasattr(ex, "activate_kill_switch"):
            try:
                res = ex.activate_kill_switch()
                return {"attempted": True, "verified_flat": bool(res.get("verified_flat")),
                        "cancelled": bool((res.get("cancel_all_orders") or {}).get("ok")),
                        "closed": (res.get("flatten") or {}).get("closed", []),
                        "errors": (res.get("flatten") or {}).get("errors", []),
                        "details": res}
            except Exception as exc:
                return {"attempted": True, "verified_flat": False, "cancelled": False, "closed": [],
                        "errors": [f"delta kill-switch failed: {type(exc).__name__}: {exc}"[:200]]}

        cancelled = False
        closed: List[Dict[str, Any]] = []
        errors: List[str] = []
        try:
            ex.cancel_all_orders()
            cancelled = True
        except Exception as exc:
            errors.append(f"cancel_all_orders: {type(exc).__name__}: {exc}"[:160])

        positions = []
        positions_read_ok = False
        try:
            positions = ex.fetch_positions() or []
            positions_read_ok = True
        except Exception as exc:
            errors.append(f"fetch_positions: {type(exc).__name__}: {exc}"[:160])

        for p in positions:
            if not isinstance(p, dict):
                continue
            try:
                contracts = abs(float(p.get("contracts") or 0.0))
            except Exception:
                contracts = 0.0
            if contracts <= 0:
                continue
            sym = p.get("symbol")
            side = str(p.get("side") or "").lower()
            close_side = "sell" if side == "long" else "buy"
            try:
                order = ex.create_order(sym, "market", close_side, contracts, None, {"reduceOnly": True})
                closed.append({"symbol": sym, "side": close_side, "contracts": contracts,
                               "order_id": order.get("id") if isinstance(order, dict) else None})
            except Exception as exc:
                errors.append(f"close {sym}: {type(exc).__name__}: {exc}"[:160])

        verified_flat = False
        if positions_read_ok or closed:
            try:
                after = ex.fetch_positions() or []
                still_open = []
                for p in after:
                    if not isinstance(p, dict):
                        continue
                    try:
                        if abs(float(p.get("contracts") or 0.0)) > 1e-12:
                            still_open.append(p)
                    except Exception:
                        continue
                verified_flat = len(still_open) == 0
            except Exception as exc:
                errors.append(f"verify_flat: {type(exc).__name__}: {exc}"[:160])

        return {"attempted": True, "verified_flat": bool(verified_flat), "cancelled": cancelled,
                "closed": closed, "errors": errors}

    def reconcile_exchange_positions(self) -> Dict[str, Any]:
        """Read positions from the live exchange and sync local position map."""
        ex = self._exchange
        if ex is None or self.mode == MODE_SHADOW_DRY_RUN:
            return {"ok": True, "venue": self.exchange_venue, "positions": dict(self._positions),
                    "count": self._open_positions_count(), "attempted": False}
        try:
            synced: Dict[str, float] = {}
            if self.exchange_venue == "delta_india" and hasattr(ex, "get_open_positions"):
                for p in ex.get_open_positions() or []:
                    if not isinstance(p, dict):
                        continue
                    try:
                        size = float(p.get("size") or 0.0)
                    except Exception:
                        continue
                    if abs(size) <= 1e-12:
                        continue
                    canonical = _DELTA_TO_CANONICAL.get(str(p.get("symbol") or "").upper())
                    if canonical is None:
                        pid = p.get("product_id")
                        canonical = f"PRODUCT_{pid}" if pid is not None else None
                    if canonical:
                        side_raw = str(p.get("side") or "").lower()
                        signed = -abs(size) if (size < 0 or side_raw in ("sell", "short")) else abs(size)
                        synced[canonical] = synced.get(canonical, 0.0) + signed
            else:
                for p in ex.fetch_positions() or []:
                    if not isinstance(p, dict):
                        continue
                    try:
                        contracts = float(p.get("contracts") or 0.0)
                    except Exception:
                        continue
                    if abs(contracts) <= 1e-12:
                        continue
                    sym = str(p.get("symbol") or "").upper()
                    canon = sym.replace("/USDT:USDT", "USDT").replace("/USDT", "USDT").replace("/", "").replace(":USDT", "")
                    side_raw = str(p.get("side") or "").lower()
                    synced[canon] = synced.get(canon, 0.0) + (-abs(contracts) if side_raw == "short" else abs(contracts))
            self._positions.update({k: v for k, v in synced.items() if abs(v) > 1e-12})
            return {"ok": True, "venue": self.exchange_venue, "positions": dict(synced),
                    "count": len([v for v in synced.values() if abs(v) > 1e-12]), "attempted": True}
        except Exception as exc:
            return {"ok": False, "venue": self.exchange_venue, "error": f"{type(exc).__name__}: {exc}"[:200], "attempted": True}

    def activate_kill_switch(self):
        # Real exchange-side cancel + flatten + verify while exchange is still connected.
        try:
            flatten = self._flatten_exchange_positions()
        except Exception as exc:
            flatten = {"attempted": True, "verified_flat": False, "errors": [str(exc)]}
        self._last_kill_switch_result = flatten

        self.kill_switch_active = True
        self._open_orders = []
        for sym in list(self._positions.keys()):
            if abs(self._positions[sym]) > 1e-12:
                self._positions[sym] = 0.0
        # Kill-switch immediately reverts LIVE_ARMED to SHADOW_DRY_RUN.
        reverted = False
        if self.mode == MODE_LIVE_ARMED:
            self.mode = MODE_SHADOW_DRY_RUN
            reverted = True
        try:
            from . import exchange_settings as _es
            if _es.load_exchange_config().get("mode") == MODE_LIVE_ARMED:
                _es.force_shadow_mode()
                reverted = True
        except Exception:
            pass
        try:
            if self._exchange is not None and hasattr(self._exchange, "close"):
                self._exchange.close()
        except Exception:
            pass
        self._exchange = None
        self._audit({"action": "activate_kill_switch", "mode": self.mode,
                     "verified_flat": flatten.get("verified_flat"), "closed": len(flatten.get("closed") or [])})
        out = {
            "ok": True,
            "kill_switch_active": True,
            "mode": self.mode,
            "reverted_to_shadow": reverted,
            "verified_flat": bool(flatten.get("verified_flat")),
            "exchange_flatten": flatten,
        }
        return out

    def reset_kill_switch(self):
        self.kill_switch_active = False
        self._audit({"action": "reset_kill_switch", "mode": self.mode})
        return {"ok": True, "kill_switch_active": False, "mode": self.mode}

    def status(self):
        self.reload_settings()
        # Dynamic LLM brain status from saved provider settings (no network call).
        llm_status = "QUANT_SYNTH_FALLBACK"
        llm_model = None
        try:
            from ..harness import llm_providers
            lcfg = llm_providers.load_llm_config()
            llm_model = lcfg.get("model")
            if lcfg.get("base_url") and (lcfg.get("api_key") or not lcfg.get("requires_key", True)):
                llm_status = "LLM_CONNECTED"
        except Exception:
            pass
        # Dynamic credential status for the active mode/venue.
        credentials_configured = False
        creds_saved = False
        try:
            from . import exchange_settings as _es
            cfg = _es.load_exchange_config()
            if self.mode == MODE_SHADOW_DRY_RUN:
                credentials_configured = True
            else:
                creds = _es.resolve_credentials(self.mode, venue=self.exchange_venue)
                creds_saved = bool(creds.get("api_key") and creds.get("api_secret"))
                credentials_configured = bool(self._exchange is not None and creds_saved)
        except Exception:
            credentials_configured = self._exchange is not None
        return {
            "mode": self.mode,
            "exchange": self.exchange_venue,
            "risk_profile": self.risk_profile,
            "live_authorized": "UNREACHABLE" if self.mode != MODE_LIVE_ARMED else "ARMED",
            "kill_switch_active": self.kill_switch_active,
            "llm_brain_status": llm_status,
            "llm_model": llm_model,
            "limits": {
                "max_order_notional_usd": self.limits.max_order_notional_usd,
                "max_open_positions": self.limits.max_open_positions,
                "max_daily_loss_pct": self.limits.max_daily_loss_pct,
                "max_leverage": self.max_leverage,
                "fees_bps": self.fees_bps,
                "slippage_bps": self.slippage_bps,
            },
            "open_positions": dict(self._positions),
            "open_orders_count": len(self._open_orders),
            "daily_loss_pct": self._daily_loss_pct(),
            "credentials_configured": credentials_configured,
            "credentials_saved": creds_saved,
            "last_kill_switch": self._last_kill_switch_result,
        }

    def close(self):
        try:
            if self._exchange is not None and hasattr(self._exchange, "close"):
                self._exchange.close()
        except Exception:
            pass
        try:
            self._http.close()
        except Exception:
            pass

    def __del__(self):
        self.close()


_engine_singleton = None


def get_unified_engine():
    global _engine_singleton
    if _engine_singleton is None:
        _engine_singleton = UnifiedExecutionEngine()
    return _engine_singleton


def reset_unified_engine():
    global _engine_singleton
    _engine_singleton = None
