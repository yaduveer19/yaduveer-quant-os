"""Phase 12G — Monte Carlo and Extreme-Horizon Simulation for Triple Missions.

Reuses capital_engine.MonteCarloGrowthEngine. Adds mission-level simulation
scenarios, parameter provenance, SYNTHETIC_ASSUMPTION labeling, and reporting.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

from ..core import now_ms
from ..capital_engine.monte_carlo_growth import MonteCarloGrowthEngine, MonteCarloResult

LIVE_AUTHORIZED = "UNREACHABLE"

SCENARIO_CONSERVATIVE = "CONSERVATIVE"
SCENARIO_BASE = "BASE"
SCENARIO_AGGRESSIVE = "AGGRESSIVE"
SCENARIO_FAT_TAIL = "FAT_TAIL"
SCENARIO_VOLATILITY_CLUSTERING = "VOLATILITY_CLUSTERING"
SCENARIO_CORRELATED_LOSS = "CORRELATED_LOSS"
SCENARIO_HIGH_SLIPPAGE = "HIGH_SLIPPAGE"
SCENARIO_LIQUIDITY_STRESS = "LIQUIDITY_STRESS"

ALL_SCENARIOS = [
    SCENARIO_CONSERVATIVE, SCENARIO_BASE, SCENARIO_AGGRESSIVE,
    SCENARIO_FAT_TAIL, SCENARIO_VOLATILITY_CLUSTERING,
    SCENARIO_CORRELATED_LOSS, SCENARIO_HIGH_SLIPPAGE,
    SCENARIO_LIQUIDITY_STRESS,
]

SYNTHETIC_ASSUMPTION = "SYNTHETIC_ASSUMPTION"


@dataclass
class SimulationScenario:
    scenario_id: str
    name: str
    description: str
    mean_return: float
    volatility: float
    cost_per_period: float
    fat_tail: bool
    volatility_clustering: bool
    correlated_loss: bool
    slippage_multiplier: float
    parameter_provenance: str
    is_synthetic: bool

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class MissionSimulationReport:
    mission_id: str
    scenario_id: str
    n_simulations: int
    n_periods: int
    starting_capital_usd: float
    target_capital_usd: float
    mean_final: float
    median_final: float
    p05_final: float
    p25_final: float
    p75_final: float
    p95_final: float
    p_ruin: float
    p_target: float
    max_simulated_drawdown: float
    mean_time_to_target: Optional[float]
    parameter_provenance: str
    is_synthetic: bool
    disclaimer: str = "Simulated hit frequency is not a real-world probability unless calibrated and validated."
    timestamp_ms: float = field(default_factory=lambda: time.time() * 1000)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _build_scenario(scenario_id: str, mean_return: float, volatility: float,
                    parameter_provenance: str = SYNTHETIC_ASSUMPTION,
                    is_synthetic: bool = True) -> SimulationScenario:
    costs = {
        SCENARIO_CONSERVATIVE: 0.001,
        SCENARIO_BASE: 0.002,
        SCENARIO_AGGRESSIVE: 0.003,
        SCENARIO_FAT_TAIL: 0.002,
        SCENARIO_VOLATILITY_CLUSTERING: 0.002,
        SCENARIO_CORRELATED_LOSS: 0.002,
        SCENARIO_HIGH_SLIPPAGE: 0.005,
        SCENARIO_LIQUIDITY_STRESS: 0.004,
    }
    fat_tail = scenario_id in (SCENARIO_FAT_TAIL, SCENARIO_CORRELATED_LOSS, SCENARIO_LIQUIDITY_STRESS)
    vol_cluster = scenario_id in (SCENARIO_VOLATILITY_CLUSTERING, SCENARIO_BASE, SCENARIO_AGGRESSIVE)
    corr_loss = scenario_id == SCENARIO_CORRELATED_LOSS
    slip_mult = 2.0 if scenario_id == SCENARIO_HIGH_SLIPPAGE else (1.5 if scenario_id == SCENARIO_LIQUIDITY_STRESS else 1.0)
    desc = f"{scenario_id} scenario for mission simulation."
    return SimulationScenario(
        scenario_id=scenario_id, name=scenario_id, description=desc,
        mean_return=mean_return, volatility=volatility,
        cost_per_period=costs.get(scenario_id, 0.002) * slip_mult,
        fat_tail=fat_tail, volatility_clustering=vol_cluster,
        correlated_loss=corr_loss, slippage_multiplier=slip_mult,
        parameter_provenance=parameter_provenance, is_synthetic=is_synthetic,
    )


class TripleMissionSimulator:
    def __init__(self, seed: int = 42):
        self.seed = seed
        self.engine = MonteCarloGrowthEngine()

    def build_scenarios(self, base_mean_return: float, base_volatility: float,
                        parameter_provenance: str = SYNTHETIC_ASSUMPTION,
                        is_synthetic: bool = True) -> List[SimulationScenario]:
        scenarios = []
        for sid in ALL_SCENARIOS:
            # Adjust parameters per scenario
            if sid == SCENARIO_CONSERVATIVE:
                mr, vol = base_mean_return * 0.5, base_volatility * 0.8
            elif sid == SCENARIO_BASE:
                mr, vol = base_mean_return, base_volatility
            elif sid == SCENARIO_AGGRESSIVE:
                mr, vol = base_mean_return * 1.5, base_volatility * 1.2
            elif sid == SCENARIO_FAT_TAIL:
                mr, vol = base_mean_return, base_volatility * 1.3
            elif sid == SCENARIO_VOLATILITY_CLUSTERING:
                mr, vol = base_mean_return, base_volatility
            elif sid == SCENARIO_CORRELATED_LOSS:
                mr, vol = base_mean_return * 0.3, base_volatility * 1.5
            elif sid == SCENARIO_HIGH_SLIPPAGE:
                mr, vol = base_mean_return * 0.7, base_volatility * 1.1
            elif sid == SCENARIO_LIQUIDITY_STRESS:
                mr, vol = base_mean_return * 0.4, base_volatility * 1.6
            else:
                mr, vol = base_mean_return, base_volatility
            scenarios.append(_build_scenario(sid, mr, vol, parameter_provenance, is_synthetic))
        return scenarios

    def simulate_mission(self, mission_id: str, starting_capital_usd: float,
                         target_capital_usd: float, n_periods: int = 10,
                         base_mean_return: float = 0.05, base_volatility: float = 0.03,
                         n_simulations: int = 1000,
                         parameter_provenance: str = SYNTHETIC_ASSUMPTION,
                         is_synthetic: bool = True) -> List[MissionSimulationReport]:
        scenarios = self.build_scenarios(base_mean_return, base_volatility, parameter_provenance, is_synthetic)
        reports = []
        for sc in scenarios:
            result = self.engine.simulate(
                starting_capital=starting_capital_usd,
                target_capital=target_capital_usd,
                n_periods=n_periods,
                mean_return=sc.mean_return,
                volatility=sc.volatility,
                cost_per_period=sc.cost_per_period,
                n_simulations=n_simulations,
                seed=self.seed,
                fat_tail=sc.fat_tail,
                volatility_clustering=sc.volatility_clustering,
            )
            report = MissionSimulationReport(
                mission_id=mission_id,
                scenario_id=sc.scenario_id,
                n_simulations=result.n_simulations,
                n_periods=result.n_periods,
                starting_capital_usd=starting_capital_usd,
                target_capital_usd=target_capital_usd,
                mean_final=result.mean_final,
                median_final=result.median_final,
                p05_final=result.p05_final,
                p25_final=getattr(result, 'p25_final', result.p05_final),
                p75_final=getattr(result, 'p75_final', result.p95_final),
                p95_final=result.p95_final,
                p_ruin=result.p_ruin,
                p_target=result.p_target,
                max_simulated_drawdown=result.p95_max_drawdown,
                mean_time_to_target=result.mean_time_to_target,
                parameter_provenance=sc.parameter_provenance,
                is_synthetic=sc.is_synthetic,
            )
            reports.append(report)
        return reports

    def get_summary(self, reports: List[MissionSimulationReport]) -> Dict[str, Any]:
        if not reports:
            return {"status": "NO_DATA"}
        return {
            "mission_id": reports[0].mission_id,
            "n_scenarios": len(reports),
            "scenarios": [r.scenario_id for r in reports],
            "min_p_target": min(r.p_target for r in reports),
            "max_p_target": max(r.p_target for r in reports),
            "max_p_ruin": max(r.p_ruin for r in reports),
            "min_median_final": min(r.median_final for r in reports),
            "max_median_final"
            "max_median_final": max(r.median_final for r in reports),
            "all_synthetic": all(r.is_synthetic for r in reports),
            "live_authorized": LIVE_AUTHORIZED,
        }
