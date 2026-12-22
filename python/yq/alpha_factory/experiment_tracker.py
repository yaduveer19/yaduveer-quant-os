"""Experiment Tracker — Persists and manages experiment records."""

from __future__ import annotations

import json, hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core import now_ms

EXPERIMENT_TRACKER_VERSION = "experiment_tracker_v1"
EXPERIMENT_DIR = Path("data/research/experiments")

@dataclass
class TrackedExperiment:
    experiment_id: str
    hypothesis_id: str
    dataset_checksum: str
    strategy_version: str
    feature_version: str
    parameters: dict
    execution_assumptions: dict
    validation_method: str
    results: dict
    confidence_intervals: Optional[dict] = None
    failure_reasons: Optional[List[str]] = None
    promotion_decision: Optional[str] = None
    created_at_ms: int = field(default_factory=now_ms)
    promoted_at_ms: Optional[int] = None

    def to_dict(self):
        return {"experiment_id": self.experiment_id, "hypothesis_id": self.hypothesis_id,
                "dataset_checksum": self.dataset_checksum, "strategy_version": self.strategy_version,
                "feature_version": self.feature_version, "parameters": self.parameters,
                "execution_assumptions": self.execution_assumptions, "validation_method": self.validation_method,
                "results": self.results, "confidence_intervals": self.confidence_intervals,
                "failure_reasons": self.failure_reasons, "promotion_decision": self.promotion_decision,
                "created_at_ms": self.created_at_ms, "promoted_at_ms": self.promoted_at_ms}

    def save(self, root=EXPERIMENT_DIR):
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"experiment-{self.experiment_id}.json"
        path.write_text(json.dumps(self.to_dict(), indent=2, default=str), encoding="utf-8")
        return path

class ExperimentTracker:
    def __init__(self, version=EXPERIMENT_TRACKER_VERSION):
        self.version = version
        self.records: Dict[str, TrackedExperiment] = {}

    def record(self, experiment):
        self.records[experiment.experiment_id] = experiment
        experiment.save()

    def get(self, experiment_id):
        return self.records.get(experiment_id)

    def check_duplicate(self, hypothesis_id, dataset_checksum, strategy_version):
        return any(e.hypothesis_id == hypothesis_id and e.dataset_checksum == dataset_checksum
                   and e.strategy_version == strategy_version for e in self.records.values())

    def update_promotion(self, experiment_id, decision):
        record = self.records.get(experiment_id)
        if record:
            record.promotion_decision = decision
            if decision == "promoted":
                record.promoted_at_ms = now_ms()
            record.save()
        return record is not None

__all__ = ["ExperimentTracker", "TrackedExperiment", "EXPERIMENT_TRACKER_VERSION"]