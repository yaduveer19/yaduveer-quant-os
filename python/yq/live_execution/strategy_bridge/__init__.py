"""Strategy-to-Execution Bridge.

Connects validated strategies to the execution engine.

A strategy must pass:
1. Data-quality validation
2. Out-of-sample validation
3. Cost-adjusted expectancy validation
4. Execution simulation
5. Paper trading validation
6. Risk validation
7. Human review

Each strategy has: ID, version, approved symbols, approved timeframes, expected holding period,
entry/exit/SL/TP rules, risk budget, max exposure, max daily trades, min liquidity,
max acceptable spread, max slippage, supported market regimes.

Strategy registry with explicit promotion states.
No LLM-generated strategy may bypass validation.
No strategy promoted without validated positive expectancy.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from .. import LIVE_AUTHORIZED


class PromotionState(str, Enum):
    EXPERIMENTAL = "EXPERIMENTAL"
    RESEARCH_VALIDATED = "RESEARCH_VALIDATED"
    OOS_VALIDATED = "OOS_VALIDATED"
    PAPER_CANDIDATE = "PAPER_CANDIDATE"
    PAPER_VALIDATED = "PAPER_VALIDATED"
    TESTNET_CANDIDATE = "TESTNET_CANDIDATE"
    LIVE_READINESS_REVIEW = "LIVE_READINESS_REVIEW"
    REJECTED = "REJECTED"


VALID_PROMOTIONS: dict[str, set[str]] = {
    PromotionState.EXPERIMENTAL.value: {PromotionState.RESEARCH_VALIDATED.value, PromotionState.REJECTED.value},
    PromotionState.RESEARCH_VALIDATED.value: {PromotionState.OOS_VALIDATED.value, PromotionState.REJECTED.value},
    PromotionState.OOS_VALIDATED.value: {PromotionState.PAPER_CANDIDATE.value, PromotionState.REJECTED.value},
    PromotionState.PAPER_CANDIDATE.value: {PromotionState.PAPER_VALIDATED.value, PromotionState.REJECTED.value},
    PromotionState.PAPER_VALIDATED.value: {PromotionState.TESTNET_CANDIDATE.value, PromotionState.REJECTED.value},
    PromotionState.TESTNET_CANDIDATE.value: {PromotionState.LIVE_READINESS_REVIEW.value, PromotionState.REJECTED.value},
    PromotionState.LIVE_READINESS_REVIEW.value: {PromotionState.REJECTED.value},
    PromotionState.REJECTED.value: set(),
}


@dataclass
class StrategySpec:
    """Full specification for a strategy."""
    strategy_id: str
    version: str = "1.0.0"
    name: str = ""
    description: str = ""
    approved_symbols: list[str] = field(default_factory=list)
    approved_timeframes: list[str] = field(default_factory=list)
    expected_holding_period_bars: int = 1
    entry_rules: str = ""
    exit_rules: str = ""
    stop_loss_rules: str = ""
    take_profit_rules: str = ""
    risk_budget_pct: float = 1.0
    max_exposure_pct: float = 10.0
    max_daily_trades: int = 10
    min_liquidity_usd: float = 10000.0
    max_spread_bps: float = 30.0
    max_slippage_bps: float = 20.0
    supported_regimes: list[str] = field(default_factory=list)
    promotion_state: str = PromotionState.EXPERIMENTAL.value
    validated_positive_expectancy: bool = False
    data_quality_passed: bool = False
    oos_passed: bool = False
    cost_adjusted_expectancy_passed: bool = False
    execution_sim_passed: bool = False
    paper_trading_passed: bool = False
    risk_validation_passed: bool = False
    human_review_passed: bool = False
    created_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    updated_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    def to_dict(self) -> dict:
        return {
            "strategy_id": self.strategy_id,
            "version": self.version,
            "name": self.name,
            "description": self.description,
            "approved_symbols": self.approved_symbols,
            "approved_timeframes": self.approved_timeframes,
            "expected_holding_period_bars": self.expected_holding_period_bars,
            "entry_rules": self.entry_rules,
            "exit_rules": self.exit_rules,
            "stop_loss_rules": self.stop_loss_rules,
            "take_profit_rules": self.take_profit_rules,
            "risk_budget_pct": self.risk_budget_pct,
            "max_exposure_pct": self.max_exposure_pct,
            "max_daily_trades": self.max_daily_trades,
            "min_liquidity_usd": self.min_liquidity_usd,
            "max_spread_bps": self.max_spread_bps,
            "max_slippage_bps": self.max_slippage_bps,
            "supported_regimes": self.supported_regimes,
            "promotion_state": self.promotion_state,
            "validated_positive_expectancy": self.validated_positive_expectancy,
            "data_quality_passed": self.data_quality_passed,
            "oos_passed": self.oos_passed,
            "cost_adjusted_expectancy_passed": self.cost_adjusted_expectancy_passed,
            "execution_sim_passed": self.execution_sim_passed,
            "paper_trading_passed": self.paper_trading_passed,
            "risk_validation_passed": self.risk_validation_passed,
            "human_review_passed": self.human_review_passed,
            "created_ms": self.created_ms,
            "updated_ms": self.updated_ms,
            "live_authorized": LIVE_AUTHORIZED,
        }

    def all_validations_passed(self) -> bool:
        return (self.data_quality_passed and self.oos_passed and
                self.cost_adjusted_expectancy_passed and self.execution_sim_passed and
                self.paper_trading_passed and self.risk_validation_passed and
                self.human_review_passed and self.validated_positive_expectancy)

    def get_missing_validations(self) -> list[str]:
        missing = []
        if not self.data_quality_passed:
            missing.append("data_quality")
        if not self.oos_passed:
            missing.append("out_of_sample")
        if not self.cost_adjusted_expectancy_passed:
            missing.append("cost_adjusted_expectancy")
        if not self.execution_sim_passed:
            missing.append("execution_simulation")
        if not self.paper_trading_passed:
            missing.append("paper_trading")
        if not self.risk_validation_passed:
            missing.append("risk_validation")
        if not self.human_review_passed:
            missing.append("human_review")
        if not self.validated_positive_expectancy:
            missing.append("positive_expectancy")
        return missing


@dataclass
class PromotionResult:
    ok: bool
    reason: str = ""
    from_state: str = ""
    to_state: str = ""

    def to_dict(self) -> dict:
        return {"ok": self.ok, "reason": self.reason, "from_state": self.from_state, "to_state": self.to_state}


class StrategyRegistry:
    """Registry for strategies with promotion gating."""

    def __init__(self):
        self._strategies: dict[str, StrategySpec] = {}
        self._promotion_history: list[dict] = []

    def register(self, spec: StrategySpec) -> bool:
        if spec.strategy_id in self._strategies:
            return False
        self._strategies[spec.strategy_id] = spec
        return True

    def get(self, strategy_id: str) -> Optional[StrategySpec]:
        return self._strategies.get(strategy_id)

    def update_validation(self, strategy_id: str, validation: str, passed: bool) -> bool:
        spec = self._strategies.get(strategy_id)
        if spec is None:
            return False
        valid_fields = {
            "data_quality": "data_quality_passed",
            "oos": "oos_passed",
            "cost_adjusted_expectancy": "cost_adjusted_expectancy_passed",
            "execution_sim": "execution_sim_passed",
            "paper_trading": "paper_trading_passed",
            "risk_validation": "risk_validation_passed",
            "human_review": "human_review_passed",
            "positive_expectancy": "validated_positive_expectancy",
        }
        field_name = valid_fields.get(validation)
        if field_name is None:
            return False
        setattr(spec, field_name, passed)
        spec.updated_ms = int(time.time() * 1000)
        return True

    def can_promote(self, strategy_id: str, to_state: str) -> tuple[bool, str]:
        spec = self._strategies.get(strategy_id)
        if spec is None:
            return False, "STRATEGY_NOT_FOUND"
        if to_state not in PromotionState.__members__.values() and to_state not in [s.value for s in PromotionState]:
            return False, "INVALID_STATE"

        current = spec.promotion_state
        if to_state not in VALID_PROMOTIONS.get(current, set()):
            return False, f"INVALID_TRANSITION ({current} -> {to_state})"

        # Gating checks for specific promotions
        if to_state == PromotionState.RESEARCH_VALIDATED.value:
            if not spec.data_quality_passed:
                return False, "DATA_QUALITY_NOT_PASSED"
        if to_state == PromotionState.OOS_VALIDATED.value:
            if not spec.oos_passed:
                return False, "OOS_NOT_PASSED"
        if to_state == PromotionState.PAPER_CANDIDATE.value:
            if not spec.cost_adjusted_expectancy_passed:
                return False, "COST_ADJUSTED_EXPECTANCY_NOT_PASSED"
        if to_state == PromotionState.PAPER_VALIDATED.value:
            if not spec.paper_trading_passed:
                return False, "PAPER_TRADING_NOT_PASSED"
        if to_state == PromotionState.TESTNET_CANDIDATE.value:
            if not spec.execution_sim_passed or not spec.risk_validation_passed:
                return False, "EXECUTION_SIM_OR_RISK_NOT_PASSED"
        if to_state == PromotionState.LIVE_READINESS_REVIEW.value:
            if not spec.all_validations_passed():
                return False, f"MISSING_VALIDATIONS: {spec.get_missing_validations()}"

        # Never promote without validated positive expectancy (except to REJECTED)
        if to_state != PromotionState.REJECTED.value and not spec.validated_positive_expectancy:
            if to_state in (PromotionState.PAPER_CANDIDATE.value, PromotionState.PAPER_VALIDATED.value,
                           PromotionState.TESTNET_CANDIDATE.value, PromotionState.LIVE_READINESS_REVIEW.value):
                return False, "NO_VALIDATED_POSITIVE_EDGE"

        return True, "OK"

    def promote(self, strategy_id: str, to_state: str, reason: str) -> PromotionResult:
        spec = self._strategies.get(strategy_id)
        if spec is None:
            return PromotionResult(ok=False, reason="STRATEGY_NOT_FOUND")

        can, reason_msg = self.can_promote(strategy_id, to_state)
        if not can:
            return PromotionResult(ok=False, reason=reason_msg, from_state=spec.promotion_state, to_state=to_state)

        old_state = spec.promotion_state
        spec.promotion_state = to_state
        spec.updated_ms = int(time.time() * 1000)

        self._promotion_history.append({
            "strategy_id": strategy_id,
            "from_state": old_state,
            "to_state": to_state,
            "reason": reason,
            "timestamp_ms": int(time.time() * 1000),
        })

        return PromotionResult(ok=True, reason="OK", from_state=old_state, to_state=to_state)

    def reject(self, strategy_id: str, reason: str) -> PromotionResult:
        return self.promote(strategy_id, PromotionState.REJECTED.value, reason)

    def get_strategies_by_state(self, state: str) -> list[StrategySpec]:
        return [s for s in self._strategies.values() if s.promotion_state == state]

    def get_all_strategies(self) -> list[StrategySpec]:
        return list(self._strategies.values())

    def get_promotion_history(self, strategy_id: Optional[str] = None) -> list[dict]:
        if strategy_id:
            return [h for h in self._promotion_history if h["strategy_id"] == strategy_id]
        return list(self._promotion_history)

    def get_summary(self) -> dict:
        by_state = {}
        for s in self._strategies.values():
            by_state[s.promotion_state] = by_state.get(s.promotion_state, 0) + 1
        return {
            "total_strategies": len(self._strategies),
            "by_state": by_state,
            "total_promotions": len(self._promotion_history),
            "live_authorized": LIVE_AUTHORIZED,
        }

    def get_execution_ready_strategies(self) -> list[StrategySpec]:
        """Return strategies that are ready for testnet/live-readiness review."""
        return [s for s in self._strategies.values()
                if s.promotion_state in (PromotionState.TESTNET_CANDIDATE.value, PromotionState.LIVE_READINESS_REVIEW.value)
                and s.all_validations_passed()]
