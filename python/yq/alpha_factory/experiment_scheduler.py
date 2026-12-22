"""Experiment Scheduler — Schedules and prioritizes experiments."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

EXPERIMENT_SCHEDULER_VERSION = "experiment_scheduler_v1"

@dataclass
class ScheduledExperiment:
    experiment_id: str
    hypothesis_id: str
    priority: int = 5
    estimated_cost_ms: int = 1000
    estimated_memory_mb: int = 256
    dependencies: List[str] = field(default_factory=list)
    status: str = "queued"

    def to_dict(self):
        return {"experiment_id": self.experiment_id, "hypothesis_id": self.hypothesis_id,
                "priority": self.priority, "estimated_cost_ms": self.estimated_cost_ms,
                "estimated_memory_mb": self.estimated_memory_mb, "dependencies": self.dependencies,
                "status": self.status}

class ExperimentScheduler:
    def __init__(self, max_parallel=4, max_memory_mb=2048, version=EXPERIMENT_SCHEDULER_VERSION):
        self.max_parallel = max_parallel
        self.max_memory_mb = max_memory_mb
        self.version = version
        self.queue: List[ScheduledExperiment] = []

    def schedule(self, experiment):
        self.queue.append(experiment)
        return True

    def get_next_batch(self, available_memory_mb=2048):
        ready = [e for e in self.queue if e.status == "queued" and all(
            any(q.experiment_id == dep and q.status == "completed" for q in self.queue)
            for dep in e.dependencies)]
        ready.sort(key=lambda e: e.priority, reverse=True)
        batch = []
        current_memory = 0
        running_count = sum(1 for e in self.queue if e.status == "running")
        for exp in ready:
            if running_count + len(batch) >= self.max_parallel:
                break
            if current_memory + exp.estimated_memory_mb > available_memory_mb:
                continue
            batch.append(exp)
            current_memory += exp.estimated_memory_mb
        return batch

    def mark_running(self, experiment_id):
        for e in self.queue:
            if e.experiment_id == experiment_id:
                e.status = "running"
                return True
        return False

    def mark_completed(self, experiment_id):
        for e in self.queue:
            if e.experiment_id == experiment_id:
                e.status = "completed"
                return True
        return False

    def mark_failed(self, experiment_id):
        for e in self.queue:
            if e.experiment_id == experiment_id:
                e.status = "failed"
                return True
        return False

    def cancel(self, experiment_id):
        for e in self.queue:
            if e.experiment_id == experiment_id and e.status == "queued":
                e.status = "cancelled"
                return True
        return False

    def get_summary(self):
        by_status = {}
        for e in self.queue:
            by_status[e.status] = by_status.get(e.status, 0) + 1
        return {"total": len(self.queue), "by_status": by_status, "max_parallel": self.max_parallel}

__all__ = ["ExperimentScheduler", "ScheduledExperiment", "EXPERIMENT_SCHEDULER_VERSION"]