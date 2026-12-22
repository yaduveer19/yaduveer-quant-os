"""Agent runtime for lifecycle management and execution coordination.

Manages agent instances, scheduling, and execution.
"""

from __future__ import annotations

import time
import threading
from typing import Any, Dict, List, Optional, Set

from .contracts import AgentId, AgentStatus, ExecutionMode, TaskContract, AgentMessage, MessageType
from .base import BaseAgent
from .registry import AgentRegistry
from .scheduler import TaskScheduler
from .task_queue import BoundedTaskQueue, get_global_task_queue
from .communication import AgentBus, get_global_bus
from .health import HealthMonitor
from .permissions import PermissionManager
from .telemetry import TelemetryCollector
from .agent_state import AgentStateMachine


class AgentRuntime:
    """Runtime environment for agent execution.

    Manages agent lifecycle, task scheduling, health monitoring,
    and inter-agent communication.
    """

    def __init__(self, max_agents: int = 1000, task_queue_capacity: int = 10000):
        self._max_agents = max_agents
        self._registry = AgentRegistry()
        self._scheduler = TaskScheduler(scheduling_policy="PRIORITY")
        self._task_queue = get_global_task_queue(capacity=task_queue_capacity)
        self._bus = get_global_bus()
        self._health_monitor = HealthMonitor()
        self._permission_manager = PermissionManager()
        self._telemetry = TelemetryCollector()
        self._state_machines: Dict[str, AgentStateMachine] = {}
        self._running = False
        self._lock = threading.RLock()

    def initialize(self) -> bool:
        """Initialize the runtime."""
        self._registry.initialize()
        self._running = True
        return True

    def shutdown(self) -> None:
        """Shutdown the runtime."""
        self._running = False
        self._registry.shutdown()

    def register_agent(self, agent: BaseAgent) -> bool:
        """Register an agent with the runtime."""
        with self._lock:
            aid = agent.agent_id_str
            if aid in self._registry._agents:
                return False
            if len(self._registry._agents) >= self._max_agents:
                return False
            self._registry.register(agent)
            self._health_monitor.register_agent(aid)
            self._telemetry.register_agent(aid)
            self._state_machines[aid] = agent._state_machine
            self._permission_manager.register_agent(aid, agent.role.value)
            # Register agent's permissions
            for scope in agent.contract.permission_scope:
                self._permission_manager.grant_permission(aid, scope)
            return True

    def unregister_agent(self, agent_id: str) -> bool:
        """Unregister an agent."""
        with self._lock:
            success = self._registry.unregister(agent_id)
            if success:
                self._health_monitor._health.pop(agent_id, None)
                self._telemetry._telemetry.pop(agent_id, None)
                self._state_machines.pop(agent_id, None)
            return success

    def start_agent(self, agent_id: str) -> bool:
        """Start an agent."""
        agent = self._registry.get_agent(agent_id)
        if not agent:
            return False
        success = agent.start()
        if success:
            self._health_monitor.update_status(agent_id, AgentStatus.RUNNING)
        return success

    def stop_agent(self, agent_id: str) -> bool:
        """Stop an agent."""
        agent = self._registry.get_agent(agent_id)
        if not agent:
            return False
        success = agent.stop()
        if success:
            self._health_monitor.update_status(agent_id, AgentStatus.STOPPED)
        return success

    def submit_task(self, task: TaskContract, agent_id: Optional[str] = None) -> bool:
        """Submit a task for execution."""
        if agent_id:
            agent = self._registry.get_agent(agent_id)
            if not agent:
                return False
            return agent.assign_task(task)
        # Auto-assign to available agent
        return self._task_queue.put(task)

    def get_agent(self, agent_id: str) -> Optional[BaseAgent]:
        return self._registry.get_agent(agent_id)

    def get_health_summary(self) -> dict:
        return self._health_monitor.get_summary()

    def get_telemetry_summary(self) -> dict:
        return self._telemetry.get_summary()

    def get_permission_summary(self, agent_id: str) -> dict:
        return {
            "agent_id": agent_id,
            "permissions": self._permission_manager.get_permissions(agent_id),
        }

    def get_registry_summary(self) -> dict:
        return self._registry.get_status_summary()

    def get_stats(self) -> dict:
        return {
            "runtime_running": self._running,
            "registry": self._registry.get_status_summary(),
            "health": self._health_monitor.get_summary(),
            "telemetry": self._telemetry.get_summary(),
            "task_queue": self._task_queue.get_stats(),
            "scheduler": self._scheduler.get_queue_stats(),
            "bus": self._bus.get_stats(),
        }

    def get_all_agents(self) -> List[BaseAgent]:
        return self._registry.list_all()

    def get_agents_by_role(self, role: AgentRole) -> List[BaseAgent]:
        return self._registry.get_agents_by_role(role)

    @property
    def registry(self) -> AgentRegistry:
        return self._registry

    @property
    def scheduler(self) -> TaskScheduler:
        return self._scheduler

    @property
    def bus(self) -> AgentBus:
        return self._bus

    @property
    def health_monitor(self) -> HealthMonitor:
        return self._health_monitor

    @property
    def permission_manager(self) -> PermissionManager:
        return self._permission_manager

    @property
    def telemetry(self) -> TelemetryCollector:
        return self._telemetry


# Global runtime instance
_global_runtime: Optional[AgentRuntime] = None


def get_global_runtime() -> AgentRuntime:
    global _global_runtime
    if _global_runtime is None:
        _global_runtime = AgentRuntime()
        _global_runtime.initialize()
    return _global_runtime


def reset_global_runtime() -> None:
    global _global_runtime
    if _global_runtime is not None:
        _global_runtime.shutdown()
    _global_runtime = None
