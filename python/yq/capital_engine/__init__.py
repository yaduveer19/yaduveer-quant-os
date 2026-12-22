"""Capital Engine — USD $1 Million Capital Mathematics Engine."""

from __future__ import annotations

from .capital_objective import CapitalObjective, compute_required_growth, TARGET_EQUITY
from .compounding_engine import CompoundingEngine, CompoundingResult
from .growth_scenarios import GrowthScenario, GrowthScenarios
from .risk_of_ruin import RiskOfRuinEngine, RiskOfRuinResult
from .drawdown_model import DrawdownModel, DrawdownResult
from .position_sizing import PositionSizingEngine, PositionSizingResult
from .portfolio_allocator import PortfolioAllocator, AllocationResult
from .liquidity_capacity import LiquidityCapacityEngine, LiquidityCapacityResult
from .cost_model import CostModel, CostComponents
from .uncertainty_model import UncertaintyModel, UncertaintyResult
from .target_probability import TargetProbabilityEngine, TargetProbabilityResult
from .monte_carlo_growth import MonteCarloGrowthEngine, MonteCarloResult
from .capital_report import CapitalReportGenerator, CapitalReport
from .extreme_horizon import ExtremeHorizonEngine, ExtremeHorizonResult
from .risk_constrained_optimizer import RiskConstrainedOptimizer, OptimizationResult

__version__ = "capital_engine_v1"
VERSION = __version__
LIVE_AUTHORIZED = "UNREACHABLE"
DEFAULT_TARGET = 1_000_000.0
MAX_DRAWDOWN_PCT = 25.0
MAX_RISK_OF_RUIN = 0.10

__all__ = ["CapitalObjective", "compute_required_growth", "CompoundingEngine", "CompoundingResult",
           "GrowthScenario", "GrowthScenarios", "RiskOfRuinEngine", "RiskOfRuinResult",
           "DrawdownModel", "DrawdownResult", "PositionSizingEngine", "PositionSizingResult",
           "PortfolioAllocator", "AllocationResult", "LiquidityCapacityEngine", "LiquidityCapacityResult",
           "CostModel", "CostComponents", "UncertaintyModel", "UncertaintyResult",
           "TargetProbabilityEngine", "TargetProbabilityResult", "MonteCarloGrowthEngine", "MonteCarloResult",
           "CapitalReportGenerator", "CapitalReport", "ExtremeHorizonEngine", "ExtremeHorizonResult",
           "__version__", "VERSION", "LIVE_AUTHORIZED",
           "DEFAULT_TARGET", "MAX_DRAWDOWN_PCT", "MAX_RISK_OF_RUIN", "TARGET_EQUITY"]