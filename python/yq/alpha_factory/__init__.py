"""Alpha Factory — Autonomous Quant Research Engine."""

from __future__ import annotations

from .alpha_supervisor import AlphaSupervisor, Hypothesis, ExperimentRecord
from .contracts import make_provenance, compute_checksum, verify_no_leakage
from .hypothesis_generator import HypothesisGenerator
from .research_planner import ResearchPlanner, ResearchTask
from .data_requirement_engine import DataRequirementEngine, DatasetRecord
from .feature_discovery import FeatureDiscovery, FeatureCandidate
from .feature_engineering import FeatureEngineer, FeatureVector
from .feature_selection import FeatureSelector, FeatureMetrics
from .strategy_generator import StrategyGenerator, StrategyCandidate
from .strategy_registry import StrategyRegistry, StrategyRecord
from .experiment_scheduler import ExperimentScheduler, ScheduledExperiment
from .experiment_runner import ExperimentRunner, ExperimentResult
from .experiment_tracker import ExperimentTracker, TrackedExperiment
from .validation_engine import ValidationEngine, ValidationResult
from .robustness_engine import RobustnessEngine, RobustnessResult
from .regime_evaluator import RegimeEvaluator, RegimeResult
from .strategy_ranker import StrategyRanker, RankingResult, PROMOTION_LEVELS
from .strategy_lifecycle import StrategyLifecycle, LifecycleTransition, LIFECYCLE_STATES
from .alpha_memory import AlphaMemory, MemoryEntry
from .research_reporter import ResearchReporter, ResearchReport

__version__ = "alpha_factory_v1"
VERSION = __version__
LIVE_AUTHORIZED = "UNREACHABLE"

__all__ = [
    "AlphaSupervisor", "Hypothesis", "ExperimentRecord",
    "make_provenance", "compute_checksum", "verify_no_leakage",
    "HypothesisGenerator", "ResearchPlanner", "ResearchTask",
    "DataRequirementEngine", "DatasetRecord",
    "FeatureDiscovery", "FeatureCandidate",
    "FeatureEngineer", "FeatureVector",
    "FeatureSelector", "FeatureMetrics",
    "StrategyGenerator", "StrategyCandidate",
    "StrategyRegistry", "StrategyRecord",
    "ExperimentScheduler", "ScheduledExperiment",
    "ExperimentRunner", "ExperimentResult",
    "ExperimentTracker", "TrackedExperiment",
    "ValidationEngine", "ValidationResult",
    "RobustnessEngine", "RobustnessResult",
    "RegimeEvaluator", "RegimeResult",
    "StrategyRanker", "RankingResult", "PROMOTION_LEVELS",
    "StrategyLifecycle", "LifecycleTransition", "LIFECYCLE_STATES",
    "AlphaMemory", "MemoryEntry",
    "ResearchReporter", "ResearchReport",
    "__version__", "VERSION", "LIVE_AUTHORIZED",
]