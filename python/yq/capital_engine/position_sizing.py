"""Position Sizing — Fractional Kelly and fixed fractional position sizing."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

POSITION_SIZING_VERSION = "position_sizing_v1"

@dataclass
class PositionSizingResult:
    strategy_id: str
    risk_per_trade_pct: float
    trade_qty: float
    trade_notional: float
    margin_required: float
    expected_pnl: float

    def to_dict(self):
        return {"strategy_id": self.strategy_id, "risk_per_trade_pct": self.risk_per_trade_pct,
                "trade_qty": self.trade_qty, "trade_notional": self.trade_notional,
                "margin_required": self.margin_required, "expected_pnl": self.expected_pnl}

class PositionSizingEngine:
    def __init__(self, version=POSITION_SIZING_VERSION):
        self.version = version

    def fixed_fractional(self, starting_equity, risk_pct_per_trade, entry_price, stop_distance):
        risk_amount = starting_equity * risk_pct_per_trade / 100.0
        qty = risk_amount / stop_distance if stop_distance > 0 else 0.0
        notional = qty * entry_price if entry_price > 0 else 0.0
        return PositionSizingResult(strategy_id="fixed_fractional", risk_per_trade_pct=risk_pct_per_trade,
                                   trade_qty=qty, trade_notional=notional, margin_required=notional, expected_pnl=0.0)

    def kelly_fraction(self, win_probability, avg_win, avg_loss):
        if avg_loss <= 0 or win_probability <= 0 or win_probability >= 1.0:
            return None
        b = avg_win / avg_loss
        if b <= 0:
            return None
        kf = win_probability - (1.0 - win_probability) / b
        return max(0.0, min(1.0, kf))

    def fractional_kelly(self, win_probability, avg_win, avg_loss, kelly_fraction=0.25):
        kf = self.kelly_fraction(win_probability, avg_win, avg_loss)
        effective_kf = kf * kelly_fraction if kf is not None else 0.0
        return PositionSizingResult(strategy_id="fractional_kelly", risk_per_trade_pct=effective_kf * 100.0,
                                   trade_qty=0.0, trade_notional=0.0, margin_required=0.0, expected_pnl=0.0)

__all__ = ["PositionSizingEngine", "PositionSizingResult", "POSITION_SIZING_VERSION"]