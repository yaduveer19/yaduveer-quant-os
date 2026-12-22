"""Task Planner for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple



@dataclass
class ExecutionPlan:
    """An execution plan."""
    plan_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    goal_id: str = ""
    tasks: List[Dict[str, Any]] = field(default_factory=list)
    status: str = "pending"
    created_at: float = field(default_factory=time.time)
    completed_at: Optional[float] = None


class PlanStatus(Enum):
    """Status of an execution plan."""
    PENDING = "pending"
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class TaskPlanner:
    """Plans and tracks execution of tasks."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.plans: Dict[str, ExecutionPlan] = {}
        self.audit_trail: List[Dict[str, Any]] = []

    def create_plan(self, goal_id: str, tasks: List[Dict[str, Any]]) -> ExecutionPlan:
        """Create an execution plan for a goal."""
        plan = ExecutionPlan(goal_id=goal_id, tasks=tasks)
        self.plans[plan.plan_id] = plan
        self._log_audit("create_plan", {"plan_id": plan.plan_id, "task_count": len(tasks)})
        return plan

    def update_plan(self, plan_id: str, status: str = None, completed_tasks: List[str] = None) -> Optional[ExecutionPlan]:
        """Update a plan's status."""
        plan = self.plans.get(plan_id)
        if not plan:
            return None
        if status:
            plan.status = status
        if completed_tasks:
            plan.completed_at = time.time()
        self._log_audit("update_plan", {"plan_id": plan_id})
        return plan

    def get_plan(self, plan_id: str) -> Optional[ExecutionPlan]:
        """Get a plan by ID."""
        return self.plans.get(plan_id)

    def get_all_plans(self) -> List[ExecutionPlan]:
        """Get all plans."""
        return list(self.plans.values())

    def _log_audit(self, action: str, details: Dict[str, Any]) -> None:
        """Log an audit entry."""
        entry = {
            "timestamp": time.time(),
            "action": action,
            "details": details,
        }
        self.audit_trail.append(entry)
        if len(self.audit_trail) > 1000:
            self.audit_trail = self.audit_trail[-500:]