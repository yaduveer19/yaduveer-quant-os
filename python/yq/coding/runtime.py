"""Coding Agent Runtime — manages agent lifecycle, task execution, and orchestration."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from .contracts import (
    CodingAgentContract,
    CodingTaskContract,
    CodingTaskStatus,
    CodingProviderInfo,
    CODING_HARNESS_VERSION,
)


class CodingAgentRuntime:
    """Runtime environment for coding agent execution."""

    def __init__(self, max_agents: int = 100, task_queue_capacity: int = 1000):
        self._max_agents = max_agents
        self._registry = None  # Will be set externally
        self._task_queue_capacity = task_queue_capacity
        self._running = False
        self._lock = __import__("threading").RLock()
        self._agents: Dict[str, CodingAgentContract] = {}
        self._tasks: Dict[str, CodingTaskContract] = {}
        self._provider_infos: Dict[str, CodingProviderInfo] = {}
        # Resource budgets
        self._max_cpu_pct = 50.0  # Global CPU budget %
        self._max_memory_mb = 512  # Global memory budget MB

    def initialize(self, registry: Any) -> bool:
        """Initialize runtime with registry reference."""
        self._registry = registry
        self._running = True
        # Register existing agents
        for agent in registry.list_all():
            self._agents[agent.agent_id] = agent
        return True

    def register_agent(self, agent: CodingAgentContract) -> bool:
        """Register a coding agent."""
        if not self._registry:
            return False
        if str(agent.agent_id) in self._agents:
            return False
        if len(self._agents) >= self._max_agents:
            return False
        self._agents[str(agent.agent_id)] = agent
        # Register with outer registry
        if hasattr(self._registry, "register"):
            self._registry.register(agent)
        return True

    def unregister_agent(self, agent_id: str) -> bool:
        """Unregister a coding agent."""
        aid = str(agent_id)
        if aid not in self._agents:
            return False
        self._agents.pop(aid, None)
        if hasattr(self._registry, "unregister"):
            self._registry.unregister(agent_id)
        return True

    def submit_task(self, task: CodingTaskContract) -> Optional[str]:
        """Submit a coding task. Returns task_id or None."""
        if not self._running:
            return None
        task_id = task.task_id
        self._tasks[task_id] = task
        task.updated_at_ms = int(time.time() * 1000)
        self._tasks[task_id] = task
        # Simple FIFO queue behavior
        return task_id if task_id in self._tasks else None

    def get_task(self, task_id: str) -> Optional[CodingTaskContract]:
        """Get task by ID."""
        return self._tasks.get(task_id)

    def complete_task(self, task_id: str, success: bool, artifacts: Optional[Dict] = None) -> bool:
        """Mark task as complete."""
        task = self._tasks.get(task_id)
        if task is None:
            return False
        task.updated_at_ms = int(time.time() * 1000)
        task.status = CodingTaskStatus.AUDIT_RECORDED if success else CodingTaskStatus.FAILED
        task.artifacts = artifacts or {}
        if not success:
            task.error = "Task execution failed"
        return True

    def fail_task(self, task_id: str, error: str) -> bool:
        """Mark task as failed."""
        return self.complete_task(task_id, False, {"error": error})

    def update_provider_info(self, provider_name: str, info: CodingProviderInfo) -> None:
        """Update provider availability and health."""
        self._provider_infos[provider_name] = info

    def get_provider_info(self, provider_name: str) -> Optional[CodingProviderInfo]:
        """Get provider info."""
        return self._provider_infos.get(provider_name)

    def get_stats(self) -> Dict[str, Any]:
        """Get runtime statistics."""
        return {
            "agents_registered": len(self._agents),
            "tasks_total": len(self._tasks),
            "tasks_by_status": {
                status: sum(1 for t in self._tasks.values() if t.status == status)
                for status in CodingTaskStatus
            },
            "providers_configured": len(self._provider_infos),
            "running": self._running,
        }

    def shutdown(self) -> None:
        """Shutdown the runtime."""
        self._running = False
        self._tasks.clear()
        if self._registry:
            self._registry.shutdown()
