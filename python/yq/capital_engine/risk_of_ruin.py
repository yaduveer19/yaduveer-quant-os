"""Risk of Ruin — Calculates probability of capital depletion."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

RISK_OF_RUIN_VERSION = "risk_of_ruin_v1"

@dataclass
class RiskOfRuinResult:
    win_probability: float
    loss_probability: float
    risk_per_trade: float
    reward_per_trade: float
    risk_of_ruin: float
    expected_number_of_trades: Optional[float]
    max_drawdown_expected: float

    def to_dict(self):
        return {"win_probability": self.win_probability, "loss_probability": self.loss_probability,
                "risk_per_trade": self.risk_per_trade, "reward_per_trade": self.reward_per_trade,
                "risk_of_ruin": self.risk_of_ruin, "expected_number_of_trades": self.expected_number_of_trades,
                "max_drawdown_expected": self.max_drawdown_expected}

class RiskOfRuinEngine:
    def __init__(self, version=RISK_OF_RUIN_VERSION):
        self.version = version

    def gambler_ruin(self, win_probability, risk_per_trade, starting_capital, ruin_threshold=0.01):
        loss_probability = 1.0 - win_probability
        if win_probability <= loss_probability:
            ror = 1.0
        else:
            q_over_p = loss_probability / win_probability
            units = starting_capital / risk_per_trade
            ror = q_over_p ** units
        expected_trades = 1.0 / (2 * win_probability - 1) if win_probability > 0.5 else float("inf")
        return RiskOfRuinResult(win_probability=win_probability, loss_probability=loss_probability,
            risk_per_trade=risk_per_trade, reward_per_trade=risk_per_trade * (win_probability/loss_probability) if loss_probability > 0 else 0,
            risk_of_ruin=min(ror, 1.0), expected_number_of_trades=expected_trades, max_drawdown_expected=risk_per_trade * 2.5)

    def extended_risk_of_ruin(self, win_probability, avg_win, avg_loss, risk_per_trade, n_trades=1000, seed=42):
        import random
        rng = random.Random(seed)
        ruin_count = 0
        max_dd_list = []
        for _ in range(1000):
            equity, peak, mdd, ruined = 1.0, 1.0, 0.0, False
            for _ in range(n_trades):
                equity *= (1 + avg_win) if rng.random() < win_probability else (1 - avg_loss)
                peak = max(peak, equity)
                if peak > 0:
                    mdd = max(mdd, (peak - equity) / peak)
                if equity < 0.01:
                    ruined = True
                    break
            if ruined:
                ruin_count += 1
            max_dd_list.append(mdd)
        max_dd_list.sort()
        return {"risk_of_ruin": ruin_count / 1000, "median_max_drawdown": max_dd_list[500],
                "p95_max_drawdown": max_dd_list[950], "n_runs": 1000, "n_trades_per_run": n_trades}

    def drawdown_probability(self, win_probability, risk_per_trade, target_drawdown, n_trades=1000):
        """Probability of reaching a given drawdown level."""
        if win_probability <= 0.5:
            return 1.0
        ratio = (1 - win_probability) / win_probability
        units = target_drawdown / risk_per_trade
        return min(1.0, ratio ** units)

__all__ = ["RiskOfRuinEngine", "RiskOfRuinResult", "RISK_OF_RUIN_VERSION"]