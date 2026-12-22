"""Strategy Registry — Manages strategy candidates."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core import DATA_DIR, now_ms

STRATEGY_REGISTRY_VERSION = "strategy_registry_v1"
REGISTRY_DIR = DATA_DIR / "research" / "strategies"

@dataclass
class StrategyRecord:
    strategy_id: str
    name: str
    family: str
    parameters: dict
    features: List[str]
    status: str
    performance_history: List[dict] = field(default_factory=list)
    created_at_ms: int = field(default_factory=now_ms)
    updated_at_ms: int = field(default_factory=now_ms)

    def to_dict(self):
        return {"strategy_id": self.strategy_id, "name": self.name, "family": self.family,
                "parameters": self.parameters, "features": self.features, "status": self.status,
                "performance_history": self.performance_history, "created_at_ms": self.created_at_ms,
                "updated_at_ms": self.updated_at_ms}

class StrategyRegistry:
    def __init__(self, version=STRATEGY_REGISTRY_VERSION):
        self.version = version
        self.strategies: Dict[str, StrategyRecord] = {}
        REGISTRY_DIR.mkdir(parents=True, exist_ok=True)

    def register(self, strategy_id, name, family, parameters, features):
        record = StrategyRecord(strategy_id=strategy_id, name=name, family=family,
                                parameters=parameters, features=features, status="experimental")
        self.strategies[strategy_id] = record
        self._persist(record)
        return record

    def get(self, strategy_id):
        return self.strategies.get(strategy_id)

    def update_status(self, strategy_id, status):
        record = self.strategies.get(strategy_id)
        if record:
            record.status = status
            record.updated_at_ms = now_ms()
            self._persist(record)
        return record is not None

    def add_performance(self, strategy_id, metrics):
        record = self.strategies.get(strategy_id)
        if record:
            record.performance_history.append({"timestamp_ms": now_ms(), "metrics": metrics})
            record.updated_at_ms = now_ms()
            self._persist(record)
        return record is not None

    def list_by_status(self, status):
        return [s for s in self.strategies.values() if s.status == status]

    def _persist(self, record):
        path = REGISTRY_DIR / f"{record.strategy_id}.json"
        path.write_text(json.dumps(record.to_dict(), indent=2, default=str), encoding="utf-8")

__all__ = ["StrategyRegistry", "StrategyRecord", "STRATEGY_REGISTRY_VERSION"]