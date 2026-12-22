"""Robustness Engine — Tests strategy robustness across conditions."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

ROBUSTNESS_ENGINE_VERSION = "robustness_engine_v1"

@dataclass
class RobustnessResult:
    strategy_id: str
    test_type: str
    passed: bool
    metrics: dict
    reasons: List[str] = field(default_factory=list)
    created_at_ms: int = field(default_factory=now_ms)

    def to_dict(self):
        return {"strategy_id": self.strategy_id, "test_type": self.test_type,
                "passed": self.passed, "metrics": self.metrics, "reasons": self.reasons,
                "created_at_ms": self.created_at_ms}

class RobustnessEngine:
    def __init__(self, version=ROBUSTNESS_ENGINE_VERSION):
        self.version = version

    def parameter_sensitivity(self, base_params, param_ranges, evaluate_fn, threshold=0.5):
        results = []
        for param_name, values in param_ranges.items():
            for value in values:
                params = dict(base_params)
                params[param_name] = value
                try:
                    metrics = evaluate_fn(params)
                    results.append({"param": param_name, "value": value, "metrics": metrics,
                                    "passed": metrics.get("sharpe", 0) > threshold})
                except Exception as e:
                    results.append({"param": param_name, "value": value, "metrics": {},
                                    "passed": False, "error": str(e)})
        passed_count = sum(1 for r in results if r.get("passed"))
        return {"ok": True, "total_variants": len(results), "passed_count": passed_count,
                "pass_rate": passed_count / len(results) if results else 0, "results": results}

    def regime_stability(self, returns, regime_labels, min_sharpe=0.5):
        if len(returns) != len(regime_labels):
            return {"ok": False, "reason": "length_mismatch"}
        regimes = set(regime_labels)
        regime_results = {}
        for regime in regimes:
            regime_rets = [r for r, reg in zip(returns, regime_labels) if reg == regime]
            if len(regime_rets) < 10:
                regime_results[regime] = {"ok": False, "reason": "insufficient_samples"}
                continue
            mean_ret = sum(regime_rets) / len(regime_rets)
            var = sum((r - mean_ret)**2 for r in regime_rets) / len(regime_rets)
            std = math.sqrt(var) if var > 0 else 0
            sharpe = (mean_ret / std) * math.sqrt(252) if std > 0 else 0
            regime_results[regime] = {"ok": sharpe >= min_sharpe, "sharpe": sharpe,
                                    "n_samples": len(regime_rets), "mean_return": mean_ret}
        all_ok = all(r.get("ok", False) for r in regime_results.values())
        return {"ok": all_ok, "regimes": regime_results, "num_regimes": len(regimes)}

    def stress_test(self, returns, stress_scenarios):
        results = []
        for scenario in stress_scenarios:
            shock_factor = scenario.get("volatility_shock", 1.0)
            adjusted = [r * shock_factor for r in returns]
            mean_ret = sum(adjusted) / len(adjusted) if adjusted else 0
            var = sum((r - mean_ret)**2 for r in adjusted) / len(adjusted) if adjusted else 0
            std = math.sqrt(var) if var > 0 else 0
            survived = std < 0.5 and mean_ret > -0.1
            results.append({"scenario": scenario.get("name", "unknown"), "shock_factor": shock_factor,
                            "mean_return": mean_ret, "std": std, "survived": survived})
        all_survived = all(r.get("survived", False) for r in results)
        return {"ok": all_survived, "scenarios_tested": len(stress_scenarios),
                "survived_count": sum(1 for r in results if r.get("survived")), "results": results}

    def cross_symbol_test(self, symbols, evaluate_fn):
        results = {}
        for symbol in symbols:
            try:
                metrics = evaluate_fn(symbol)
                results[symbol] = {"ok": metrics.get("sharpe", 0) > 0.5, "metrics": metrics}
            except Exception as e:
                results[symbol] = {"ok": False, "error": str(e)}
        passed = sum(1 for r in results.values() if r.get("ok"))
        return {"ok": passed > 0, "passed_count": passed, "total_symbols": len(symbols), "results": results}

__all__ = ["RobustnessEngine", "RobustnessResult", "ROBUSTNESS_ENGINE_VERSION"]