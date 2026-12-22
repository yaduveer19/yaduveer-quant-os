"""Feature Selection — Measures predictive information and selects features."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

FEATURE_SELECTION_VERSION = "feature_selection_v1"

@dataclass
class FeatureMetrics:
    feature_name: str
    information_coefficient: float
    mutual_information: float
    stability_score: float
    regime_dependence: float
    redundancy_score: float
    leakage_risk: float
    decay_rate: float
    distribution_shift: float

    def to_dict(self):
        return {"feature_name": self.feature_name, "information_coefficient": self.information_coefficient,
                "mutual_information": self.mutual_information, "stability_score": self.stability_score,
                "regime_dependence": self.regime_dependence, "redundancy_score": self.redundancy_score,
                "leakage_risk": self.leakage_risk, "decay_rate": self.decay_rate,
                "distribution_shift": self.distribution_shift}

class FeatureSelector:
    def __init__(self, version=FEATURE_SELECTION_VERSION):
        self.version = version

    def compute_ic(self, feature, target):
        if len(feature) != len(target) or len(feature) < 3:
            return 0.0
        n = len(feature)
        mean_f = sum(feature) / n
        mean_t = sum(target) / n
        cov = sum((f - mean_f) * (t - mean_t) for f, t in zip(feature, target))
        var_f = sum((f - mean_f)**2 for f in feature)
        var_t = sum((t - mean_t)**2 for t in target)
        denom = math.sqrt(var_f * var_t)
        return cov / denom if denom > 0 else 0.0

    def compute_stability(self, feature, window=20):
        if len(feature) < window * 2:
            return 0.0
        windows = [feature[i:i+window] for i in range(0, len(feature)-window, window)]
        if len(windows) < 2:
            return 1.0
        means = [sum(w)/len(w) for w in windows]
        mean_of_means = sum(means) / len(means)
        var_of_means = sum((m - mean_of_means)**2 for m in means) / len(means)
        std_of_means = math.sqrt(var_of_means)
        if mean_of_means == 0:
            return 1.0
        return max(0.0, 1.0 - std_of_means / (abs(mean_of_means) + 1e-8))

    def evaluate_feature(self, feature_name, feature, target):
        ic = self.compute_ic(feature, target)
        mi = abs(ic) * 0.5
        stability = self.compute_stability(feature)
        leakage = 0.0 if abs(ic) < 0.9 else 0.5
        return FeatureMetrics(feature_name=feature_name, information_coefficient=ic,
                              mutual_information=mi, stability_score=stability,
                              regime_dependence=abs(ic)*0.3, redundancy_score=0.0,
                              leakage_risk=leakage, decay_rate=0.01, distribution_shift=0.0)

    def select_features(self, features, target, min_ic=0.01, max_redundancy=0.8):
        selected = []
        for name, values in features.items():
            m = self.evaluate_feature(name, values, target)
            if abs(m.information_coefficient) >= min_ic and m.leakage_risk < 0.5:
                selected.append(name)
        return selected

    def detect_leakage(self, feature, target):
        ic = self.compute_ic(feature, target)
        risk = 1.0 if abs(ic) > 0.95 else (0.5 if abs(ic) > 0.8 else 0.0)
        return {"feature_ic": ic, "leakage_risk": risk, "likely_leakage": risk > 0.5}

__all__ = ["FeatureSelector", "FeatureMetrics", "FEATURE_SELECTION_VERSION"]