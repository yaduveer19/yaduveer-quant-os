"""Extreme Horizon Capital Engine — 5-Day and 10-Day $1,000,000 Target Simulation.

This module models the mathematical requirements for reaching a $1,000,000 target
within 5 or 10 trading days. This is an EXTREME mathematical objective, NOT an
assumed achievable or guaranteed trading outcome.

All calculations are deterministic and auditable.
No fabricated performance, win rates, or expected returns.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

EXTREME_HORIZON_VERSION = "extreme_horizon_v1"

@dataclass
class ExtremeHorizonResult:
    starting_capital: float
    target_capital: float
    horizon_days: int
    horizon_type: str  # "trading" | "calendar"
    required_growth_multiple: float
    required_daily_compound_return: float
    required_hourly_compound_return: Optional[float]
    required_per_trade_return: float
    required_net_return_after_costs: float
    max_tolerable_drawdown: float
    probability_of_target: float
    probability_of_ruin: float
    probability_of_missing_target: float
    median_ending_capital: float
    p05_ending_capital: float
    p95_ending_capital: float
    worst_case_capital: float
    stress_case_capital: float
    mean_max_drawdown: float
    p95_max_drawdown: float
    n_simulations: int
    random_seed: int
    model_type: str  # "simplified" | "heavy_tailed" | "vol_clustered_regime"
    assumptions: Dict[str, Any]

    def to_dict(self):
        return {"starting_capital": self.starting_capital, "target_capital": self.target_capital,
                "horizon_days": self.horizon_days, "horizon_type": self.horizon_type,
                "required_growth_multiple": self.required_growth_multiple,
                "required_daily_compound_return": self.required_daily_compound_return,
                "required_hourly_compound_return": self.required_hourly_compound_return,
                "required_per_trade_return": self.required_per_trade_return,
                "required_net_return_after_costs": self.required_net_return_after_costs,
                "max_tolerable_drawdown": self.max_tolerable_drawdown,
                "probability_of_target": self.probability_of_target,
                "probability_of_ruin": self.probability_of_ruin,
                "probability_of_missing_target": self.probability_of_missing_target,
                "median_ending_capital": self.median_ending_capital,
                "p05_ending_capital": self.p05_ending_capital,
                "p95_ending_capital": self.p95_ending_capital,
                "worst_case_capital": self.worst_case_capital,
                "stress_case_capital": self.stress_case_capital,
                "mean_max_drawdown": self.mean_max_drawdown,
                "p95_max_drawdown": self.p95_max_drawdown,
                "n_simulations": self.n_simulations, "random_seed": self.random_seed,
                "model_type": self.model_type, "assumptions": self.assumptions}


class ExtremeHorizonEngine:
    """Models extreme-horizon capital growth for 5-day and 10-day targets."""

    def __init__(self, version=EXTREME_HORIZON_VERSION):
        self.version = version

    def required_growth_multiple(self, starting_capital, target_capital):
        """Required total growth multiple: T/C."""
        if starting_capital <= 0:
            return float("inf")
        return target_capital / starting_capital

    def required_daily_compound_return(self, starting_capital, target_capital, horizon_days):
        """Required daily compound return: (T/C)^(1/N) - 1."""
        if starting_capital <= 0 or horizon_days <= 0:
            return 0.0
        multiple = target_capital / starting_capital
        return multiple ** (1.0 / horizon_days) - 1.0

    def required_hourly_compound_return(self, starting_capital, target_capital, horizon_days,
                                        trading_hours_per_day=6.5):
        """Required hourly compound return under continuous trading assumption."""
        total_hours = horizon_days * trading_hours_per_day
        if starting_capital <= 0 or total_hours <= 0:
            return 0.0
        multiple = target_capital / starting_capital
        return multiple ** (1.0 / total_hours) - 1.0

    def required_per_trade_return(self, starting_capital, target_capital, n_trades):
        """Required per-trade return for N equally compounded trades."""
        if starting_capital <= 0 or n_trades <= 0:
            return 0.0
        multiple = target_capital / starting_capital
        return multiple ** (1.0 / n_trades) - 1.0

    def required_net_return_after_costs(self, gross_return, cost_per_period_bps):
        """Required net return after estimated costs."""
        cost_pct = cost_per_period_bps / 10_000.0
        return gross_return - cost_pct

    def max_tolerable_drawdown(self, starting_capital, max_dd_pct=25.0):
        """Maximum tolerable drawdown in capital terms."""
        return starting_capital * max_dd_pct / 100.0

    def simulate_simplified(self, starting_capital, target_capital, horizon_days,
                            mean_return, volatility, cost_per_period_bps=5.0,
                            n_simulations=10000, seed=42, n_trades_per_day=10):
        """Model A: Simplified independent-return model (Gaussian returns)."""
        rng = random.Random(seed)
        cost_pct = cost_per_period_bps / 10_000.0
        finals, ruins, hits, max_dds = [], 0, 0, []
        times_to_target = []
        loss_25, loss_50, loss_75 = 0, 0, 0

        for _ in range(n_simulations):
            eq, peak, mdd = starting_capital, starting_capital, 0.0
            hit_target = False
            for day in range(horizon_days):
                for trade in range(n_trades_per_day):
                    ret = rng.gauss(mean_return, volatility) - cost_pct
                    eq *= (1 + ret)
                    peak = max(peak, eq)
                    if peak > 0:
                        mdd = max(mdd, (peak - eq) / peak)
                    if eq < starting_capital * 0.01:
                        break
                    if eq >= target_capital and not hit_target:
                        hit_target = True
                        times_to_target.append(day * n_trades_per_day + trade + 1)
                if eq < starting_capital * 0.01:
                    break
            finals.append(eq)
            max_dds.append(mdd)
            if eq < starting_capital * 0.01:
                ruins += 1
            if hit_target:
                hits += 1
            if eq < starting_capital * 0.75:
                loss_25 += 1
            if eq < starting_capital * 0.50:
                loss_50 += 1
            if eq < starting_capital * 0.25:
                loss_75 += 1

        finals.sort()
        max_dds.sort()
        n = n_simulations
        return {
            "model_type": "simplified",
            "n_simulations": n_simulations, "random_seed": seed,
            "probability_of_target": hits / n,
            "probability_of_ruin": ruins / n,
            "probability_of_missing_target": 1 - hits / n,
            "median_ending_capital": finals[n // 2],
            "p05_ending_capital": finals[int(0.05 * n)],
            "p95_ending_capital": finals[int(0.95 * n)],
            "worst_case_capital": finals[0],
            "stress_case_capital": finals[int(0.01 * n)],
            "mean_max_drawdown": sum(max_dds) / len(max_dds),
            "p95_max_drawdown": max_dds[int(0.95 * n)],
            "probability_loss_25pct": loss_25 / n,
            "probability_loss_50pct": loss_50 / n,
            "probability_loss_75pct": loss_75 / n,
            "mean_time_to_target": sum(times_to_target) / len(times_to_target) if times_to_target else None,
        }

    def simulate_heavy_tailed(self, starting_capital, target_capital, horizon_days,
                              mean_return, volatility, cost_per_period_bps=5.0,
                              n_simulations=10000, seed=42, n_trades_per_day=10,
                              fat_tail_factor=3.0, fat_tail_prob=0.05):
        """Model B: Heavy-tailed return model (Student-t like)."""
        rng = random.Random(seed)
        cost_pct = cost_per_period_bps / 10_000.0
        finals, ruins, hits, max_dds = [], 0, 0, []
        times_to_target = []
        loss_25, loss_50, loss_75 = 0, 0, 0

        for _ in range(n_simulations):
            eq, peak, mdd = starting_capital, starting_capital, 0.0
            hit_target = False
            for day in range(horizon_days):
                for trade in range(n_trades_per_day):
                    z = rng.gauss(0, 1)
                    if rng.random() < fat_tail_prob:
                        z *= fat_tail_factor
                    ret = mean_return + volatility * z - cost_pct
                    eq *= (1 + ret)
                    peak = max(peak, eq)
                    if peak > 0:
                        mdd = max(mdd, (peak - eq) / peak)
                    if eq < starting_capital * 0.01:
                        break
                    if eq >= target_capital and not hit_target:
                        hit_target = True
                        times_to_target.append(day * n_trades_per_day + trade + 1)
                if eq < starting_capital * 0.01:
                    break
            finals.append(eq)
            max_dds.append(mdd)
            if eq < starting_capital * 0.01:
                ruins += 1
            if hit_target:
                hits += 1
            if eq < starting_capital * 0.75:
                loss_25 += 1
            if eq < starting_capital * 0.50:
                loss_50 += 1
            if eq < starting_capital * 0.25:
                loss_75 += 1

        finals.sort()
        max_dds.sort()
        n = n_simulations
        return {
            "model_type": "heavy_tailed",
            "n_simulations": n_simulations, "random_seed": seed,
            "probability_of_target": hits / n,
            "probability_of_ruin": ruins / n,
            "probability_of_missing_target": 1 - hits / n,
            "median_ending_capital": finals[n // 2],
            "p05_ending_capital": finals[int(0.05 * n)],
            "p95_ending_capital": finals[int(0.95 * n)],
            "worst_case_capital": finals[0],
            "stress_case_capital": finals[int(0.01 * n)],
            "mean_max_drawdown": sum(max_dds) / len(max_dds),
            "p95_max_drawdown": max_dds[int(0.95 * n)],
            "probability_loss_25pct": loss_25 / n,
            "probability_loss_50pct": loss_50 / n,
            "probability_loss_75pct": loss_75 / n,
            "mean_time_to_target": sum(times_to_target) / len(times_to_target) if times_to_target else None,
            "fat_tail_factor": fat_tail_factor, "fat_tail_prob": fat_tail_prob,
        }

    def simulate_vol_clustered_regime(self, starting_capital, target_capital, horizon_days,
                                      mean_return, volatility, cost_per_period_bps=5.0,
                                      n_simulations=10000, seed=42, n_trades_per_day=10,
                                      vol_persistence=0.9, regime_switch_prob=0.05,
                                      regime_vol_multiplier=2.0):
        """Model C: Volatility-clustered, regime-switching model."""
        rng = random.Random(seed)
        cost_pct = cost_per_period_bps / 10_000.0
        finals, ruins, hits, max_dds = [], 0, 0, []
        times_to_target = []
        loss_25, loss_50, loss_75 = 0, 0, 0

        for _ in range(n_simulations):
            eq, peak, mdd = starting_capital, starting_capital, 0.0
            vol = volatility
            in_high_vol_regime = False
            hit_target = False
            for day in range(horizon_days):
                # Regime switching
                if rng.random() < regime_switch_prob:
                    in_high_vol_regime = not in_high_vol_regime
                current_vol = vol * (regime_vol_multiplier if in_high_vol_regime else 1.0)
                for trade in range(n_trades_per_day):
                    # Volatility clustering (GARCH-like)
                    vol = vol_persistence * vol + (1 - vol_persistence) * volatility * (1 + rng.gauss(0, 0.3))
                    vol = max(vol, 0.001)
                    current_vol = vol * (regime_vol_multiplier if in_high_vol_regime else 1.0)
                    z = rng.gauss(0, 1)
                    if rng.random() < 0.05:
                        z *= 3.0
                    ret = mean_return + current_vol * z - cost_pct
                    eq *= (1 + ret)
                    peak = max(peak, eq)
                    if peak > 0:
                        mdd = max(mdd, (peak - eq) / peak)
                    if eq < starting_capital * 0.01:
                        break
                    if eq >= target_capital and not hit_target:
                        hit_target = True
                        times_to_target.append(day * n_trades_per_day + trade + 1)
                if eq < starting_capital * 0.01:
                    break
            finals.append(eq)
            max_dds.append(mdd)
            if eq < starting_capital * 0.01:
                ruins += 1
            if hit_target:
                hits += 1
            if eq < starting_capital * 0.75:
                loss_25 += 1
            if eq < starting_capital * 0.50:
                loss_50 += 1
            if eq < starting_capital * 0.25:
                loss_75 += 1

        finals.sort()
        max_dds.sort()
        n = n_simulations
        return {
            "model_type": "vol_clustered_regime",
            "n_simulations": n_simulations, "random_seed": seed,
            "probability_of_target": hits / n,
            "probability_of_ruin": ruins / n,
            "probability_of_missing_target": 1 - hits / n,
            "median_ending_capital": finals[n // 2],
            "p05_ending_capital": finals[int(0.05 * n)],
            "p95_ending_capital": finals[int(0.95 * n)],
            "worst_case_capital": finals[0],
            "stress_case_capital": finals[int(0.01 * n)],
            "mean_max_drawdown": sum(max_dds) / len(max_dds),
            "p95_max_drawdown": max_dds[int(0.95 * n)],
            "probability_loss_25pct": loss_25 / n,
            "probability_loss_50pct": loss_50 / n,
            "probability_loss_75pct": loss_75 / n,
            "mean_time_to_target": sum(times_to_target) / len(times_to_target) if times_to_target else None,
            "vol_persistence": vol_persistence, "regime_switch_prob": regime_switch_prob,
            "regime_vol_multiplier": regime_vol_multiplier,
        }

    def run_all_models(self, starting_capital, target_capital, horizon_days,
                       mean_return=0.01, volatility=0.02, cost_per_period_bps=5.0,
                       n_simulations=10000, seed=42, n_trades_per_day=10,
                       trading_hours_per_day=6.5):
        """Run all three models and return comparison."""
        r1 = self.required_daily_compound_return(starting_capital, target_capital, horizon_days)
        r2 = self.required_hourly_compound_return(starting_capital, target_capital, horizon_days, trading_hours_per_day)
        r3 = self.required_per_trade_return(starting_capital, target_capital, horizon_days * n_trades_per_day)
        r4 = self.required_net_return_after_costs(r1, cost_per_period_bps)

        results = {
            "starting_capital": starting_capital,
            "target_capital": target_capital,
            "horizon_days": horizon_days,
            "required_growth_multiple": self.required_growth_multiple(starting_capital, target_capital),
            "required_daily_compound_return": r1,
            "required_hourly_compound_return": r2,
            "required_per_trade_return": r3,
            "required_net_return_after_costs": r4,
            "max_tolerable_drawdown": self.max_tolerable_drawdown(starting_capital, 25.0),
            "models": {}
        }

        sim_simplified = self.simulate_simplified(starting_capital, target_capital, horizon_days,
                                                  mean_return, volatility, cost_per_period_bps,
                                                  n_simulations, seed, n_trades_per_day)
        sim_heavy = self.simulate_heavy_tailed(starting_capital, target_capital, horizon_days,
                                                mean_return, volatility, cost_per_period_bps,
                                                n_simulations, seed, n_trades_per_day)
        sim_vol = self.simulate_vol_clustered_regime(starting_capital, target_capital, horizon_days,
                                                     mean_return, volatility, cost_per_period_bps,
                                                     n_simulations, seed, n_trades_per_day)

        results["models"]["simplified"] = sim_simplified
        results["models"]["heavy_tailed"] = sim_heavy
        results["models"]["vol_clustered_regime"] = sim_vol

        return results

    def sensitivity_analysis(self, starting_capital, target_capital, horizon_days,
                             volatility_range, cost_range, n_simulations=5000, seed=42):
        """Sensitivity analysis across volatility and cost ranges."""
        results = []
        for vol in volatility_range:
            for cost in cost_range:
                sim = self.simulate_simplified(starting_capital, target_capital, horizon_days,
                                               0.0, vol, cost, n_simulations, seed, 5)
                results.append({
                    "volatility": vol, "cost_bps": cost,
                    "p_target": sim["probability_of_target"],
                    "p_ruin": sim["probability_of_ruin"],
                    "median_final": sim["median_ending_capital"],
                    "p05_final": sim["p05_ending_capital"],
                })
        return results

__all__ = ["ExtremeHorizonEngine", "ExtremeHorizonResult", "EXTREME_HORIZON_VERSION"]