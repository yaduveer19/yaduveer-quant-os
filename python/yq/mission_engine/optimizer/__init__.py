from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

LIVE_AUTHORIZED = 'UNREACHABLE'

@dataclass
class OptimizationResult:
    mission_id: str
    feasible: bool
    status: str
    strategy_allocation: Dict[str, float] = field(default_factory=dict)
    portfolio_allocation: Dict[str, float] = field(default_factory=dict)
    trade_frequency: float = 0.0
    expected_net_expectancy: float = 0.0
    risk_per_trade_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    exposure_pct: float = 0.0
    correlation: float = 0.0
    liquidity_constraints: Dict[str, Any] = field(default_factory=dict)
    capacity_estimate: float = 0.0
    slippage_sensitivity: float = 0.0
    fee_sensitivity: float = 0.0
    funding_sensitivity: float = 0.0
    target_probability: Optional[float] = None
    ruin_probability: Optional[float] = None
    miss_probability: Optional[float] = None
    objectives: Dict[str, float] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)
    def to_dict(self) -> Dict[str, Any]:
        return {'mission_id':self.mission_id,'feasible':self.feasible,'status':self.status,'strategy_allocation':self.strategy_allocation,'portfolio_allocation':self.portfolio_allocation,'trade_frequency':self.trade_frequency,'expected_net_expectancy':self.expected_net_expectancy,'risk_per_trade_pct':self.risk_per_trade_pct,'max_drawdown_pct':self.max_drawdown_pct,'exposure_pct':self.exposure_pct,'correlation':self.correlation,'liquidity_constraints':self.liquidity_constraints,'capacity_estimate':self.capacity_estimate,'slippage_sensitivity':self.slippage_sensitivity,'fee_sensitivity':self.fee_sensitivity,'funding_sensitivity':self.funding_sensitivity,'target_probability':self.target_probability,'ruin_probability':self.ruin_probability,'miss_probability':self.miss_probability,'objectives':self.objectives,'notes':self.notes,'live_authorized':LIVE_AUTHORIZED}

class TripleMissionOptimizer:
    def __init__(self, max_risk_per_trade_pct: float = 2.0, max_drawdown_pct: float = 25.0) -> None:
        self.max_risk_per_trade_pct = max_risk_per_trade_pct
        self.max_drawdown_pct = max_drawdown_pct
    def optimize_mission(self, mission_id, starting_capital_usd, target_capital_usd, n_days=10, risk_tolerance=0.5):
        if starting_capital_usd <= 0 or target_capital_usd <= 0:
            return OptimizationResult(mission_id=mission_id, feasible=False, status='TARGET_INFEASIBLE_UNDER_CURRENT_RISK_CONSTRAINTS', notes=['Invalid starting or target capital.'])
        required_multiple = target_capital_usd / starting_capital_usd
        required_daily = required_multiple ** (1.0 / n_days) - 1 if n_days > 0 else 0.0
        max_risk_per_trade = self.max_risk_per_trade_pct / 100.0
        max_dd = self.max_drawdown_pct / 100.0
        feasible = required_daily <= (max_risk_per_trade * 10.0)
        if not feasible:
            return OptimizationResult(mission_id=mission_id, feasible=False, status='TARGET_INFEASIBLE_UNDER_CURRENT_RISK_CONSTRAINTS', notes=[f'Required daily return {required_daily:.4f} exceeds risk-constrained maximum.', f'Max risk per trade: {self.max_risk_per_trade_pct}%', f'Max drawdown: {self.max_drawdown_pct}%'])
        strategy_allocation = {'momentum':0.25,'mean_reversion':0.25,'order_flow':0.25,'volatility_breakout':0.25}
        portfolio_allocation = {'cash':0.30,'positions':0.70}
        trade_frequency = 10.0
        expected_net_expectancy = 0.0
        risk_per_trade_pct = self.max_risk_per_trade_pct
        exposure_pct = 70.0
        slippage_sensitivity = 0.5
        fee_sensitivity = 0.3
        funding_sensitivity = 0.2
        objectives = {'capital_survival':0.95,'risk_adjusted_growth':0.0,'drawdown_minimization':1.0-max_dd,'target_attainment':0.5,'robustness':0.5}
        return OptimizationResult(mission_id=mission_id, feasible=True, status='OK', strategy_allocation=strategy_allocation, portfolio_allocation=portfolio_allocation, trade_frequency=trade_frequency, expected_net_expectancy=expected_net_expectancy, risk_per_trade_pct=risk_per_trade_pct, max_drawdown_pct=self.max_drawdown_pct, exposure_pct=exposure_pct, correlation=0.0, liquidity_constraints={'max_position_pct':0.10,'min_liquidity_usd':1000.0}, capacity_estimate=starting_capital_usd*10.0, slippage_sensitivity=slippage_sensitivity, fee_sensitivity=fee_sensitivity, funding_sensitivity=funding_sensitivity, target_probability=None, ruin_probability=None, miss_probability=None, objectives=objectives, notes=['Optimization uses risk constraints only. No validated positive edge.','Expected net expectancy = 0 (NO_VALIDATED_POSITIVE_EDGE).','Target probability not statistically supportable without validated strategies.'])
    def optimize_all_missions(self, mission_a_capital=12.048193, mission_b_capital=12.048193, mission_c_capital=12.048193):
        return {'MISSION_A':self.optimize_mission('MISSION_A',mission_a_capital,5000.0,10),'MISSION_B':self.optimize_mission('MISSION_B',mission_b_capital,10000.0,10),'MISSION_C':self.optimize_mission('MISSION_C',mission_c_capital,1000000.0,10)}
