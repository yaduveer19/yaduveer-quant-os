"""Alpha Supervisor — Autonomous Quant Research Engine."""

from __future__ import annotations

import hashlib, json, time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import DATA_DIR, now_ms

ALPHA_SUPERVISOR_VERSION = "alpha_supervisor_v1"
EXPERIMENT_DIR = DATA_DIR / "research" / "experiments"
DEFAULT_STARTING_EQUITY = 100.0
TARGET_EQUITY = 1_000_000.0

@dataclass
class Hypothesis:
    id: str
    description: str
    mathematical_domain: str
    expected_edge: float
    required_data: List[str]
    validation_criteria: str
    created_at_ms: int = field(default_factory=now_ms)
    status: str = "proposed"
    dataset_checksum: Optional[str] = None
    result: Optional[dict] = None

    def to_dict(self):
        return {"id": self.id, "description": self.description,
                "mathematical_domain": self.mathematical_domain,
                "expected_edge": self.expected_edge, "required_data": self.required_data,
                "validation_criteria": self.validation_criteria, "status": self.status}

@dataclass
class ExperimentRecord:
    experiment_id: str
    hypothesis_id: str
    strategy_family: str
    dataset_checksum: str
    config: dict
    train_metrics: dict
    val_metrics: dict
    test_metrics: dict
    out_of_sample_metrics: Optional[dict]
    status: str
    promotion_decision: Optional[str] = None
    promoted_at_ms: Optional[int] = None
    created_at_ms: int = field(default_factory=now_ms)

class AlphaSupervisor:
    def __init__(self, starting_equity=DEFAULT_STARTING_EQUITY,
                 target_equity=TARGET_EQUITY, mode="research"):
        self.starting_equity = starting_equity
        self.target_equity = target_equity
        self.mode = mode
        self.hypotheses: Dict[str, Hypothesis] = {}
        self.experiments: Dict[str, ExperimentRecord] = {}
        self.promotion_count = 0
        self.rejection_count = 0
        self.version = ALPHA_SUPERVISOR_VERSION

    def propose_hypothesis(self, description, mathematical_domain, expected_edge,
                           required_data, validation_criteria):
        hid = hashlib.sha256(f"{description}{mathematical_domain}{time.time()}".encode()).hexdigest()[:16].upper()
        h = Hypothesis(id=hid, description=description, mathematical_domain=mathematical_domain,
                       expected_edge=expected_edge, required_data=required_data,
                       validation_criteria=validation_criteria)
        self.hypotheses[hid] = h
        return h

    def get_hypothesis(self, hid):
        return self.hypotheses.get(hid)

    def list_hypotheses(self):
        return sorted(self.hypotheses.values(), key=lambda h: h.created_at_ms)

    def compute_required_growth(self, starting_equity, target_equity, n_periods):
        if starting_equity <= 0 or target_equity <= 0 or n_periods <= 0:
            return {"ok": False, "reason": "INVALID_INPUTS"}
        multiple = target_equity / starting_equity
        r = multiple ** (1.0 / n_periods) - 1.0
        return {"ok": True, "starting_equity": starting_equity, "target_equity": target_equity,
                "n_periods": n_periods, "multiple": multiple,
                "required_return_per_period": r,
                "required_daily_growth": r,
                "required_weekly_growth": (1+r)**5 - 1,
                "required_monthly_growth": (1+r)**21 - 1,
                "required_per_trade_growth": r}

    def snapshot(self):
        return {"version": self.version, "mode": self.mode,
                "starting_equity": self.starting_equity, "target_equity": self.target_equity,
                "hypothesis_count": len(self.hypotheses), "experiment_count": len(self.experiments),
                "promotion_count": self.promotion_count, "rejection_count": self.rejection_count}

__all__ = ["AlphaSupervisor", "Hypothesis", "ExperimentRecord", "ALPHA_SUPERVISOR_VERSION"]