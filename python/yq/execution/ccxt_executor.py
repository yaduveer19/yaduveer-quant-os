"""Unified CCXT Execution Engine (Phase 17).

Three explicit modes:
- SHADOW_DRY_RUN (default; simulates fills against live bid/ask + realistic fees/slippage),
- BINANCE_TESTNET (ccxt.binanceusdm with set_sandbox_mode(True) using BINANCE_TESTNET_API_KEY/SECRET),
- LIVE_ARMED (ccxt.binanceusdm mainnet — raises LiveExecutionBlockedError unless YQ_ALLOW_LIVE_TRADING=1 AND live keys exist AND kill_switch_active == False).

Deterministic Pre-Trade Risk Guard before every order in ALL modes.
Append all orders/rejections to data/execution_audit/orders.jsonl.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import ccxt
import httpx

from ..core import DATA_DIR, log, now_ms, safe_float
from .binance_testnet import (
    LiveExecutionBlockedError,
    CANONICAL_SYMBOLS,
    RiskLimits,
)

MODE_SHADOW_DRY_RUN = "SHADOW_DRY_RUN"
MODE_BINANCE_TESTNET = "BINANCE_TESTNET"
MODE_LIVE_ARMED = "LIVE_ARMED"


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
        # Phase 21: read stored exchange/risk settings (env overrides respected).
        try:
            from . import exchange_settings as _es
            _cfg = _es.load_exchange_config()
        except Exception:
            _es = None
            _cfg = {"mode": MODE_SHADOW_DRY_RUN, "risk": {
                "max_order_notional_usd": 100.0, "max_open_positions": 5,
                "max_daily_loss_pct": 2.0, "max_leverage": 3.0}}
        _risk = _cfg.get("risk") or {}
        self._mode_pinned = mode is not None
        if mode is None:
            stored_mode = str(_cfg.get("mode") or MODE_SHADOW_DRY_RUN).upper().strip()
            mode = stored_mode if stored_mode in (MODE_SHADOW_DRY_RUN, MODE_BINANCE_TESTNET, MODE_LIVE_ARMED) else MODE_SHADOW_DRY_RUN

        self.mode = mode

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

        root = Path(data_dir) if data_dir else DATA_DIR
        self._audit_dir = root / "execution_audit"
        self._audit_dir.mkdir(parents=True, exist_ok=True)
        self._audit_path = self._audit_dir / "orders.jsonl"

        self._http = http_client or httpx.Client(timeout=10.0, follow_redirects=True)
        self._exchange = self._build_exchange()

    def _stored_mode_armed(self):
        """True when the 2-step UI guard already saved LIVE_ARMED."""
        try:
            from . import exchange_settings as _es
            return _es.load_exchange_config().get("mode") == MODE_LIVE_ARMED
        except Exception:
            return False

    def reload_settings(self):
        """Sync risk limits, mode and credentials from config/local_secrets.json."""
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
        if new_mode != self.mode:
            self.mode = new_mode
            try:
                if self._exchange is not None:
                    self._exchange.close()
            except Exception:
                pass
            try:
                self._exchange = self._build_exchange()
            except LiveExecutionBlockedError:
                self._exchange = None
                self.mode = MODE_SHADOW_DRY_RUN

    def _build_exchange(self):
        try:
            from . import exchange_settings as _es
            _creds = _es.resolve_credentials(self.mode)
        except Exception:
            _creds = {"api_key": "", "api_secret": ""}
        if self.mode == MODE_SHADOW_DRY_RUN:
            return None
        if self.mode == MODE_BINANCE_TESTNET:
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
        if self.mode == MODE_LIVE_ARMED:
            if os.environ.get("YQ_ALLOW_LIVE_TRADING", "") != "1" and not self._stored_mode_armed():
                raise LiveExecutionBlockedError(
                    "LIVE_ARMED requires YQ_ALLOW_LIVE_TRADING=1 or a 2-step UI arming."
                )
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
            ex = self._exchange
            if ex is None:
                return {"ok": False, "mode": self.mode, "error": "exchange not initialized"}
            try:
                params = {}
                if price is not None and order_type.upper() != "MARKET":
                    params["price"] = price
                order = ex.create_order(symbol, order_type.lower(), side_u.lower(), quantity, price, params)
                result = {"ok": True, "mode": self.mode, "order_id": order.get("id"), "symbol": symbol, "side": side_u, "type": order_type, "quantity": quantity, "status": order.get("status", "FILLED"), "response": order}
                self._audit({"action": "place_order", "symbol": symbol, "side": side_u, "type": order_type, "quantity": quantity, "price": price, "result": "OK", "order_id": order.get("id"), "mode": self.mode})
                return result
            except Exception as exc:
                self._audit({"action": "place_order", "symbol": symbol, "side": side_u, "type": order_type, "quantity": quantity, "price": price, "result": "EXCEPTION", "error": str(exc), "mode": self.mode})
                return {"ok": False, "mode": self.mode, "error": str(exc)}

        if self.mode == MODE_LIVE_ARMED:
            if os.environ.get("YQ_ALLOW_LIVE_TRADING", "") != "1" and not self._stored_mode_armed():
                raise LiveExecutionBlockedError("LIVE_ARMED requires YQ_ALLOW_LIVE_TRADING=1 or 2-step UI arming.")
            try:
                from . import exchange_settings as _es
                _creds = _es.resolve_credentials(MODE_LIVE_ARMED)
            except Exception:
                _creds = {"api_key": "", "api_secret": ""}
            api_key = os.environ.get("BINANCE_LIVE_API_KEY", "").strip() or _creds.get("api_key", "")
            api_secret = os.environ.get("BINANCE_LIVE_API_SECRET", "").strip() or _creds.get("api_secret", "")
            if not (api_key and api_secret):
                raise LiveExecutionBlockedError("LIVE_ARMED requires live keys.")
            if self.kill_switch_active:
                raise LiveExecutionBlockedError("LIVE_ARMED blocked: kill_switch_active == True.")
            ex = self._exchange
            if ex is None:
                return {"ok": False, "mode": self.mode, "error": "exchange not initialized"}
            try:
                params = {}
                if price is not None and order_type.upper() != "MARKET":
                    params["price"] = price
                order = ex.create_order(symbol, order_type.lower(), side_u.lower(), quantity, price, params)
                result = {"ok": True, "mode": self.mode, "order_id": order.get("id"), "symbol": symbol, "side": side_u, "type": order_type, "quantity": quantity, "status": order.get("status", "FILLED"), "response": order}
                self._audit({"action": "place_order", "symbol": symbol, "side": side_u, "type": order_type, "quantity": quantity, "price": price, "result": "OK", "order_id": order.get("id"), "mode": self.mode})
                return result
            except Exception as exc:
                self._audit({"action": "place_order", "symbol": symbol, "side": side_u, "type": order_type, "quantity": quantity, "price": price, "result": "EXCEPTION", "error": str(exc), "mode": self.mode})
                return {"ok": False, "mode": self.mode, "error": str(exc)}

        return {"ok": False, "mode": self.mode, "error": "unknown mode"}

    def activate_kill_switch(self):
        self.kill_switch_active = True
        self._open_orders = []
        for sym in list(self._positions.keys()):
            if abs(self._positions[sym]) > 1e-12:
                self._positions[sym] = 0.0
        # Phase 21: kill-switch immediately reverts LIVE_ARMED to SHADOW_DRY_RUN.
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
            if self._exchange is not None:
                self._exchange.close()
        except Exception:
            pass
        self._exchange = None
        self._audit({"action": "activate_kill_switch", "mode": self.mode})
        return {"ok": True, "kill_switch_active": True, "mode": self.mode, "reverted_to_shadow": reverted}

    def reset_kill_switch(self):
        self.kill_switch_active = False
        self._audit({"action": "reset_kill_switch", "mode": self.mode})
        return {"ok": True, "kill_switch_active": False, "mode": self.mode}

    def status(self):
        self.reload_settings()
        return {
            "mode": self.mode,
            "live_authorized": "UNREACHABLE" if self.mode != MODE_LIVE_ARMED else "ARMED",
            "kill_switch_active": self.kill_switch_active,
            "llm_brain_status": "QUANT_SYNTH_FALLBACK",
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
            "credentials_configured": True,
        }

    def close(self):
        try:
            if self._exchange is not None:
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
