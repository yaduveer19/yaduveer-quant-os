"""Risk-Constrained Optimizer — Maximizes target probability subject to constraints.

Compares different risk budgets without automatically selecting the most aggressive one.
Shows trade-off between target probability and survival probability.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

RISK_CONSTRAINED_OPTIMIZER_VERSION = "risk_constrained_optimizer_v1"

@dataclass
class OptimizationResult:
    risk_budget: float  # risk per trade as fraction of equity
    target_probability: float
    survival_probability: float
    expected_max_drawdown: float
    risk_of_ruin: float
    expected_final_capital: float
    constraint_violations: List[str]
    feasible: bool

    def to_dict(self):
        return {"risk_budget": self.risk_budget, "target_probability": self.target_probability,
                "survival_probability": self.survival_probability, "expected_max_drawdown": self.expected_max_drawdown,
                "risk_of_ruin": self.risk_of_ruin, "expected_final_capital": self.expected_final_capital,
                "constraint_violations": self.constraint_violations, "feasible": self.feasible}

class RiskConstrainedOptimizer:
    def __init__(self, version=RISK_CONSTRAINED_OPTIMIZER_VERSION):
        self.version = version

    def optimize(self, starting_capital, target_capital, horizon_days, mean_return, volatility,
                max_drawdown_pct=25.0, max_ror=0.10, max_position_pct=0.10,
                risk_budgets=None, n_simulations=5000, seed=42):
        """Optimize over risk budgets, reporting trade-offs."""
        if risk_budgets is None:
            risk_budgets = [0.005, 0.01, 0.015, 0.02, 0.03, 0.05, 0.075, 0.10]

        results = []
        for rb in risk_budgets:
            sim = self._simulate_budget(starting_capital, target_capital, horizon_days,
                                       mean_return, volatility, rb, max_drawdown_pct,
                                       n_simulations, seed)
            violations = []
            if sim["max_dd"] > max_drawdown_pct / 100.0:
                violations.append(f"drawdown_exceeds_{max_drawdown_pct}pct")
            if sim["ror"] > max_ror:
                violations.append(f"ror_exceeds_{max_ror}")
            if rb > max_position_pct:
                violations.append(f"position_exceeds_{max_position_pct}")
            feasible = len(violations) == 0
            results.append(OptimizationResult(
                risk_budget=rb, target_probability=sim["p_target"],
                survival_probability=1.0 - sim["ror"], expected_max_drawdown=sim["max_dd"],
                risk_of_ruin=sim["ror"], expected_final_capital=sim["mean_final"],
                constraint_violations=violations, feasible=feasible))

        # Sort by target probability descending
        results.sort(key=lambda r: r.target_probability, reverse=True)
        feasible_results = [r for r in results if r.feasible]
        return {
            "all_results": [r.to_dict() for r in results],
            "feasible_results": [r.to_dict() for r in feasible_results],
            "best_feasible": feasible_results[0].to_dict() if feasible_results else None,
            "tradeoff_summary": {
                "highest_target_prob": max(r.target_probability for r in results),
                "lowest_ror": min(r.risk_of_ruin for r in results),
                "best_survival": max(r.survival_probability for r in results),
            },
        }

    def _simulate_budget(self, starting_capital, target_capital, horizon_days,
                         mean_return, volatility, risk_budget, max_dd_pct,
                         n_simulations, seed):
        rng = random.Random(seed + int(risk_budget * 10000))
        finals, ruins, hits, max_dds = [], 0, 0, []
        for _ in range(n_simulations):
            eq, peak, mdd = starting_capital, starting_capital, 0.0
            for day in range(horizon_days):
                for trade in range(5):
                    z = rng.gauss(0, 1)
                    if rng.random() < 0.05:
                        z *= 3.0
                    ret = mean_return + volatility * z
                    # Scale return by risk budget
                    scaled_ret = ret * risk_budget / 0.01
                    eq *= (1 + scaled_ret)
                    peak = max(peak, eq)
                    if peak > 0:
                        mdd = max(mdd, (peak - eq) / peak)
                    if eq < starting_capital * 0.01:
                        break
                if eq < starting_capital * 0.01:
                    break
            finals.append(eq)
            max_dds.append(mdd)
            if eq < starting_capital * 0.01:
                ruins += 1
            if eq >= target_capital:
                hits += 1
        n = n_simulations
        return {
            "p_target": hits / n, "ror": ruins / n,
            "max_dd": sum(max_dds) / len(max_dds),
            "mean_final": sum(finals) / len(finals),
        }

__all__ = ["RiskConstrainedOptimizer", "OptimizationResult", "RISK_CONSTRAINED_OPTIMIZER_VERSION"]