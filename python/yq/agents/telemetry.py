"""Agent performance and resource telemetry collection.

Tracks execution times, success/failure rates, queue wait times, and resource usage.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from .contracts import AgentTelemetry


class TelemetryCollector:
    """Collects and aggregates agent telemetry data."""

    def __init__(self):
        self._telemetry: dict[str, AgentTelemetry] = {}

    def register_agent(self, agent_id: str) -> None:
        if agent_id not in self._telemetry:
            self._telemetry[agent_id] = AgentTelemetry(agent_id=agent_id)

    def record_execution(self, agent_id: str, duration_ms: float, success: bool,
                         queue_wait_ms: float = 0.0, token_usage: int = 0) -> None:
        """Record an execution result for telemetry."""
        if agent_id not in self._telemetry:
            self.register_agent(agent_id)
        t = self._telemetry[agent_id]
        t.task_count += 1
        if success:
            t.success_count += 1
        else:
            t.failure_count += 1
        # Update running averages
        n = t.task_count
        t.avg_execution_ms = ((t.avg_execution_ms * (n - 1)) + duration_ms) / n
        t.max_execution_ms = max(t.max_execution_ms, duration_ms)
        if t.min_execution_ms == 0.0 or duration_ms < t.min_execution_ms:
            t.min_execution_ms = duration_ms
        t.queue_wait_ms_avg = ((t.queue_wait_ms_avg * (n - 1)) + queue_wait_ms) / n
        t.token_usage += token_usage
        t.last_updated_ms = int(time.time() * 1000)

    def record_timeout(self, agent_id: str) -> None:
        if agent_id not in self._telemetry:
            self.register_agent(agent_id)
        self._telemetry[agent_id].timeout_count += 1

    def get_telemetry(self, agent_id: str) -> Optional[AgentTelemetry]:
        return self._telemetry.get(agent_id)

    def get_all_telemetry(self) -> List[AgentTelemetry]:
        return list(self._telemetry.values())

    def get_summary(self) -> dict:
        total_tasks = sum(t.task_count for t in self._telemetry.values())
        total_success = sum(t.success_count for t in self._telemetry.values())
        total_failure = sum(t.failure_count for t in self._telemetry.values())
        return {
            "total_agents": len(self._telemetry),
            "total_tasks": total_tasks,
            "total_success": total_success,
            "total_failure": total_failure,
            "success_rate": (total_success / total_tasks) if total_tasks > 0 else 0.0,
            "total_token_usage": sum(t.token_usage for t in self._telemetry.values()),
        }

    def reset(self, agent_id: Optional[str] = None) -> None:
        if agent_id:
            if agent_id in self._telemetry:
                self._telemetry[agent_id] = AgentTelemetry(agent_id=agent_id)
        else:
            self._telemetry.clear()
