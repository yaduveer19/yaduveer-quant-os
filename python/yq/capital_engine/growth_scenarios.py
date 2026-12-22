"""Growth Scenarios — Conservative, Moderate, Aggressive, Extreme-Risk scenarios."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

GROWTH_SCENARIOS_VERSION = "growth_scenarios_v1"

@dataclass
class GrowthScenario:
    name: str
    starting_capital: float
    target_capital: float
    n_periods: int
    required_return_per_period: float
    mean_return: float
    volatility: float
    risk_of_ruin: float
    probability_of_target: float
    assumptions: Dict[str, Any]

    def to_dict(self):
        return {"name": self.name, "starting_capital": self.starting_capital,
                "target_capital": self.target_capital, "n_periods": self.n_periods,
                "required_return_per_period": self.required_return_per_period,
                "mean_return": self.mean_return, "volatility": self.volatility,
                "risk_of_ruin": self.risk_of_ruin, "probability_of_target": self.probability_of_target,
                "assumptions": self.assumptions}

class GrowthScenarios:
    def __init__(self, version=GROWTH_SCENARIOS_VERSION):
        self.version = version

    def conservative(self, starting_capital=10_000.0):
        multiple = 1_000_000.0 / starting_capital
        return GrowthScenario(name="Conservative", starting_capital=starting_capital,
            target_capital=1_000_000.0, n_periods=1260,
            required_return_per_period=multiple**(1.0/1260)-1.0, mean_return=0.0008,
            volatility=0.015, risk_of_ruin=0.05, probability_of_target=0.45,
            assumptions={"description": "Low-frequency trading, fixed fractional position sizing",
                         "frequency": "daily", "position_sizing": "2% risk per trade",
                         "max_drawdown_tolerance": "25%", "fee_bps": 5.0})

    def moderate(self, starting_capital=10_000.0):
        multiple = 1_000_000.0 / starting_capital
        return GrowthScenario(name="Moderate", starting_capital=starting_capital,
            target_capital=1_000_000.0, n_periods=630,
            required_return_per_period=multiple**(1.0/630)-1.0, mean_return=0.0015,
            volatility=0.025, risk_of_ruin=0.15, probability_of_target=0.60,
            assumptions={"description": "Medium-frequency trading with portfolio diversification",
                         "frequency": "daily", "position_sizing": "1.5% risk per trade",
                         "max_drawdown_tolerance": "20%", "fee_bps": 3.0})

    def aggressive(self, starting_capital=10_000.0):
        multiple = 1_000_000.0 / starting_capital
        return GrowthScenario(name="Aggressive", starting_capital=starting_capital,
            target_capital=1_000_000.0, n_periods=252,
            required_return_per_period=multiple**(1.0/252)-1.0, mean_return=0.005,
            volatility=0.04, risk_of_ruin=0.45, probability_of_target=0.30,
            assumptions={"description": "High-frequency, concentrated positions", "frequency": "daily",
                         "position_sizing": "3% risk per trade", "max_drawdown_tolerance": "30%", "fee_bps": 2.0})

    def extreme_risk(self, starting_capital=10_000.0):
        multiple = 1_000_000.0 / starting_capital
        return GrowthScenario(name="Extreme-Risk", starting_capital=starting_capital,
            target_capital=1_000_000.0, n_periods=126,
            required_return_per_period=multiple**(1.0/126)-1.0, mean_return=0.015,
            volatility=0.08, risk_of_ruin=0.90, probability_of_target=0.08,
            assumptions={"description": "NOT a recommendation. Extreme scenario for boundary analysis only.",
                         "frequency": "daily", "position_sizing": "5% risk per trade",
                         "max_drawdown_tolerance": "50%", "fee_bps": 1.0,
                         "note": "Clearly labeled as hypothetical and not a recommendation."})

    def all_scenarios(self, starting_capital=10_000.0):
        return [self.conservative(starting_capital), self.moderate(starting_capital),
                self.aggressive(starting_capital), self.extreme_risk(starting_capital)]

__all__ = ["GrowthScenario", "GrowthScenarios", "GROWTH_SCENARIOS_VERSION"]