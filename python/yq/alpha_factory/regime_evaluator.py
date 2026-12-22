"""Regime Evaluator — Evaluates strategy performance across market regimes."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

REGIME_EVALUATOR_VERSION = "regime_evaluator_v1"

@dataclass
class RegimeResult:
    regime: str
    n_samples: int
    mean_return: float
    volatility: float
    sharpe: float
    win_rate: float
    max_drawdown: float
    passed: bool

    def to_dict(self):
        return {"regime": self.regime, "n_samples": self.n_samples, "mean_return": self.mean_return,
                "volatility": self.volatility, "sharpe": self.sharpe, "win_rate": self.win_rate,
                "max_drawdown": self.max_drawdown, "passed": self.passed}

class RegimeEvaluator:
    def __init__(self, version=REGIME_EVALUATOR_VERSION):
        self.version = version

    def classify_regime(self, returns, lookback=20):
        regimes = []
        for i in range(len(returns)):
            if i < lookback:
                regimes.append("unknown")
                continue
            window = returns[i-lookback+1:i+1]
            vol = math.sqrt(sum(r**2 for r in window) / len(window))
            regimes.append("high_vol" if vol > 0.03 else ("medium_vol" if vol > 0.01 else "low_vol"))
        return regimes

    def evaluate_regime_performance(self, returns, regime_labels, min_sharpe=0.5):
        if len(returns) != len(regime_labels):
            return {"ok": False, "reason": "length_mismatch"}
        regimes = set(regime_labels)
        results = {}
        for regime in regimes:
            regime_rets = [r for r, reg in zip(returns, regime_labels) if reg == regime]
            if len(regime_rets) < 5:
                results[regime] = {"ok": False, "reason": "insufficient_samples"}
                continue
            mean_ret = sum(regime_rets) / len(regime_rets)
            var = sum((r - mean_ret)**2 for r in regime_rets) / len(regime_rets)
            std = math.sqrt(var) if var > 0 else 0
            sharpe = (mean_ret / std) * math.sqrt(252) if std > 0 else 0
            win_rate = sum(1 for r in regime_rets if r > 0) / len(regime_rets)
            peak, eq, mdd = 1.0, 1.0, 0.0
            for r in regime_rets:
                eq *= (1 + r)
                peak = max(peak, eq)
                if peak > 0:
                    mdd = max(mdd, (peak - eq) / peak)
            results[regime] = {"ok": sharpe >= min_sharpe, "n_samples": len(regime_rets),
                               "mean_return": mean_ret, "volatility": std, "sharpe": sharpe,
                               "win_rate": win_rate, "max_drawdown": mdd}
        all_ok = all(r.get("ok", False) for r in results.values())
        return {"ok": all_ok, "regimes": results, "num_regimes": len(regimes)}

    def detect_regime_transition(self, returns, lookback=20):
        regimes = self.classify_regime(returns, lookback)
        transitions = []
        for i in range(1, len(regimes)):
            if regimes[i] != regimes[i-1] and regimes[i] != "unknown" and regimes[i-1] != "unknown":
                transitions.append({"index": i, "from": regimes[i-1], "to": regimes[i]})
        return transitions

    def get_regime_distribution(self, regime_labels):
        from collections import Counter
        counts = Counter(regime_labels)
        total = len(regime_labels)
        return {"counts": dict(counts), "percentages": {k: v/total*100 for k,v in counts.items()},
                "total": total, "num_regimes": len(counts)}

__all__ = ["RegimeEvaluator", "RegimeResult", "REGIME_EVALUATOR_VERSION"]