"""Alpha Memory — Persists research results and learns from failures."""

from __future__ import annotations

import json, hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core import now_ms

ALPHA_MEMORY_VERSION = "alpha_memory_v1"
MEMORY_DIR = Path("data/research/memory")

@dataclass
class MemoryEntry:
    entry_id: str
    entry_type: str  # hypothesis | experiment | failure | success | insight
    hypothesis_id: Optional[str] = None
    experiment_id: Optional[str] = None
    dataset_checksum: Optional[str] = None
    strategy_version: Optional[str] = None
    feature_version: Optional[str] = None
    parameters: Optional[dict] = None
    execution_assumptions: Optional[dict] = None
    validation_method: Optional[str] = None
    results: Optional[dict] = None
    confidence_intervals: Optional[dict] = None
    failure_reasons: Optional[List[str]] = None
    promotion_decision: Optional[str] = None
    content: str = ""
    created_at_ms: int = field(default_factory=now_ms)

    def to_dict(self):
        return {"entry_id": self.entry_id, "entry_type": self.entry_type,
                "hypothesis_id": self.hypothesis_id, "experiment_id": self.experiment_id,
                "dataset_checksum": self.dataset_checksum, "strategy_version": self.strategy_version,
                "feature_version": self.feature_version, "parameters": self.parameters,
                "execution_assumptions": self.execution_assumptions, "validation_method": self.validation_method,
                "results": self.results, "confidence_intervals": self.confidence_intervals,
                "failure_reasons": self.failure_reasons, "promotion_decision": self.promotion_decision,
                "content": self.content, "created_at_ms": self.created_at_ms}

    def save(self, root=MEMORY_DIR):
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"memory-{self.entry_id}.json"
        path.write_text(json.dumps(self.to_dict(), indent=2, default=str), encoding="utf-8")
        return path

class AlphaMemory:
    def __init__(self, version=ALPHA_MEMORY_VERSION):
        self.version = version
        self.entries: Dict[str, MemoryEntry] = {}

    def store(self, entry_type, content, hypothesis_id=None, experiment_id=None,
              dataset_checksum=None, strategy_version=None, feature_version=None,
              parameters=None, execution_assumptions=None, validation_method=None,
              results=None, confidence_intervals=None, failure_reasons=None,
              promotion_decision=None):
        entry_id = hashlib.sha256(f"{entry_type}{content}{now_ms()}".encode()).hexdigest()[:16].upper()
        entry = MemoryEntry(entry_id=entry_id, entry_type=entry_type,
                           hypothesis_id=hypothesis_id, experiment_id=experiment_id,
                           dataset_checksum=dataset_checksum, strategy_version=strategy_version,
                           feature_version=feature_version, parameters=parameters,
                           execution_assumptions=execution_assumptions, validation_method=validation_method,
                           results=results, confidence_intervals=confidence_intervals,
                           failure_reasons=failure_reasons, promotion_decision=promotion_decision,
                           content=content)
        self.entries[entry_id] = entry
        entry.save()
        return entry

    def get(self, entry_id):
        return self.entries.get(entry_id)

    def get_failures(self):
        return [e for e in self.entries.values() if e.entry_type == "failure"]

    def has_identical_failure(self, hypothesis_id, dataset_checksum, strategy_version, feature_version):
        return any(e.entry_type == "failure" and e.hypothesis_id == hypothesis_id and
                   e.dataset_checksum == dataset_checksum and e.strategy_version == strategy_version
                   and e.feature_version == feature_version
                   for e in self.entries.values())

    def summarize(self):
        by_type = {}
        for e in self.entries.values():
            by_type[e.entry_type] = by_type.get(e.entry_type, 0) + 1
        return {"total_entries": len(self.entries), "by_type": by_type}

__all__ = ["AlphaMemory", "MemoryEntry", "ALPHA_MEMORY_VERSION"]