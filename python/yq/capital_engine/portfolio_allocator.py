"""Portfolio Allocator — Intelligent portfolio allocation research."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

PORTFOLIO_ALLOCATOR_VERSION = "portfolio_allocator_v1"

@dataclass
class AllocationResult:
    strategy_id_1: str
    strategy_id_2: str
    allocation_pct_1: float
    allocation_pct_2: float
    portfolio_variance: float
    portfolio_stddev: float
    diversification_benefit: float
    sharpe_ratio: float

    def to_dict(self):
        return {"strategy_id_1": self.strategy_id_1, "strategy_id_2": self.strategy_id_2,
                "allocation_pct_1": self.allocation_pct_1, "allocation_pct_2": self.allocation_pct_2,
                "portfolio_variance": self.portfolio_variance, "portfolio_stddev": self.portfolio_stddev,
                "diversification_benefit": self.diversification_benefit, "sharpe_ratio": self.sharpe_ratio}

class PortfolioAllocator:
    def __init__(self, version=PORTFOLIO_ALLOCATOR_VERSION):
        self.version = version

    def mean_variance_allocation(self, expected_returns, cov_matrix, risk_free_rate=0.0):
        n = len(expected_returns)
        if n == 0:
            return {"ok": False, "reason": "empty_inputs"}
        volatilities = []
        for i in range(n):
            var = sum(cov_matrix[i][j] * cov_matrix[i][j] for j in range(n))
            volatilities.append(math.sqrt(var) if var > 0 else 0)
        if all(v == 0 for v in volatilities):
            weights = [1.0 / n] * n
        else:
            weights = [1.0 / v if v > 0 else 1.0 / sum(u for u in volatilities if u > 0) for v in volatilities]
        weight_sum = sum(weights)
        if weight_sum > 0:
            weights = [w / weight_sum for w in weights]
        port_return = sum(w * r for w, r in zip(weights, expected_returns))
        port_var = sum(weights[i] * weights[j] * cov_matrix[i][j] for i in range(n) for j in range(n))
        port_stddev = math.sqrt(port_var) if port_var > 0 else 0
        sharpe = (port_return - risk_free_rate) / port_stddev if port_stddev > 0 else 0
        return {"ok": True, "weights": weights, "expected_return": port_return, "variance": port_var,
                "stddev": port_stddev, "sharpe": sharpe, "risk_free_rate": risk_free_rate}

    def equal_weight(self, n_assets):
        weight = 1.0 / n_assets if n_assets > 0 else 0
        return {"ok": True, "weights": [weight] * n_assets}

    def inverse_volatility(self, volatilities):
        volatilities = [max(v, 1e-8) for v in volatilities]
        inv_vol = [1.0 / v for v in volatilities]
        weight_sum = sum(inv_vol)
        return {"ok": True, "weights": [v / weight_sum for v in inv_vol]}

__all__ = ["PortfolioAllocator", "AllocationResult", "PORTFOLIO_ALLOCATOR_VERSION"]