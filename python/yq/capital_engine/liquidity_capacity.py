"""Liquidity Capacity — Models capacity constraints and liquidity risk."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

LIQUIDITY_CAPACITY_VERSION = "liquidity_capacity_v1"

@dataclass
class LiquidityCapacityResult:
    symbol: str
    avg_daily_volume: float
    max_position_size: float
    max_position_pct_of_adv: float
    market_impact_bps: float
    capacity_usd: float

    def to_dict(self):
        return {"symbol": self.symbol, "avg_daily_volume": self.avg_daily_volume,
                "max_position_size": self.max_position_size, "max_position_pct_of_adv": self.max_position_pct_of_adv,
                "market_impact_bps": self.market_impact_bps, "capacity_usd": self.capacity_usd}

class LiquidityCapacityEngine:
    def __init__(self, version=LIQUIDITY_CAPACITY_VERSION):
        self.version = version

    def compute_capacity(self, symbol, avg_daily_volume, max_pct_of_adv=0.05, impact_coefficient=0.1):
        max_position_size = avg_daily_volume * max_pct_of_adv
        market_impact_bps = impact_coefficient * (max_pct_of_adv ** 0.5) * 10000
        return LiquidityCapacityResult(symbol=symbol, avg_daily_volume=avg_daily_volume,
            max_position_size=max_position_size, max_position_pct_of_adv=max_pct_of_adv,
            market_impact_bps=market_impact_bps, capacity_usd=max_position_size)

    def check_position_fits(self, position_size, avg_daily_volume, max_pct_of_adv=0.05):
        max_allowed = avg_daily_volume * max_pct_of_adv
        fits = position_size <= max_allowed
        return {"ok": fits, "position_size": position_size, "max_allowed": max_allowed,
                "utilization_pct": position_size / max_allowed * 100 if max_allowed > 0 else float("inf")}

    def estimate_market_impact(self, order_size, avg_daily_volume, impact_coefficient=0.1):
        if avg_daily_volume <= 0:
            return {"ok": False, "reason": "invalid_volume"}
        pct_of_adv = order_size / avg_daily_volume
        impact_bps = impact_coefficient * (pct_of_adv ** 0.5) * 10000
        return {"ok": True, "order_size": order_size, "pct_of_adv": pct_of_adv,
                "impact_bps": impact_bps, "impact_pct": impact_bps / 10000}

__all__ = ["LiquidityCapacityEngine", "LiquidityCapacityResult", "LIQUIDITY_CAPACITY_VERSION"]