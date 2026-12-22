"""Compounding Engine — Models capital compounding under various conditions."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

COMPOUNDING_ENGINE_VERSION = "compounding_engine_v1"

@dataclass
class CompoundingResult:
    periods: int
    starting_capital: float
    growth_rate_per_period: float
    final_capital: float
    total_return: float
    annualized_return: float
    compounding_frequency: str

    def to_dict(self):
        return {"periods": self.periods, "starting_capital": self.starting_capital,
                "growth_rate_per_period": self.growth_rate_per_period, "final_capital": self.final_capital,
                "total_return": self.total_return, "annualized_return": self.annualized_return,
                "compounding_frequency": self.compounding_frequency}

class CompoundingEngine:
    def __init__(self, version=COMPOUNDING_ENGINE_VERSION):
        self.version = version

    def compound(self, starting_capital, growth_rate, periods, frequency="period"):
        final = starting_capital * (1 + growth_rate) ** periods
        total_return = final / starting_capital - 1.0
        return CompoundingResult(periods=periods, starting_capital=starting_capital,
                                 growth_rate_per_period=growth_rate, final_capital=final,
                                 total_return=total_return, annualized_return=total_return,
                                 compounding_frequency=frequency)

    def compound_with_costs(self, starting_capital, growth_rate, periods, cost_per_period=0.0):
        return self.compound(starting_capital, growth_rate - cost_per_period, periods)

    def compound_with_volatility(
        self, starting_capital: float, mean_growth: float,
        volatility: float, periods: int, seed: int = 42
    ) -> CompoundingResult:
        """Compound with stochastic volatility (simplified)."""
        import random
        rng = random.Random(seed)
        equity = starting_capital
        for _ in range(periods):
            shock = rng.gauss(0, volatility)
            equity *= (1 + mean_growth + shock)
            equity = max(equity, 0)
        final = equity
        total_return = final / starting_capital - 1.0
        return CompoundingResult(
            periods=periods,
            starting_capital=starting_capital,
            growth_rate_per_period=mean_growth,
            final_capital=final,
            total_return=total_return,
            annualized_return=total_return,
            compounding_frequency="stochastic",
        )

    def sensitivity_to_costs(self, starting_capital, growth_rate, periods, cost_range):
        results = []
        for cost in cost_range:
            net_growth = growth_rate - cost
            final = starting_capital * (1 + net_growth) ** periods
            results.append({"cost_per_period": cost, "net_growth": net_growth,
                            "final_capital": final, "total_return": final / starting_capital - 1.0})
        return results

__all__ = ["CompoundingEngine", "CompoundingResult", "COMPOUNDING_ENGINE_VERSION"]