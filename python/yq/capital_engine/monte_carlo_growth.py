"""Monte Carlo Growth — Simulates capital growth distributions."""

from __future__ import annotations

import math, random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

MONTE_CARLO_GROWTH_VERSION = "monte_carlo_growth_v1"

@dataclass
class MonteCarloResult:
    n_simulations: int
    n_periods: int
    mean_final: float
    median_final: float
    p05_final: float
    p95_final: float
    p_ruin: float
    p_target: float
    mean_max_drawdown: float
    p95_max_drawdown: float
    mean_time_to_target: Optional[float]

    def to_dict(self):
        return {"n_simulations": self.n_simulations, "n_periods": self.n_periods,
                "mean_final": self.mean_final, "median_final": self.median_final,
                "p05_final": self.p05_final, "p95_final": self.p95_final,
                "p_ruin": self.p_ruin, "p_target": self.p_target,
                "mean_max_drawdown": self.mean_max_drawdown, "p95_max_drawdown": self.p95_max_drawdown,
                "mean_time_to_target": self.mean_time_to_target}

class MonteCarloGrowthEngine:
    def __init__(self, version=MONTE_CARLO_GROWTH_VERSION):
        self.version = version

    def simulate(self, starting_capital, target_capital, n_periods, mean_return, volatility,
                 cost_per_period=0.0, ruin_threshold=0.01, n_simulations=1000, seed=42,
                 fat_tail=True, volatility_clustering=True):
        rng = random.Random(seed)
        finals, ruins, hits, max_dds, times_to_target = [], 0, 0, [], []
        for _ in range(n_simulations):
            eq, peak, mdd, hit_target, vol = starting_capital, starting_capital, 0.0, False, volatility
            for t in range(n_periods):
                if volatility_clustering:
                    vol = 0.9 * vol + 0.1 * volatility * (1 + rng.gauss(0, 0.3))
                    vol = max(vol, 0.001)
                z = rng.gauss(0, 1)
                if fat_tail and rng.random() < 0.05:
                    z *= 3.0
                ret = mean_return + vol * z - cost_per_period
                eq *= (1 + ret)
                peak = max(peak, eq)
                if peak > 0:
                    mdd = max(mdd, (peak - eq) / peak)
                if eq < starting_capital * ruin_threshold:
                    break
                if eq >= target_capital and not hit_target:
                    hit_target = True
                    times_to_target.append(t + 1)
            finals.append(eq)
            max_dds.append(mdd)
            if eq < starting_capital * ruin_threshold:
                ruins += 1
            if hit_target:
                hits += 1
        finals.sort()
        max_dds.sort()
        return MonteCarloResult(n_simulations=n_simulations, n_periods=n_periods,
            mean_final=sum(finals)/len(finals), median_final=finals[n_simulations//2],
            p05_final=finals[int(0.05*n_simulations)], p95_final=finals[int(0.95*n_simulations)],
            p_ruin=ruins/n_simulations, p_target=hits/n_simulations,
            mean_max_drawdown=sum(max_dds)/len(max_dds), p95_max_drawdown=max_dds[int(0.95*n_simulations)],
            mean_time_to_target=sum(times_to_target)/len(times_to_target) if times_to_target else None)

__all__ = ["MonteCarloGrowthEngine", "MonteCarloResult", "MONTE_CARLO_GROWTH_VERSION"]