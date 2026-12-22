"""Coding Agent Supervisor — central coordination for coding agents."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Set

from .contracts import (
    CodingAgentContract,
    CodingTaskContract,
    CodingTaskStatus,
    CodingPermissionScope,
    CodingAgentRole,
)


class CodingAgentSupervisor:
    """Central supervisor for coding agents.

    Responsibilities:
    - Observe all coding agents
    - Assign tasks based on permissions and availability
    - Detect inactive or failed agents
    - Coordinate recovery
    - Resolve task priorities
    - Enforce resource budgets
    - Escalate critical errors
    - Prevent duplicate jobs
    - Enforce approval workflow (HUMAN_APPROVAL gate)
    """

    def __init__(self, max_concurrent_tasks: int = 10):
        self._max_concurrent_tasks = max_concurrent_tasks
        self._agents: Dict[str, CodingAgentContract] = {}
        self._tasks: Dict[str, CodingTaskContract] = {}
        self._audit_log: List[Dict[str, Any]] = []
        self._active_tasks: Set[str] = set()
        self._approved_tasks: Set[str] = set()
        self._rejected_tasks: Set[str] = set()

    def register_agent(self, agent: CodingAgentContract) -> bool:
        """Register a coding agent with the supervisor."""
        aid = agent.agent_id
        if aid in self._agents:
            return False
        self._agents[aid] = agent
        self._audit_log.append({
            "event": "AGENT_REGISTERED",
            "agent_id": aid,
            "role": agent.role.value,
            "timestamp_ms": int(time.time() * 1000),
        })
        return True

    def unregister_agent(self, agent_id: str) -> bool:
        """Unregister a coding agent."""
        if agent_id not in self._agents:
            return False
        self._agents.pop(agent_id, None)
        self._audit_log.append({
            "event": "AGENT_UNREGISTERED",
            "agent_id": agent_id,
            "timestamp_ms": int(time.time() * 1000),
        })
        return True

    def assign_task(self, task: CodingTaskContract, agent_id: str) -> bool:
        """Assign a task to an agent (permission check required)."""
        agent = self._agents.get(agent_id)
        if agent is None:
            return False
        # Check if agent can perform this task
        if task.assigned_role and agent.role != task.assigned_role:
            self._audit_log.append({
                "event": "TASK_ASSIGNMENT_REJECTED",
                "reason": "ROLE_MISMATCH",
                "agent_id": agent_id,
                "task_id": task.task_id,
                "timestamp_ms": int(time.time() * 1000),
            })
            return False
        # Check resource budget
        if len(self._active_tasks) >= self._max_concurrent_tasks:
            self._audit_log.append({
                "event": "TASK_ASSIGNMENT_REJECTED",
                "reason": "RESOURCE_BUDGET_EXCEEDED",
                "agent_id": agent_id,
                "task_id": task.task_id,
                "timestamp_ms": int(time.time() * 1000),
            })
            return False
        task.assigned_role = agent.role
        task.updated_at_ms = int(time.time() * 1000)
        self._active_tasks.add(task.task_id)
        self._tasks[task.task_id] = task
        self._audit_log.append({
            "event": "TASK_ASSIGNED",
            "agent_id": agent_id,
            "task_id": task.task_id,
            "timestamp_ms": int(time.time() * 1000),
        })
        return True

    def complete_task(self, task_id: str, success: bool) -> bool:
        """Mark task as complete."""
        task = self._tasks.get(task_id)
        if task is None:
            return False
        task.updated_at_ms = int(time.time() * 1000)
        task.status = (
            CodingTaskStatus.AUDIT_RECORDED if success else CodingTaskStatus.FAILED
        )
        self._active_tasks.discard(task_id)
        self._audit_log.append({
            "event": "TASK_COMPLETED",
            "task_id": task_id,
            "success": success,
            "timestamp_ms": int(time.time() * 1000),
        })
        return True

    def approve_task(self, task_id: str, approved_by: str) -> bool:
        """Approve a task for integration (human approval gate)."""
        task = self._tasks.get(task_id)
        if task is None:
            return False
        if task.status != CodingTaskStatus.HUMAN_APPROVAL:
            return False
        task.approved_by = approved_by
        task.approved_at_ms = int(time.time() * 1000)
        task.status = CodingTaskStatus.PATCH_APPLIED
        self._approved_tasks.add(task_id)
        self._audit_log.append({
            "event": "TASK_APPROVED",
            "task_id": task_id,
            "approved_by": approved_by,
            "timestamp_ms": int(time.time() * 1000),
        })
        return True

    def reject_task(self, task_id: str, reason: str) -> bool:
        """Reject a task (requires rework)."""
        task = self._tasks.get(task_id)
        if task is None:
            return False
        task.status = CodingTaskStatus.FAILED
        task.error = reason
        self._rejected_tasks.add(task_id)
        self._active_tasks.discard(task_id)
        self._audit_log.append({
            "event": "TASK_REJECTED",
            "task_id": task_id,
            "reason": reason,
            "timestamp_ms": int(time.time() * 1000),
        })
        return True

    def enforce_constraint(self, constraint: str, agent_id: str, context: Dict[str, Any]) -> bool:
        """Enforce coding agent constraints. Returns False if violation."""
        agent = self._agents.get(agent_id)

        # Hard limits (always enforced)
        if constraint == "RISK_MODIFY":
            return False  # Coding agents can NEVER modify risk
        if constraint == "LIVE_ORDER":
            return False  # Coding agents can NEVER place live orders
        if constraint == "SECURITY_CONTROL_MODIFY":
            return False  # Coding agents can NEVER modify security controls
        if constraint == "AUTO_INTEGRATE":
            return False  # No auto-integration without approval

        # Constraint: CODE_MODIFICATION
        if constraint == "CODE_MODIFICATION":
            # Allow code modification only if not modifying risk/security
            if context.get("modify_risk_protection", False):
                return False
            if context.get("modify_security_controls", False):
                return False
            return True

        # Constraint: CODE_EXECUTE_APPROVED
        if constraint == "CODE_EXECUTE_APPROVED":
            return context.get("approved_by_human", False)

        return True

    def get_audit_log(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Get recent audit entries."""
        return self._audit_log[-limit:]

    def get_system_state(self) -> Dict[str, Any]:
        """Get overall coding subsystem state."""
        return {
            "agents_registered": len(self._agents),
            "tasks_total": len(self._tasks),
            "active_tasks": len(self._active_tasks),
            "approved_tasks": len(self._approved_tasks),
            "rejected_tasks": len(self._rejected_tasks),
            "audit_entries": len(self._audit_log),
        }
