"""Agent health monitoring.

Tracks agent health status, heartbeats, and resource consumption.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from .contracts import AgentHealth, AgentStatus


class HealthMonitor:
    """Monitors agent health and detects degraded/failed agents."""

    def __init__(self, heartbeat_timeout_ms: int = 30000):
        self.heartbeat_timeout_ms = heartbeat_timeout_ms
        self._health: dict[str, AgentHealth] = {}

    def register_agent(self, agent_id: str) -> None:
        """Register an agent for health monitoring."""
        self._health[agent_id] = AgentHealth(agent_id=agent_id)

    def heartbeat(self, agent_id: str, *, cpu_pct: Optional[float] = None,
                  memory_mb: Optional[float] = None, task_queue_size: int = 0,
                  active_tasks: int = 0) -> None:
        """Record a heartbeat from an agent."""
        if agent_id not in self._health:
            self.register_agent(agent_id)
        h = self._health[agent_id]
        h.last_heartbeat_ms = int(time.time() * 1000)
        if cpu_pct is not None:
            h.cpu_pct = cpu_pct
        if memory_mb is not None:
            h.memory_mb = memory_mb
        h.task_queue_size = task_queue_size
        h.active_tasks = active_tasks
        # Update status based on heartbeat
        if h.status in (AgentStatus.FAILED, AgentStatus.DEGRADED):
            # Recovery detected if heartbeat resumes
            pass
        elif h.status in (AgentStatus.READY, AgentStatus.RUNNING, AgentStatus.IDLE):
            pass

    def update_status(self, agent_id: str, status: AgentStatus, degraded_reason: Optional[str] = None) -> None:
        """Update agent status."""
        if agent_id not in self._health:
            self.register_agent(agent_id)
        h = self._health[agent_id]
        h.status = status
        h.degraded_reason = degraded_reason
        if status == AgentStatus.FAILED:
            h.error_count += 1

    def record_error(self, agent_id: str, error: str) -> None:
        """Record an error for an agent."""
        if agent_id not in self._health:
            self.register_agent(agent_id)
        h = self._health[agent_id]
        h.last_error = error
        h.error_count += 1

    def check_health(self, agent_id: str) -> AgentHealth:
        """Check and return health status for an agent."""
        if agent_id not in self._health:
            self.register_agent(agent_id)
        h = self._health[agent_id]
        now = int(time.time() * 1000)
        # Check for stale heartbeat
        if h.last_heartbeat_ms is not None:
            age = now - h.last_heartbeat_ms
            if age > self.heartbeat_timeout_ms and h.status not in (AgentStatus.STOPPED, AgentStatus.FAILED):
                h.status = AgentStatus.DEGRADED
                h.degraded_reason = f"HEARTBEAT_STALE: {age}ms > {self.heartbeat_timeout_ms}ms"
        return h

    def get_health(self, agent_id: str) -> Optional[AgentHealth]:
        return self._health.get(agent_id)

    def get_all_health(self) -> List[AgentHealth]:
        return list(self._health.values())

    def get_degraded_agents(self) -> List[str]:
        degraded = []
        for aid, h in self._health.items():
            if h.status in (AgentStatus.DEGRADED, AgentStatus.FAILED):
                degraded.append(aid)
        return degraded

    def get_summary(self) -> dict:
        statuses = {}
        for h in self._health.values():
            s = h.status.value if hasattr(h.status, "value") else str(h.status)
            statuses[s] = statuses.get(s, 0) + 1
        return {
            "total_agents": len(self._health),
            "status_counts": statuses,
            "degraded_count": len(self.get_degraded_agents()),
        }
