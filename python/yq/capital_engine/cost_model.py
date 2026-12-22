"""Cost Model — Models trading costs and their impact on returns."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

COST_MODEL_VERSION = "cost_model_v1"

@dataclass
class CostComponents:
    spread_bps: float = 0.0
    commission_bps: float = 0.0
    slippage_bps: float = 0.0
    market_impact_bps: float = 0.0
    funding_bps_per_8h: float = 0.0
    total_bps_per_round_trip: float = 0.0

    def to_dict(self):
        return {"spread_bps": self.spread_bps, "commission_bps": self.commission_bps,
                "slippage_bps": self.slippage_bps, "market_impact_bps": self.market_impact_bps,
                "funding_bps_per_8h": self.funding_bps_per_8h, "total_bps_per_round_trip": self.total_bps_per_round_trip}

class CostModel:
    def __init__(self, version=COST_MODEL_VERSION):
        self.version = version

    def round_trip_costs(self, spread_bps=1.0, commission_bps=5.0, slippage_bps=2.0,
                        market_impact_bps=1.0, funding_bps_per_8h=0.1):
        total_bps = spread_bps + commission_bps + slippage_bps + market_impact_bps + funding_bps_per_8h
        return CostComponents(spread_bps=spread_bps, commission_bps=commission_bps,
                             slippage_bps=slippage_bps, market_impact_bps=market_impact_bps,
                             funding_bps_per_8h=funding_bps_per_8h, total_bps_per_round_trip=total_bps)

    def apply_costs_to_return(self, gross_return_pct, cost_components):
        cost_pct = cost_components.total_bps_per_round_trip / 10_000.0
        return gross_return_pct - cost_pct

    def cumulative_cost_impact(self, gross_returns, cost_components, initial_equity=100.0):
        cost_pct = cost_components.total_bps_per_round_trip / 10_000.0
        equity = initial_equity
        cumulative_costs = 0.0
        for gross_ret in gross_returns:
            net_ret = gross_ret - cost_pct
            equity *= (1 + net_ret)
            cumulative_costs += gross_ret - net_ret
        total_return_pct = equity / initial_equity - 1.0
        return {"initial_equity": initial_equity, "final_equity": equity,
                "total_return_pct": total_return_pct, "total_costs": cumulative_costs,
                "cost_rate_per_period": cost_pct}

__all__ = ["CostModel", "CostComponents", "COST_MODEL_VERSION"]