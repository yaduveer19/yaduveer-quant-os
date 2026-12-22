"""Goal Manager for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple



@dataclass
class SystemGoal:
    """A system goal."""
    goal_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    description: str = ""
    priority: int = 0
    status: str = "active"
    progress: float = 0.0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


class GoalStatus(Enum):
    """Status of a goal."""
    ACTIVE = "active"
    COMPLETED = "completed"
    PAUSED = "paused"
    CANCELLED = "cancelled"


class GoalManager:
    """Manages system goals and tracks progress."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.goals: Dict[str, SystemGoal] = {}
        self.audit_trail: List[Dict[str, Any]] = []

    def add_goal(self, description: str, priority: int = 0) -> SystemGoal:
        """Add a new goal."""
        goal = SystemGoal(description=description, priority=priority)
        self.goals[goal.goal_id] = goal
        self._log_audit("add_goal", {"goal_id": goal.goal_id})
        return goal

    def update_goal(self, goal_id: str, progress: float = None, status: str = None) -> Optional[SystemGoal]:
        """Update a goal's progress or status."""
        goal = self.goals.get(goal_id)
        if not goal:
            return None
        if progress is not None:
            goal.progress = progress
        if status is not None:
            goal.status = status
        goal.updated_at = time.time()
        self._log_audit("update_goal", {"goal_id": goal_id})
        return goal

    def get_goal(self, goal_id: str) -> Optional[SystemGoal]:
        """Get a goal by ID."""
        return self.goals.get(goal_id)

    def get_all_goals(self) -> List[SystemGoal]:
        """Get all goals."""
        return list(self.goals.values())

    def get_active_goals(self) -> List[SystemGoal]:
        """Get all active goals."""
        return [g for g in self.goals.values() if g.status == "active"]

    def remove_goal(self, goal_id: str) -> bool:
        """Remove a goal."""
        if goal_id in self.goals:
            del self.goals[goal_id]
            self._log_audit("remove_goal", {"goal_id": goal_id})
            return True
        return False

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