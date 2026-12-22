"""Experiment Runner — Runs experiments and records results."""

from __future__ import annotations

import json, hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core import now_ms
from .contracts import make_provenance, compute_checksum

EXPERIMENT_RUNNER_VERSION = "experiment_runner_v1"

@dataclass
class ExperimentResult:
    experiment_id: str
    hypothesis_id: str
    strategy_family: str
    config: dict
    train_metrics: dict
    val_metrics: dict
    test_metrics: dict
    out_of_sample_metrics: Optional[dict]
    dataset_checksum: str
    status: str
    provenance: dict = field(default_factory=dict)
    created_at_ms: int = field(default_factory=now_ms)

    def to_dict(self):
        return {"experiment_id": self.experiment_id, "hypothesis_id": self.hypothesis_id,
                "strategy_family": self.strategy_family, "config": self.config,
                "train_metrics": self.train_metrics, "val_metrics": self.val_metrics,
                "test_metrics": self.test_metrics, "out_of_sample_metrics": self.out_of_sample_metrics,
                "dataset_checksum": self.dataset_checksum, "status": self.status,
                "provenance": self.provenance, "created_at_ms": self.created_at_ms}

class ExperimentRunner:
    def __init__(self, version=EXPERIMENT_RUNNER_VERSION):
        self.version = version

    def run_experiment(self, experiment_id, hypothesis_id, strategy_family, dataset,
                       dataset_checksum, config, seed=42):
        from .research import run_experiment as research_runner
        result = research_runner(strategy_family=strategy_family, dataset=dataset,
                                dataset_checksum=dataset_checksum, config=config, seed=seed)
        exp_result = ExperimentResult(experiment_id=experiment_id, hypothesis_id=hypothesis_id,
            strategy_family=strategy_family, config=config,
            train_metrics=result.get("record", {}).get("eval_results", {}),
            val_metrics={}, test_metrics={}, out_of_sample_metrics=None,
            dataset_checksum=dataset_checksum,
            status="completed" if result.get("ok") else "failed",
            provenance=make_provenance(venue="RESEARCH", symbol="MULTI", source=f"alpha_factory_{strategy_family}"))
        return {"ok": True, "experiment_result": exp_result, "raw_result": result}

    def persist_result(self, result, directory=None):
        root = directory or Path(".")
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"result-{result.experiment_id}.json"
        path.write_text(json.dumps(result.to_dict(), indent=2, default=str), encoding="utf-8")
        return path

__all__ = ["ExperimentRunner", "ExperimentResult", "EXPERIMENT_RUNNER_VERSION"]