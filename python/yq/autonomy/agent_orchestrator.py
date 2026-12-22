"""Agent Orchestrator for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple



class AgentState(Enum):
    """State of an agent."""
    REGISTERED = "registered"
    READY = "ready"
    RUNNING = "running"
    IDLE = "idle"
    FAILED = "failed"
    NOT_CONNECTED = "not_connected"


class AgentCategory(Enum):
    """Category of an agent - no duplicate values."""
    ARCHITECT = "architect"
    RESEARCHER = "researcher"
    CODER = "coder"
    QUANT = "quant"
    STRATEGY = "strategy"
    RISK = "risk"
    PERFORMANCE = "performance"
    DOCUMENTATION = "documentation"
    INTEGRATION = "integration"
    TESTING = "testing"
    SECURITY = "security"
    DATABASE = "database"
    WEB_SOCKET = "websocket"
    FRONTEND = "frontend"
    BACKEND = "backend"


@dataclass
class AgentRecord:
    """Record of an agent."""
    agent_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    category: AgentCategory = AgentCategory.RESEARCHER
    state: AgentState = AgentState.REGISTERED
    capabilities: List[str] = field(default_factory=list)
    last_heartbeat: float = field(default_factory=time.time)
    tasks_completed: int = 0
    tasks_failed: int = 0
    error_message: Optional[str] = None


class AgentOrchestrator:
    """Orchestrates agent teams and manages agent state."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.agents: Dict[str, AgentRecord] = {}
        self.agent_bus: Optional["AgentBus"] = None
        self.state_tracking: Dict[str, AgentState] = {}
        self.audit_trail: List[Dict[str, Any]] = []

    def register_agent(self, category: AgentCategory, capabilities: List[str] = None) -> AgentRecord:
        """Register a new agent."""
        agent = AgentRecord(
            category=category,
            capabilities=capabilities or [],
            state=AgentState.REGISTERED,
        )
        self.agents[agent.agent_id] = agent
        self.state_tracking[agent.agent_id] = AgentState.REGISTERED
        self._log_audit("register_agent", {"agent_id": agent.agent_id, "category": category.value})
        return agent

    def update_agent_state(self, agent_id: str, state: AgentState) -> bool:
        """Update an agent's state."""
        if agent_id not in self.agents:
            return False
        self.agents[agent_id].state = state
        self.state_tracking[agent_id] = state
        self._log_audit("update_agent_state", {"agent_id": agent_id, "state": state.value})
        return True

    def get_agent(self, agent_id: str) -> Optional[AgentRecord]:
        """Get an agent by ID."""
        return self.agents.get(agent_id)

    def get_all_agents(self) -> List[AgentRecord]:
        """Get all registered agents."""
        return list(self.agents.values())

    def get_agents_by_state(self, state: AgentState) -> List[AgentRecord]:
        """Get all agents in a specific state."""
        return [a for a in self.agents.values() if self.state_tracking.get(a.agent_id) == state]

    def get_agents_by_category(self, category: AgentCategory) -> List[AgentRecord]:
        """Get all agents of a specific category."""
        return [a for a in self.agents.values() if a.category == category]

    def display_status(self) -> Dict[str, int]:
        """Display accurate agent status counts."""
        status_counts = {
            "REGISTERED": 0,
            "READY": 0,
            "RUNNING": 0,
            "IDLE": 0,
            "FAILED": 0,
            "NOT_CONNECTED": 0,
        }
        for agent in self.agents.values():
            s = self.state_tracking.get(agent.agent_id, AgentState.REGISTERED)
            if s in status_counts:
                status_counts[s.value] = status_counts.get(s.value, 0) + 1
        return status_counts

    def assign_task(self, agent_id: str, task_description: str) -> bool:
        """Assign a task to an agent."""
        if agent_id not in self.agents:
            return False
        self.agents[agent_id].tasks_completed += 1  # Simplified
        self._log_audit("assign_task", {"agent_id": agent_id, "task": task_description})
        return True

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