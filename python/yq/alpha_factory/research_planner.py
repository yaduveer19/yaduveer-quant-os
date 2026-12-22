"""Research Planner — Plans and schedules research tasks with dependency tracking."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

RESEARCH_PLANNER_VERSION = "research_planner_v1"

@dataclass
class ResearchTask:
    task_id: str
    task_type: str  # hypothesis_generation | data_verification | feature_discovery | strategy_generation | experiment_run | validation | promotion
    description: str
    dependencies: List[str] = field(default_factory=list)
    status: str = "pending"  # pending | running | completed | failed | skipped
    priority: int = 5  # 1-10, higher = more important
    estimated_cost_ms: int = 1000
    estimated_memory_mb: int = 256
    result: Optional[dict] = None
    created_at_ms: int = field(default_factory=now_ms)
    completed_at_ms: Optional[int] = None

    def to_dict(self):
        return {"task_id": self.task_id, "task_type": self.task_type, "description": self.description,
                "dependencies": self.dependencies, "status": self.status, "priority": self.priority,
                "estimated_cost_ms": self.estimated_cost_ms, "estimated_memory_mb": self.estimated_memory_mb,
                "result": self.result, "created_at_ms": self.created_at_ms, "completed_at_ms": self.completed_at_ms}

class ResearchPlanner:
    def __init__(self, version=RESEARCH_PLANNER_VERSION):
        self.version = version
        self.tasks: Dict[str, ResearchTask] = {}
        self.execution_order: List[str] = []

    def create_task(self, task_type, description, dependencies=None, priority=5,
                    estimated_cost_ms=1000, estimated_memory_mb=256):
        task_id = hashlib.sha256(f"{task_type}{description}{now_ms()}".encode()).hexdigest()[:16].upper()
        task = ResearchTask(task_id=task_id, task_type=task_type, description=description,
                           dependencies=dependencies or [], priority=priority,
                           estimated_cost_ms=estimated_cost_ms, estimated_memory_mb=estimated_memory_mb)
        self.tasks[task_id] = task
        return task

    def get_ready_tasks(self):
        ready = []
        for tid, task in self.tasks.items():
            if task.status != "pending":
                continue
            deps_met = all(
                self.tasks.get(dep) is not None and self.tasks[dep].status == "completed"
                for dep in task.dependencies)
            if deps_met:
                ready.append(task)
        ready.sort(key=lambda t: t.priority, reverse=True)
        return ready

    def mark_completed(self, task_id, result=None):
        task = self.tasks.get(task_id)
        if task:
            task.status = "completed"
            task.result = result
            task.completed_at_ms = now_ms()
            self.execution_order.append(task_id)
            return True
        return False

    def mark_failed(self, task_id, reason=None):
        task = self.tasks.get(task_id)
        if task:
            task.status = "failed"
            task.result = {"reason": reason}
            task.completed_at_ms = now_ms()
            return True
        return False

    def mark_running(self, task_id):
        task = self.tasks.get(task_id)
        if task:
            task.status = "running"
            return True
        return False

    def get_task(self, task_id):
        return self.tasks.get(task_id)

    def get_all_tasks(self):
        return list(self.tasks.values())

    def get_summary(self):
        by_status = {}
        for t in self.tasks.values():
            by_status[t.status] = by_status.get(t.status, 0) + 1
        return {"total": len(self.tasks), "by_status": by_status, "completed_order": self.execution_order}

    def build_pipeline(self):
        """Build a standard research pipeline with dependencies."""
        h = self.create_task("hypothesis_generation", "Generate research hypotheses", priority=9)
        d = self.create_task("data_verification", "Verify data availability and quality",
                             dependencies=[h.task_id], priority=8)
        f = self.create_task("feature_discovery", "Discover candidate features",
                             dependencies=[d.task_id], priority=7)
        s = self.create_task("strategy_generation", "Generate strategy candidates",
                             dependencies=[f.task_id], priority=6)
        e = self.create_task("experiment_run", "Run backtest experiments",
                             dependencies=[s.task_id], priority=5)
        v = self.create_task("validation", "Validate strategy candidates",
                             dependencies=[e.task_id], priority=4)
        p = self.create_task("promotion", "Evaluate promotion decisions",
                             dependencies=[v.task_id], priority=3)
        return {"hypothesis": h, "data": d, "features": f, "strategies": s,
                "experiments": e, "validation": v, "promotion": p}

__all__ = ["ResearchPlanner", "ResearchTask", "RESEARCH_PLANNER_VERSION"]