"""Execution Quality and Cost Model.

Calculates detailed execution analytics:
- Expected vs actual entry/exit prices
- Implementation shortfall
- Bid-ask spread cost, slippage, market impact
- Maker/taker fees, funding costs
- Partial-fill cost, opportunity cost
- Net realized PnL (gross - all costs)

Track by: exchange, symbol, strategy, order type, market regime, trade size, time of day, volatility regime.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .. import LIVE_AUTHORIZED


@dataclass
class ExecutionCostBreakdown:
    """Detailed cost breakdown for an execution."""
    gross_pnl: float = 0.0
    entry_fees: float = 0.0
    exit_fees: float = 0.0
    funding_cost: float = 0.0
    slippage_cost: float = 0.0
    spread_cost: float = 0.0
    market_impact_cost: float = 0.0
    partial_fill_cost: float = 0.0
    opportunity_cost: float = 0.0
    other_costs: float = 0.0

    @property
    def total_costs(self) -> float:
        return (self.entry_fees + self.exit_fees + self.funding_cost +
                self.slippage_cost + self.spread_cost + self.market_impact_cost +
                self.partial_fill_cost + self.opportunity_cost + self.other_costs)

    @property
    def net_pnl(self) -> float:
        return self.gross_pnl - self.total_costs

    def to_dict(self) -> dict:
        return {
            "gross_pnl": self.gross_pnl,
            "entry_fees": self.entry_fees,
            "exit_fees": self.exit_fees,
            "funding_cost": self.funding_cost,
            "slippage_cost": self.slippage_cost,
            "spread_cost": self.spread_cost,
            "market_impact_cost": self.market_impact_cost,
            "partial_fill_cost": self.partial_fill_cost,
            "opportunity_cost": self.opportunity_cost,
            "other_costs": self.other_costs,
            "total_costs": self.total_costs,
            "net_pnl": self.net_pnl,
        }


@dataclass
class ExecutionRecord:
    """Record of a single execution for quality analysis."""
    execution_id: str = ""
    exchange: str = ""
    symbol: str = ""
    strategy_id: str = ""
    order_type: str = ""
    side: str = ""
    qty: float = 0.0
    expected_entry_price: Optional[float] = None
    actual_entry_price: Optional[float] = None
    expected_exit_price: Optional[float] = None
    actual_exit_price: Optional[float] = None
    market_regime: str = ""
    trade_size_usd: float = 0.0
    time_of_day: str = ""
    volatility_regime: str = ""
    costs: ExecutionCostBreakdown = field(default_factory=ExecutionCostBreakdown)
    implementation_shortfall: Optional[float] = None
    timestamp_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    def compute_implementation_shortfall(self) -> Optional[float]:
        """Implementation shortfall = (actual - expected) / expected for entry."""
        if self.expected_entry_price and self.actual_entry_price and self.expected_entry_price > 0:
            if self.side.upper() == "BUY":
                self.implementation_shortfall = (self.actual_entry_price - self.expected_entry_price) / self.expected_entry_price
            else:
                self.implementation_shortfall = (self.expected_entry_price - self.actual_entry_price) / self.expected_entry_price
            return self.implementation_shortfall
        return None

    def to_dict(self) -> dict:
        return {
            "execution_id": self.execution_id,
            "exchange": self.exchange,
            "symbol": self.symbol,
            "strategy_id": self.strategy_id,
            "order_type": self.order_type,
            "side": self.side,
            "qty": self.qty,
            "expected_entry_price": self.expected_entry_price,
            "actual_entry_price": self.actual_entry_price,
            "expected_exit_price": self.expected_exit_price,
            "actual_exit_price": self.actual_exit_price,
            "market_regime": self.market_regime,
            "trade_size_usd": self.trade_size_usd,
            "time_of_day": self.time_of_day,
            "volatility_regime": self.volatility_regime,
            "costs": self.costs.to_dict(),
            "implementation_shortfall": self.implementation_shortfall,
            "timestamp_ms": self.timestamp_ms,
        }


class ExecutionQualityAnalyzer:
    """Analyzes execution quality across multiple dimensions."""

    def __init__(self):
        self._records: list[ExecutionRecord] = []
        self._by_exchange: dict[str, list[ExecutionRecord]] = {}
        self._by_symbol: dict[str, list[ExecutionRecord]] = {}
        self._by_strategy: dict[str, list[ExecutionRecord]] = {}

    def record_execution(self, record: ExecutionRecord) -> None:
        """Record an execution for quality analysis."""
        self._records.append(record)
        self._by_exchange.setdefault(record.exchange, []).append(record)
        self._by_symbol.setdefault(record.symbol, []).append(record)
        self._by_strategy.setdefault(record.strategy_id, []).append(record)
        record.compute_implementation_shortfall()

    def get_summary(self) -> dict:
        """Get overall execution quality summary."""
        if not self._records:
            return {"total_executions": 0, "live_authorized": LIVE_AUTHORIZED}
        total_gross = sum(r.costs.gross_pnl for r in self._records)
        total_costs = sum(r.costs.total_costs for r in self._records)
        total_net = sum(r.costs.net_pnl for r in self._records)
        avg_slippage = sum(r.costs.slippage_cost for r in self._records) / len(self._records)
        avg_shortfall = [r.implementation_shortfall for r in self._records if r.implementation_shortfall is not None]
        return {
            "total_executions": len(self._records),
            "total_gross_pnl": round(total_gross, 6),
            "total_costs": round(total_costs, 6),
            "total_net_pnl": round(total_net, 6),
            "avg_slippage_cost": round(avg_slippage, 6),
            "avg_implementation_shortfall": round(sum(avg_shortfall) / len(avg_shortfall), 6) if avg_shortfall else None,
            "live_authorized": LIVE_AUTHORIZED,
        }

    def get_by_exchange(self, exchange: str) -> dict:
        records = self._by_exchange.get(exchange, [])
        return self._aggregate(records, "exchange", exchange)

    def get_by_symbol(self, symbol: str) -> dict:
        records = self._by_symbol.get(symbol, [])
        return self._aggregate(records, "symbol", symbol)

    def get_by_strategy(self, strategy_id: str) -> dict:
        records = self._by_strategy.get(strategy_id, [])
        return self._aggregate(records, "strategy", strategy_id)

    def _aggregate(self, records: list[ExecutionRecord], dim: str, value: str) -> dict:
        if not records:
            return {dim: value, "count": 0, "live_authorized": LIVE_AUTHORIZED}
        return {
            dim: value,
            "count": len(records),
            "total_gross_pnl": round(sum(r.costs.gross_pnl for r in records), 6),
            "total_costs": round(sum(r.costs.total_costs for r in records), 6),
            "total_net_pnl": round(sum(r.costs.net_pnl for r in records), 6),
            "avg_slippage_bps": round(sum(r.costs.slippage_cost for r in records) / len(records), 6),
            "live_authorized": LIVE_AUTHORIZED,
        }

    def get_breakdown_by_dimension(self, dimension: str) -> dict:
        """Break down execution quality by a dimension (exchange, symbol, strategy, order_type, regime, size, time, volatility)."""
        groups: dict[str, list[ExecutionRecord]] = {}
        for r in self._records:
            key = getattr(r, dimension, "unknown") or "unknown"
            groups.setdefault(str(key), []).append(r)

        result = {}
        for key, recs in groups.items():
            result[key] = {
                "count": len(recs),
                "total_gross_pnl": round(sum(r.costs.gross_pnl for r in recs), 6),
                "total_net_pnl": round(sum(r.costs.net_pnl for r in recs), 6),
                "avg_cost_per_trade": round(sum(r.costs.total_costs for r in recs) / len(recs), 6),
            }
        return result

    def get_all_records(self) -> list[dict]:
        return [r.to_dict() for r in self._records]

    def get_stats(self) -> dict:
        return {
            "total_records": len(self._records),
            "exchanges": list(self._by_exchange.keys()),
            "symbols": list(self._by_symbol.keys()),
            "strategies": list(self._by_strategy.keys()),
            "summary": self.get_summary(),
            "live_authorized": LIVE_AUTHORIZED,
        }
