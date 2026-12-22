"""Strategy Generator — Generates candidate strategy variants."""

from __future__ import annotations

import hashlib, time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

STRATEGY_GENERATOR_VERSION = "strategy_generator_v1"

@dataclass
class StrategyCandidate:
    strategy_id: str
    name: str
    family: str
    parameters: dict
    features: List[str]
    expected_edge: float
    risk_level: str
    description: str
    created_at_ms: int = field(default_factory=now_ms)

    def to_dict(self):
        return {"strategy_id": self.strategy_id, "name": self.name, "family": self.family,
                "parameters": self.parameters, "features": self.features,
                "expected_edge": self.expected_edge, "risk_level": self.risk_level,
                "description": self.description, "created_at_ms": self.created_at_ms}

class StrategyGenerator:
    def __init__(self, version=STRATEGY_GENERATOR_VERSION):
        self.version = version
        self.candidates: List[StrategyCandidate] = []

    def generate_from_features(self, features, hypothesis_id):
        candidates = [
            StrategyCandidate(strategy_id=self._gen_id("momentum"), name="Momentum",
                            family="momentum", parameters={"lookback": 20, "threshold": 2.0, "risk_pct": 0.5},
                            features=features, expected_edge=0.002, risk_level="medium",
                            description="Momentum strategy"),
            StrategyCandidate(strategy_id=self._gen_id("mean_rev"), name="Mean Reversion",
                            family="mean_reversion", parameters={"lookback": 20, "z_threshold": 2.0, "risk_pct": 0.5},
                            features=features, expected_edge=0.001, risk_level="medium",
                            description="Mean reversion strategy"),
            StrategyCandidate(strategy_id=self._gen_id("breakout"), name="Breakout",
                            family="breakout", parameters={"lookback": 20, "breakout_threshold": 1.5, "risk_pct": 0.5},
                            features=features, expected_edge=0.003, risk_level="high",
                            description="Breakout strategy"),
        ]
        self.candidates.extend(candidates)
        return candidates

    def generate_parameter_variants(self, base, param_grid):
        variants = []
        for key, values in param_grid.items():
            for value in values:
                params = dict(base.parameters)
                params[key] = value
                variants.append(StrategyCandidate(strategy_id=self._gen_id(f"variant_{key}"),
                    name=f"{base.name} ({key}={value})", family=base.family,
                    parameters=params, features=base.features, expected_edge=base.expected_edge,
                    risk_level=base.risk_level, description=f"Variant {key}={value}"))
        self.candidates.extend(variants)
        return variants

    def _gen_id(self, prefix):
        return hashlib.sha256(f"{prefix}{time.time()}{len(self.candidates)}".encode()).hexdigest()[:16].upper()

    def generate_regime_adaptive(self, features, regimes):
        candidates = []
        for regime in regimes:
            candidates.append(StrategyCandidate(
                strategy_id=self._gen_id(f"regime_{regime}"),
                name=f"Regime-Adaptive ({regime})",
                family="regime_adaptive",
                parameters={"regime": regime, "risk_pct": 0.5},
                features=features,
                expected_edge=0.002,
                risk_level="medium",
                description=f"Strategy adapted for {regime} regime",
            ))
        self.candidates.extend(candidates)
        return candidates

    def get_all_candidates(self):
        return self.candidates

__all__ = ["StrategyGenerator", "StrategyCandidate", "STRATEGY_GENERATOR_VERSION"]