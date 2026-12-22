"""Drawdown Model — Models drawdown distributions and recovery."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

DRAWDOWN_MODEL_VERSION = "drawdown_model_v1"

@dataclass
class DrawdownResult:
    max_drawdown: float
    max_drawdown_duration: int
    recovery_factor: float
    ulcer_index: float
    drawdown_series: List[float] = field(default_factory=list)

    def to_dict(self):
        return {"max_drawdown": self.max_drawdown, "max_drawdown_duration": self.max_drawdown_duration,
                "recovery_factor": self.recovery_factor, "ulcer_index": self.ulcer_index,
                "drawdown_series_length": len(self.drawdown_series)}

class DrawdownModel:
    def __init__(self, version=DRAWDOWN_MODEL_VERSION):
        self.version = version

    def compute_drawdown_series(self, equity_curve):
        drawdowns = []
        peak = equity_curve[0] if equity_curve else 0
        for eq in equity_curve:
            peak = max(peak, eq)
            dd = (peak - eq) / peak if peak > 0 else 0
            drawdowns.append(dd)
        return drawdowns

    def max_drawdown(self, equity_curve):
        if not equity_curve:
            return 0.0
        peak = equity_curve[0]
        mdd = 0.0
        for eq in equity_curve:
            peak = max(peak, eq)
            if peak > 0:
                mdd = max(mdd, (peak - eq) / peak)
        return mdd

    def max_drawdown_duration(self, equity_curve):
        if not equity_curve:
            return 0
        peak = equity_curve[0]
        peak_idx = 0
        mdd_duration = 0
        for i, eq in enumerate(equity_curve):
            if eq >= peak:
                peak = eq
                peak_idx = i
            else:
                current_duration = i - peak_idx
                mdd_duration = max(mdd_duration, current_duration)
        return mdd_duration

    def ulcer_index(self, equity_curve):
        dd_series = self.compute_drawdown_series(equity_curve)
        if not dd_series:
            return 0.0
        return math.sqrt(sum(dd**2 for dd in dd_series) / len(dd_series))

    def recovery_factor(self, total_return, max_drawdown):
        if max_drawdown == 0:
            return float("inf") if total_return > 0 else 0.0
        return total_return / max_drawdown

    def analyze(self, equity_curve, starting_equity):
        dd_series = self.compute_drawdown_series(equity_curve)
        mdd = self.max_drawdown(equity_curve)
        duration = self.max_drawdown_duration(equity_curve)
        ui = self.ulcer_index(equity_curve)
        final_eq = equity_curve[-1] if equity_curve else starting_equity
        total_return = final_eq / starting_equity - 1.0 if starting_equity > 0 else 0.0
        rf = self.recovery_factor(total_return, mdd)
        return DrawdownResult(max_drawdown=mdd, max_drawdown_duration=duration,
                             recovery_factor=rf, ulcer_index=ui, drawdown_series=dd_series)

__all__ = ["DrawdownModel", "DrawdownResult", "DRAWDOWN_MODEL_VERSION"]