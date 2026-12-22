"""Uncertainty Model — Models uncertainty in capital projections."""

from __future__ import annotations

import math, random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

UNCERTAINTY_MODEL_VERSION = "uncertainty_model_v1"

@dataclass
class UncertaintyResult:
    point_estimate: float
    lower_bound: float
    upper_bound: float
    confidence_level: float
    standard_error: float

    def to_dict(self):
        return {"point_estimate": self.point_estimate, "lower_bound": self.lower_bound,
                "upper_bound": self.upper_bound, "confidence_level": self.confidence_level,
                "standard_error": self.standard_error}

class UncertaintyModel:
    def __init__(self, version=UNCERTAINTY_MODEL_VERSION):
        self.version = version

    def confidence_interval(self, data, confidence_level=0.95, n_boot=1000, seed=42):
        if len(data) < 3:
            return UncertaintyResult(point_estimate=sum(data)/len(data) if data else 0,
                                    lower_bound=0, upper_bound=0, confidence_level=confidence_level, standard_error=0)
        rng = random.Random(seed)
        n = len(data)
        stats = [sum(data[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot)]
        stats.sort()
        alpha = 1 - confidence_level
        lower_idx = int(alpha / 2 * n_boot)
        upper_idx = int((1 - alpha / 2) * n_boot)
        se = math.sqrt(sum((s - sum(stats)/len(stats))**2 for s in stats) / len(stats))
        return UncertaintyResult(point_estimate=sum(stats)/len(stats), lower_bound=stats[lower_idx],
                                upper_bound=stats[upper_idx], confidence_level=confidence_level, standard_error=se)

    def volatility_clustering_adjustment(self, returns, window=20):
        if len(returns) < window:
            return {"ok": False, "reason": "insufficient_data"}
        vol_series = []
        for i in range(window, len(returns)):
            window_rets = returns[i-window:i]
            var = sum(r**2 for r in window_rets) / len(window_rets)
            vol_series.append(math.sqrt(var))
        if not vol_series:
            return {"ok": False, "reason": "no_vol_series"}
        mean_vol = sum(vol_series) / len(vol_series)
        vol_lag1 = vol_series[1:]
        vol_lag0 = vol_series[:-1]
        n = len(vol_lag0)
        cov = sum((vol_lag0[i] - mean_vol) * (vol_lag1[i] - mean_vol) for i in range(n))
        var = sum((v - mean_vol)**2 for v in vol_series) / len(vol_series)
        autocorr = cov / (n * var) if var > 0 else 0
        return {"ok": True, "volatility_autocorrelation": autocorr,
                "clustering_detected": autocorr > 0.3, "mean_volatility": mean_vol,
                "vol_series_length": len(vol_series)}

__all__ = ["UncertaintyModel", "UncertaintyResult", "UNCERTAINTY_MODEL_VERSION"]