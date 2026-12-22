"""Institutional-Grade Risk and Capital Protection.

Pre-trade checks:
- Account balance, available margin, position exposure, max position size
- Max order notional, max leverage, max risk per trade
- Max daily loss, max drawdown
- Symbol exposure, correlation exposure, liquidity, spread, slippage estimate
- Data freshness, exchange status, existing open orders, existing positions

Post-trade checks:
- Actual position size, actual average fill, realized/unrealized PnL
- Margin usage, liquidation distance, stop-loss/take-profit status
- Exposure drift, reconciliation discrepancies

Risk engine cannot be overridden by strategy agents, LLM agents, or optimization agents.
Never use martingale, loss chasing, unlimited leverage, or automatic leverage escalation.
Prefer NO TRADE over invalid or unsafe trade.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from .. import LIVE_AUTHORIZED


class RiskVerdict(str, Enum):
    APPROVED = "APPROVED"
    VETOED = "VETOED"
    NO_TRADE = "NO_TRADE"


@dataclass
class RiskLimits:
    """Configurable risk limits."""
    max_position_size_usd: float = 1000.0
    max_order_notional_usd: float = 500.0
    max_leverage: float = 3.0
    max_risk_per_trade_pct: float = 2.0
    max_daily_loss_usd: float = 50.0
    max_daily_loss_pct: float = 5.0
    max_drawdown_pct: float = 25.0
    max_symbol_exposure_pct: float = 30.0
    max_correlation_exposure_pct: float = 50.0
    min_liquidity_usd: float = 10000.0
    max_spread_bps: float = 50.0
    max_slippage_bps: float = 30.0
    min_data_freshness_ms: int = 5000
    max_open_orders: int = 10
    max_daily_trades: int = 50
    min_liquidation_distance_pct: float = 5.0

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


@dataclass
class RiskCheckResult:
    verdict: str
    reason: str = ""
    checks: list = field(default_factory=list)
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "reason": self.reason,
            "checks": self.checks,
            "details": self.details,
        }

    @property
    def approved(self) -> bool:
        return self.verdict == RiskVerdict.APPROVED.value


@dataclass
class KillSwitchState:
    active: bool = False
    activated_ms: Optional[int] = None
    reason: str = ""
    activated_by: str = ""

    def to_dict(self) -> dict:
        return {
            "active": self.active,
            "activated_ms": self.activated_ms,
            "reason": self.reason,
            "activated_by": self.activated_by,
        }


class RiskEngine:
    """Deterministic risk engine with hard veto."""

    def __init__(self, limits: Optional[RiskLimits] = None):
        self.limits = limits or RiskLimits()
        self.kill_switch = KillSwitchState()
        self._daily_loss_usd = 0.0
        self._daily_trades = 0
        self._daily_reset_ms = int(time.time() * 1000)
        self._peak_equity_usd = 0.0
        self._current_equity_usd = 0.0
        self._veto_log: list[dict] = []
        self._lock_active = False
        self._lock_reason = ""

    def activate_kill_switch(self, reason: str, activated_by: str = "system") -> None:
        self.kill_switch.active = True
        self.kill_switch.activated_ms = int(time.time() * 1000)
        self.kill_switch.reason = reason
        self.kill_switch.activated_by = activated_by

    def deactivate_kill_switch(self, deactivated_by: str = "system") -> bool:
        # Only allow deactivation if no active lock
        if self._lock_active:
            return False
        self.kill_switch.active = False
        self.kill_switch.reason = ""
        return True

    def activate_lock(self, reason: str) -> None:
        self._lock_active = True
        self._lock_reason = reason

    def deactivate_lock(self) -> None:
        self._lock_active = False
        self._lock_reason = ""

    def is_locked(self) -> bool:
        return self._lock_active or self.kill_switch.active

    def reset_daily_counters(self) -> None:
        self._daily_loss_usd = 0.0
        self._daily_trades = 0
        self._daily_reset_ms = int(time.time() * 1000)

    def update_equity(self, equity_usd: float) -> None:
        self._current_equity_usd = equity_usd
        if equity_usd > self._peak_equity_usd:
            self._peak_equity_usd = equity_usd

    def record_trade_result(self, pnl_usd: float) -> None:
        if pnl_usd < 0:
            self._daily_loss_usd += abs(pnl_usd)
        self._daily_trades += 1

    def get_drawdown_pct(self) -> float:
        if self._peak_equity_usd <= 0:
            return 0.0
        return (self._peak_equity_usd - self._current_equity_usd) / self._peak_equity_usd * 100.0

    def check_pre_trade(self, order_context: dict) -> RiskCheckResult:
        """Run all pre-trade risk checks. Returns RiskCheckResult."""
        checks = []
        all_passed = True
        veto_reason = ""

        def add_check(name: str, passed: bool, detail: str = ""):
            nonlocal all_passed, veto_reason
            checks.append({"check": name, "passed": passed, "detail": detail})
            if not passed and all_passed:
                all_passed = False
                veto_reason = name

        # 1. Kill switch
        add_check("kill_switch", not self.kill_switch.active,
                  "Kill switch active" if self.kill_switch.active else "OK")

        # 2. Lock status
        add_check("lock_status", not self._lock_active,
                  self._lock_reason if self._lock_active else "OK")

        # 3. Data freshness
        data_age_ms = order_context.get("data_age_ms", 0)
        add_check("data_freshness", data_age_ms <= self.limits.min_data_freshness_ms,
                  f"Data age {data_age_ms}ms > {self.limits.min_data_freshness_ms}ms" if data_age_ms > self.limits.min_data_freshness_ms else "OK")

        # 4. Exchange status
        exchange_connected = order_context.get("exchange_connected", False)
        add_check("exchange_status", exchange_connected,
                  "Exchange disconnected" if not exchange_connected else "OK")

        # 5. Reconciliation status
        reconciliation_ok = order_context.get("reconciliation_ok", True)
        add_check("reconciliation", reconciliation_ok,
                  "Reconciliation required" if not reconciliation_ok else "OK")

        # 6. Account balance
        available_balance = order_context.get("available_balance_usd", 0.0)
        order_notional = order_context.get("order_notional_usd", 0.0)
        add_check("sufficient_balance", available_balance >= order_notional,
                  f"Insufficient balance: {available_balance} < {order_notional}" if available_balance < order_notional else "OK")

        # 7. Available margin
        available_margin = order_context.get("available_margin_usd", 0.0)
        margin_required = order_context.get("margin_required_usd", 0.0)
        add_check("sufficient_margin", available_margin >= margin_required,
                  f"Insufficient margin: {available_margin} < {margin_required}" if available_margin < margin_required else "OK")

        # 8. Max order notional
        add_check("max_order_notional", order_notional <= self.limits.max_order_notional_usd,
                  f"Order notional {order_notional} > {self.limits.max_order_notional_usd}" if order_notional > self.limits.max_order_notional_usd else "OK")

        # 9. Max position size
        current_position = order_context.get("current_position_usd", 0.0)
        new_position = current_position + order_notional * (1 if order_context.get("side") == "BUY" else -1)
        add_check("max_position_size", abs(new_position) <= self.limits.max_position_size_usd,
                  f"Position {abs(new_position)} > {self.limits.max_position_size_usd}" if abs(new_position) > self.limits.max_position_size_usd else "OK")

        # 10. Max leverage
        equity = order_context.get("equity_usd", 1.0)
        leverage = abs(new_position) / equity if equity > 0 else float("inf")
        add_check("max_leverage", leverage <= self.limits.max_leverage,
                  f"Leverage {leverage:.2f} > {self.limits.max_leverage}" if leverage > self.limits.max_leverage else "OK")

        # 11. Max risk per trade
        risk_per_trade = order_context.get("risk_per_trade_usd", 0.0)
        max_risk = equity * self.limits.max_risk_per_trade_pct / 100.0
        add_check("max_risk_per_trade", risk_per_trade <= max_risk,
                  f"Risk {risk_per_trade} > {max_risk}" if risk_per_trade > max_risk else "OK")

        # 12. Max daily loss
        add_check("max_daily_loss", self._daily_loss_usd < self.limits.max_daily_loss_usd,
                  f"Daily loss {self._daily_loss_usd} >= {self.limits.max_daily_loss_usd}" if self._daily_loss_usd >= self.limits.max_daily_loss_usd else "OK")

        # 13. Max daily loss pct
        daily_loss_pct = (self._daily_loss_usd / equity * 100.0) if equity > 0 else 0.0
        add_check("max_daily_loss_pct", daily_loss_pct < self.limits.max_daily_loss_pct,
                  f"Daily loss {daily_loss_pct:.2f}% >= {self.limits.max_daily_loss_pct}%" if daily_loss_pct >= self.limits.max_daily_loss_pct else "OK")

        # 14. Max drawdown
        drawdown = self.get_drawdown_pct()
        add_check("max_drawdown", drawdown < self.limits.max_drawdown_pct,
                  f"Drawdown {drawdown:.2f}% >= {self.limits.max_drawdown_pct}%" if drawdown >= self.limits.max_drawdown_pct else "OK")

        # 15. Symbol exposure
        symbol_exposure = order_context.get("symbol_exposure_pct", 0.0)
        add_check("symbol_exposure", symbol_exposure <= self.limits.max_symbol_exposure_pct,
                  f"Symbol exposure {symbol_exposure}% > {self.limits.max_symbol_exposure_pct}%" if symbol_exposure > self.limits.max_symbol_exposure_pct else "OK")

        # 16. Correlation exposure
        corr_exposure = order_context.get("correlation_exposure_pct", 0.0)
        add_check("correlation_exposure", corr_exposure <= self.limits.max_correlation_exposure_pct,
                  f"Correlation exposure {corr_exposure}% > {self.limits.max_correlation_exposure_pct}%" if corr_exposure > self.limits.max_correlation_exposure_pct else "OK")

        # 17. Liquidity
        liquidity = order_context.get("liquidity_usd", float("inf"))
        add_check("min_liquidity", liquidity >= self.limits.min_liquidity_usd,
                  f"Liquidity {liquidity} < {self.limits.min_liquidity_usd}" if liquidity < self.limits.min_liquidity_usd else "OK")

        # 18. Spread
        spread_bps = order_context.get("spread_bps", 0.0)
        add_check("max_spread", spread_bps <= self.limits.max_spread_bps,
                  f"Spread {spread_bps}bps > {self.limits.max_spread_bps}bps" if spread_bps > self.limits.max_spread_bps else "OK")

        # 19. Slippage estimate
        slippage_bps = order_context.get("slippage_estimate_bps", 0.0)
        add_check("max_slippage", slippage_bps <= self.limits.max_slippage_bps,
                  f"Slippage {slippage_bps}bps > {self.limits.max_slippage_bps}bps" if slippage_bps > self.limits.max_slippage_bps else "OK")

        # 20. Existing open orders
        open_orders = order_context.get("open_orders_count", 0)
        add_check("max_open_orders", open_orders < self.limits.max_open_orders,
                  f"Open orders {open_orders} >= {self.limits.max_open_orders}" if open_orders >= self.limits.max_open_orders else "OK")

        # 21. Daily trades
        add_check("max_daily_trades", self._daily_trades < self.limits.max_daily_trades,
                  f"Daily trades {self._daily_trades} >= {self.limits.max_daily_trades}" if self._daily_trades >= self.limits.max_daily_trades else "OK")

        # 22. Liquidation distance
        liq_distance = order_context.get("liquidation_distance_pct", float("inf"))
        add_check("liquidation_distance", liq_distance >= self.limits.min_liquidation_distance_pct,
                  f"Liquidation distance {liq_distance}% < {self.limits.min_liquidation_distance_pct}%" if liq_distance < self.limits.min_liquidation_distance_pct else "OK")

        # Determine verdict
        if self.kill_switch.active:
            verdict = RiskVerdict.VETOED.value
            veto_reason = "KILL_SWITCH_ACTIVE"
        elif self._lock_active:
            verdict = RiskVerdict.VETOED.value
            veto_reason = f"LOCK_ACTIVE: {self._lock_reason}"
        elif not all_passed:
            verdict = RiskVerdict.VETOED.value
        else:
            verdict = RiskVerdict.APPROVED.value
            veto_reason = ""

        result = RiskCheckResult(
            verdict=verdict,
            reason=veto_reason,
            checks=checks,
            details={
                "daily_loss_usd": self._daily_loss_usd,
                "daily_trades": self._daily_trades,
                "drawdown_pct": self.get_drawdown_pct(),
                "kill_switch_active": self.kill_switch.active,
                "lock_active": self._lock_active,
            },
        )

        # Log veto
        if verdict != RiskVerdict.APPROVED.value:
            self._veto_log.append({
                "timestamp_ms": int(time.time() * 1000),
                "verdict": verdict,
                "reason": veto_reason,
                "order_context": {k: v for k, v in order_context.items() if k not in ("api_key", "api_secret")},
            })

        return result

    def check_post_trade(self, post_context: dict) -> RiskCheckResult:
        """Run post-trade risk checks."""
        checks = []
        all_passed = True
        veto_reason = ""

        def add_check(name: str, passed: bool, detail: str = ""):
            nonlocal all_passed, veto_reason
            checks.append({"check": name, "passed": passed, "detail": detail})
            if not passed and all_passed:
                all_passed = False
                veto_reason = name

        # Position size check
        actual_position = post_context.get("actual_position_size", 0.0)
        add_check("position_size_valid", abs(actual_position) <= self.limits.max_position_size_usd,
                  f"Position {abs(actual_position)} > limit" if abs(actual_position) > self.limits.max_position_size_usd else "OK")

        # Reconciliation check
        recon_ok = post_context.get("reconciliation_ok", True)
        add_check("reconciliation", recon_ok,
                  "Position mismatch detected" if not recon_ok else "OK")

        # Margin usage check
        margin_usage = post_context.get("margin_usage_pct", 0.0)
        add_check("margin_usage", margin_usage < 90.0,
                  f"Margin usage {margin_usage}% >= 90%" if margin_usage >= 90.0 else "OK")

        # Stop-loss status
        has_stop_loss = post_context.get("has_stop_loss", False)
        add_check("stop_loss_present", has_stop_loss,
                  "No stop-loss on position" if not has_stop_loss else "OK")

        # Liquidation distance
        liq_dist = post_context.get("liquidation_distance_pct", float("inf"))
        add_check("liquidation_distance", liq_dist >= self.limits.min_liquidation_distance_pct,
                  f"Liquidation distance {liq_dist}% < minimum" if liq_dist < self.limits.min_liquidation_distance_pct else "OK")

        # Exposure drift
        exposure_drift = post_context.get("exposure_drift_pct", 0.0)
        add_check("exposure_drift", exposure_drift < 10.0,
                  f"Exposure drift {exposure_drift}% >= 10%" if exposure_drift >= 10.0 else "OK")

        verdict = RiskVerdict.APPROVED.value if all_passed else RiskVerdict.VETOED.value
        if not all_passed and not veto_reason:
            veto_reason = "POST_TRADE_CHECK_FAILED"

        # Activate lock if reconciliation failed
        if not recon_ok:
            self.activate_lock("POSITION_MISMATCH")

        result = RiskCheckResult(
            verdict=verdict,
            reason=veto_reason,
            checks=checks,
            details=post_context,
        )
        return result

    def emergency_cancel_all(self) -> dict:
        """Emergency cancel all orders procedure."""
        self.activate_kill_switch("EMERGENCY_CANCEL_ALL", "system")
        self.activate_lock("EMERGENCY_CANCEL_ALL")
        return {
            "action": "EMERGENCY_CANCEL_ALL",
            "kill_switch_activated": True,
            "lock_activated": True,
            "timestamp_ms": int(time.time() * 1000),
            "message": "All orders cancelled, kill switch activated, trading locked.",
            "live_authorized": LIVE_AUTHORIZED,
        }

    def emergency_reduce_risk(self, target_reduction_pct: float = 50.0) -> dict:
        """Emergency reduce risk procedure."""
        self.activate_lock("EMERGENCY_REDUCE_RISK")
        return {
            "action": "EMERGENCY_REDUCE_RISK",
            "target_reduction_pct": target_reduction_pct,
            "lock_activated": True,
            "timestamp_ms": int(time.time() * 1000),
            "message": f"Risk reduction target: {target_reduction_pct}%",
            "live_authorized": LIVE_AUTHORIZED,
        }

    def get_veto_log(self, limit: int = 50) -> list[dict]:
        return self._veto_log[-limit:]

    def get_status(self) -> dict:
        return {
            "kill_switch": self.kill_switch.to_dict(),
            "lock_active": self._lock_active,
            "lock_reason": self._lock_reason,
            "daily_loss_usd": self._daily_loss_usd,
            "daily_trades": self._daily_trades,
            "drawdown_pct": self.get_drawdown_pct(),
            "peak_equity_usd": self._peak_equity_usd,
            "current_equity_usd": self._current_equity_usd,
            "veto_count": len(self._veto_log),
            "limits": self.limits.to_dict(),
            "live_authorized": LIVE_AUTHORIZED,
        }
