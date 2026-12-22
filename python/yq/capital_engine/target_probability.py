"""Target Probability — Calculates probability of reaching capital target."""

from __future__ import annotations

import math, random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

TARGET_PROBABILITY_VERSION = "target_probability_v1"

@dataclass
class TargetProbabilityResult:
    starting_capital: float
    target_capital: float
    n_periods: int
    probability_of_target: float
    probability_of_ruin: float
    probability_of_falling_below_start: float
    expected_final_capital: float
    median_final_capital: float
    p05_final_capital: float
    p95_final_capital: float
    expected_time_to_target: Optional[float]

    def to_dict(self):
        return {"starting_capital": self.starting_capital, "target_capital": self.target_capital,
                "n_periods": self.n_periods, "probability_of_target": self.probability_of_target,
                "probability_of_ruin": self.probability_of_ruin,
                "probability_of_falling_below_start": self.probability_of_falling_below_start,
                "expected_final_capital": self.expected_final_capital,
                "median_final_capital": self.median_final_capital, "p05_final_capital": self.p05_final_capital,
                "p95_final_capital": self.p95_final_capital, "expected_time_to_target": self.expected_time_to_target}

class TargetProbabilityEngine:
    def __init__(self, version=TARGET_PROBABILITY_VERSION):
        self.version = version

    def calculate(self, starting_capital, target_capital, n_periods, mean_return, volatility,
                  ruin_threshold=0.01, seed=42, n_simulations=1000):
        rng = random.Random(seed)
        finals, hits, ruins, below_start, times_to_target = [], 0, 0, 0, []
        for _ in range(n_simulations):
            eq = starting_capital
            hit_target = False
            for t in range(n_periods):
                shock = rng.gauss(0, volatility)
                eq *= (1 + mean_return + shock)
                if eq <= starting_capital * ruin_threshold:
                    break
                if eq >= target_capital and not hit_target:
                    hit_target = True
                    times_to_target.append(t + 1)
            finals.append(eq)
            if hit_target:
                hits += 1
            if eq < starting_capital * ruin_threshold:
                ruins += 1
            if eq < starting_capital:
                below_start += 1
        finals.sort()
        time_to_target = sum(times_to_target) / len(times_to_target) if times_to_target else None
        return TargetProbabilityResult(starting_capital=starting_capital, target_capital=target_capital,
            n_periods=n_periods, probability_of_target=hits/n_simulations, probability_of_ruin=ruins/n_simulations,
            probability_of_falling_below_start=below_start/n_simulations, expected_final_capital=sum(finals)/len(finals),
            median_final_capital=finals[n_simulations//2], p05_final_capital=finals[int(0.05*n_simulations)],
            p95_final_capital=finals[int(0.95*n_simulations)], expected_time_to_target=time_to_target)

__all__ = ["TargetProbabilityEngine", "TargetProbabilityResult", "TARGET_PROBABILITY_VERSION"]