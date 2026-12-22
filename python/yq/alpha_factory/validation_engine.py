"""Validation Engine — Robust validation for strategy candidates."""

from __future__ import annotations

import math, random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

VALIDATION_ENGINE_VERSION = "validation_engine_v1"

@dataclass
class ValidationResult:
    strategy_id: str
    validation_method: str
    passed: bool
    metrics: dict
    reasons: List[str] = field(default_factory=list)
    created_at_ms: int = field(default_factory=now_ms)

    def to_dict(self):
        return {"strategy_id": self.strategy_id, "validation_method": self.validation_method,
                "passed": self.passed, "metrics": self.metrics, "reasons": self.reasons,
                "created_at_ms": self.created_at_ms}

class ValidationEngine:
    def __init__(self, version=VALIDATION_ENGINE_VERSION):
        self.version = version

    def chronological_split(self, n_samples, train_frac=0.6, val_frac=0.2,
                            purge_bars=5, embargo_bars=5):
        train_end = int(n_samples * train_frac) - purge_bars
        val_start = train_end + purge_bars + embargo_bars
        val_end = int(n_samples * (train_frac + val_frac)) + purge_bars + embargo_bars
        test_start = val_end + purge_bars + embargo_bars
        return {"train": list(range(0, train_end)), "val": list(range(val_start, val_end)),
                "test": list(range(test_start, n_samples)), "purge_bars": purge_bars,
                "embargo_bars": embargo_bars}

    def purged_walk_forward(self, n_samples, n_folds=5, min_train_bars=50,
                            purge_bars=5, embargo_bars=5, expanding=True):
        folds = []
        fold_size = (n_samples - min_train_bars) // n_folds
        if fold_size < 10:
            return folds
        for i in range(n_folds):
            train_end = min_train_bars + i * fold_size
            test_start = train_end + purge_bars + embargo_bars
            test_end = min(n_samples, test_start + fold_size)
            if test_end - test_start < 10:
                continue
            train_start = 0 if expanding else max(0, train_end - min_train_bars)
            folds.append({"fold": i+1, "train": list(range(train_start, train_end - purge_bars)),
                         "test": list(range(test_start, test_end))})
        return folds

    def bootstrap_ci(self, data, n_boot=1000, seed=42, stat="mean", ci_level=0.95):
        if len(data) < 3:
            return {"ok": False, "reason": "insufficient_data"}
        rng = random.Random(seed)
        n = len(data)
        stats = []
        for _ in range(n_boot):
            sample = [data[rng.randrange(n)] for _ in range(n)]
            stats.append(sum(sample) / n if stat == "mean" else sorted(sample)[n//2])
        stats.sort()
        alpha = 1 - ci_level
        lower_idx = int(alpha / 2 * n_boot)
        upper_idx = int((1 - alpha / 2) * n_boot)
        return {"ok": True, "stat": stat, "mean": sum(stats)/len(stats),
                "ci_lower": stats[lower_idx], "ci_upper": stats[upper_idx], "n_boot": n_boot}

    def monte_carlo_validation(self, trades, n_simulations=1000, seed=42, ruin_threshold=0.01):
        if len(trades) < 5:
            return {"ok": False, "reason": "insufficient_trades"}
        rng = random.Random(seed)
        n = len(trades)
        finals, ruins, max_dds = [], 0, []
        for _ in range(n_simulations):
            eq, peak, mdd = 1.0, 1.0, 0.0
            for _ in range(n):
                eq *= (1 + trades[rng.randrange(n)])
                peak = max(peak, eq)
                if peak > 0:
                    mdd = max(mdd, (peak - eq) / peak)
                if eq < ruin_threshold:
                    break
            finals.append(eq)
            max_dds.append(mdd)
            if eq < ruin_threshold:
                ruins += 1
        finals.sort()
        max_dds.sort()
        return {"ok": True, "n_simulations": n_simulations, "p_ruin": ruins / n_simulations,
                "median_final": finals[n_simulations//2], "p05_final": finals[int(0.05*n_simulations)],
                "p95_final": finals[int(0.95*n_simulations)], "median_max_dd": max_dds[n_simulations//2],
                "p95_max_dd": max_dds[int(0.95*n_simulations)]}

    def multiple_testing_correction(self, p_values, method="bonferroni"):
        if not p_values:
            return {"ok": False, "reason": "no_p_values"}
        if method == "bonferroni":
            corrected = [min(p * len(p_values), 1.0) for p in p_values]
        elif method == "benjamini_hochberg":
            sorted_p = sorted(enumerate(p_values), key=lambda x: x[1])
            corrected = [0.0] * len(p_values)
            for i, (idx, p) in enumerate(sorted_p):
                corrected[idx] = min(p * len(p_values) / (i + 1), 1.0)
        else:
            corrected = p_values
        return {"ok": True, "method": method, "original": p_values, "corrected": corrected,
                "significant_count": sum(1 for p in corrected if p < 0.05)}

    def validate_strategy(self, strategy_id, train_metrics, val_metrics, test_metrics, min_trades=30):
        reasons = []
        passed = True
        n_trades = test_metrics.get("trades", 0)
        if n_trades < min_trades:
            reasons.append(f"insufficient_trades ({n_trades} < {min_trades})")
            passed = False
        exp = test_metrics.get("expectancy_net_usd", 0)
        if exp is None or exp <= 0:
            reasons.append("non_positive_expectancy")
            passed = False
        pf = test_metrics.get("profit_factor_net")
        if pf is None or pf <= 1.0:
            reasons.append("profit_factor_le_1")
            passed = False
        mdd = test_metrics.get("max_drawdown_pct", 100)
        if mdd is not None and mdd > 25.0:
            reasons.append(f"excessive_drawdown ({mdd:.1f}%)")
            passed = False
        return ValidationResult(strategy_id=strategy_id, validation_method="comprehensive",
                               passed=passed, metrics=test_metrics, reasons=reasons)

__all__ = ["ValidationEngine", "ValidationResult", "VALIDATION_ENGINE_VERSION"]