"""Capital Objective — Models the path from starting equity to USD $1,000,000."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

CAPITAL_OBJECTIVE_VERSION = "capital_objective_v1"
TARGET_EQUITY = 1_000_000.0

@dataclass
class CapitalObjective:
    starting_capital: float
    target_capital: float = TARGET_EQUITY
    n_periods: int = 252
    period_type: str = "daily"

    def required_growth_per_period(self):
        if self.starting_capital <= 0 or self.target_capital <= 0 or self.n_periods <= 0:
            return 0.0
        multiple = self.target_capital / self.starting_capital
        return multiple ** (1.0 / self.n_periods) - 1.0

    def required_daily_growth(self):
        return self.required_growth_per_period()

    def required_weekly_growth(self):
        return (1 + self.required_growth_per_period()) ** 5 - 1

    def required_monthly_growth(self):
        return (1 + self.required_growth_per_period()) ** 21 - 1

    def required_per_trade_growth(self):
        return self.required_growth_per_period()

    def to_dict(self):
        return {"starting_capital": self.starting_capital, "target_capital": self.target_capital,
                "n_periods": self.n_periods, "period_type": self.period_type,
                "required_growth_per_period": self.required_growth_per_period(),
                "required_daily_growth": self.required_daily_growth(),
                "required_weekly_growth": self.required_weekly_growth(),
                "required_monthly_growth": self.required_monthly_growth(),
                "required_per_trade_growth": self.required_per_trade_growth()}

def compute_required_growth(starting_capital, target_capital, n_periods):
    obj = CapitalObjective(starting_capital=starting_capital, target_capital=target_capital, n_periods=n_periods)
    return {"ok": True, "starting_capital": starting_capital, "target_capital": target_capital,
            "n_periods": n_periods, "multiple": target_capital / starting_capital if starting_capital > 0 else float("inf"),
            "required_growth_per_period": obj.required_growth_per_period(),
            "required_daily_growth": obj.required_daily_growth(),
            "required_weekly_growth": obj.required_weekly_growth(),
            "required_monthly_growth": obj.required_monthly_growth(),
            "required_per_trade_growth": obj.required_per_trade_growth()}

__all__ = ["CapitalObjective", "compute_required_growth", "CAPITAL_OBJECTIVE_VERSION", "TARGET_EQUITY"]