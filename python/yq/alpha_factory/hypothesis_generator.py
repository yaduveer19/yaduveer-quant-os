"""Hypothesis Generator — Autonomous hypothesis formation."""

from __future__ import annotations

import hashlib, time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

HYPOTHESIS_GENERATOR_VERSION = "hypothesis_generator_v1"

@dataclass
class Hypothesis:
    id: str
    description: str
    mathematical_domain: str
    expected_edge: float
    required_data: List[str]
    validation_criteria: str
    source: str = "unknown"
    created_at_ms: int = field(default_factory=now_ms)
    status: str = "proposed"

    def to_dict(self):
        return {"id": self.id, "description": self.description,
                "mathematical_domain": self.mathematical_domain,
                "expected_edge": self.expected_edge, "required_data": self.required_data,
                "validation_criteria": self.validation_criteria, "source": self.source, "status": self.status}

class HypothesisGenerator:
    def __init__(self, version=HYPOTHESIS_GENERATOR_VERSION):
        self.version = version
        self.generated_hypotheses: List[Hypothesis] = []

    def generate_from_returns(self, returns, window=20):
        import math
        if len(returns) < window:
            return []
        mean_ret = sum(returns) / len(returns)
        var = sum((r - mean_ret)**2 for r in returns) / len(returns)
        std = math.sqrt(var) if var > 0 else 0
        hypotheses = []
        if std > 0:
            z_scores = [(r - mean_ret) / std for r in returns[-window:]]
            if any(abs(z) > 2.0 for z in z_scores):
                h = Hypothesis(id=self._gen_id("mean_reversion"), description="Mean reversion after large moves",
                               mathematical_domain="statistical", expected_edge=0.001,
                               required_data=["OHLCV", "returns"], validation_criteria="positive net expectancy",
                               source="returns_analysis")
                hypotheses.append(h)
        if len(returns) >= window * 2:
            recent = returns[-window:]
            prior = returns[-2*window:-window]
            if sum(recent) * sum(prior) > 0:
                h = Hypothesis(id=self._gen_id("momentum"), description="Momentum persistence",
                               mathematical_domain="time_series", expected_edge=0.002,
                               required_data=["OHLCV", "returns"], validation_criteria="Sharpe > 1.0 OOS",
                               source="returns_analysis")
                hypotheses.append(h)
        self.generated_hypotheses.extend(hypotheses)
        return hypotheses

    def generate_from_microstructure(self, order_book_data=None):
        hypotheses = []
        h1 = Hypothesis(id=self._gen_id("order_flow"), description="Order flow imbalance predicts short-term price movement",
                       mathematical_domain="microstructure", expected_edge=0.0005,
                       required_data=["L2_ORDERBOOK", "TRADE"], validation_criteria="positive IC after costs",
                       source="microstructure")
        hypotheses.append(h1)
        h2 = Hypothesis(id=self._gen_id("spread_volatility"), description="Bid-ask spread widening predicts increased volatility",
                       mathematical_domain="microstructure", expected_edge=0.001,
                       required_data=["BBO", "OHLCV"], validation_criteria="volatility prediction accuracy > 60%",
                       source="microstructure")
        hypotheses.append(h2)
        self.generated_hypotheses.extend(hypotheses)
        return hypotheses

    def generate_from_regime(self, regime_data=None):
        """Generate hypotheses from market regime analysis."""
        hypotheses = []
        h = Hypothesis(id=self._gen_id("regime_adaptive"), description="Strategy performance differs significantly across market regimes",
                       mathematical_domain="regime", expected_edge=0.003,
                       required_data=["OHLCV", "regime_labels"], validation_criteria="regime-conditional Sharpe > overall Sharpe",
                       source="regime_analysis")
        hypotheses.append(h)
        self.generated_hypotheses.extend(hypotheses)
        return hypotheses

    def filter_hypotheses(self, status=None, domain=None):
        """Filter hypotheses by status and/or domain."""
        result = self.generated_hypotheses
        if status:
            result = [h for h in result if h.status == status]
        if domain:
            result = [h for h in result if h.mathematical_domain == domain]
        return result

    def get_all_hypotheses(self):
        return self.generated_hypotheses

    def _gen_id(self, prefix):
        return hashlib.sha256(f"{prefix}{time.time()}{len(self.generated_hypotheses)}".encode()).hexdigest()[:16].upper()

__all__ = ["HypothesisGenerator", "Hypothesis", "HYPOTHESIS_GENERATOR_VERSION"]