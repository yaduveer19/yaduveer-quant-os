"""Agent registry for the YADUVEER QUANT OS.

Manages agent registration, lookup, and lifecycle tracking.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from .contracts import AgentId, AgentRole, AgentStatus, ExecutionMode
from .base import BaseAgent


class AgentRegistry:
    """Registry for managing agent definitions and instances."""

    def __init__(self, registry_path: Optional[str] = None):
        self._registry_path = Path(registry_path) if registry_path else Path("agent_registry.json")
        self._agents: Dict[str, BaseAgent] = {}  # agent_id -> agent instance
        self._agent_definitions: Dict[str, dict] = {}  # agent_id -> contract definition
        self._role_agents: Dict[AgentRole, Set[str]] = defaultdict(set)  # role -> set of agent_ids
        self._initialized: bool = False

    def initialize(self) -> bool:
        """Load registry from disk if present."""
        try:
            if self._registry_path.exists():
                with open(self._registry_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for agent_data in data.get("agents", []):
                    self._register_from_definition(agent_data)
                self._initialized = True
                return True
        except Exception:
            pass
        self._initialized = True
        return False

    def shutdown(self) -> None:
        """Save registry to disk and clean up."""
        try:
            data = {
                "agents": [
                    {
                        "agent_id": str(a.agent_id),
                        "name": a.name,
                        "role": a.role.value if hasattr(a.role, "value") else str(a.role),
                        "description": a._description if hasattr(a, "_description") else "",
                    }
                    for a in self._agents.values()
                ]
            }
            with open(self._registry_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, default=str)
        except Exception:
            pass

    def register(self, agent: BaseAgent) -> bool:
        """Register an agent instance."""
        aid = str(agent.agent_id)
        if aid in self._agents:
            return False
        self._agents[aid] = agent
        self._role_agents[agent.role].add(aid)
        # Initialize bus and task queue subscriptions
        aid = agent.agent_id_str
        self._bus.register_handler(aid, agent._handle_message)  # type: ignore[attr-defined]
        agent._bus = self._bus  # type: ignore[attr-defined]
        return True

    def unregister(self, agent_id: str) -> bool:
        """Unregister an agent."""
        aid = str(agent_id)
        if aid not in self._agents:
            return False
        agent = self._agents.pop(aid)
        self._role_agents[agent.role].discard(aid)
        # Clean up bus subscriptions
        return True

    def get_agent(self, agent_id: str) -> Optional[BaseAgent]:
        """Get an agent by ID."""
        return self._agents.get(agent_id)

    def get_agents_by_role(self, role: AgentRole) -> List[BaseAgent]:
        """Get all agents of a given role."""
        aid_set = self._role_agents.get(role, set())
        return [self._agents[aid] for aid in aid_set if aid in self._agents]

    def list_all(self) -> List[BaseAgent]:
        """List all registered agents."""
        return list(self._agents.values())

    def get_status_summary(self) -> Dict[str, Any]:
        """Get status summary of all agents."""
        summary: Dict[str, Any] = {"by_status": {}, "by_role": {}, "total": len(self._agents)}
        for agent in self._agents.values():
            s = agent.status.value if hasattr(agent.status, "value") else str(agent.status)
            summary["by_status"][s] = summary["by_status"].get(s, 0) + 1
        for role in AgentRole:
            agents = self.get_agents_by_role(role)
            summary["by_role"][role.value] = len(agents)
        return summary

    def get_agent_status(self, agent_id: str) -> Optional[AgentStatus]:
        agent = self._agents.get(agent_id)
        return agent.status if agent else None

    def _register_from_definition(self, data: dict) -> None:
        """Register an agent from a saved definition."""
        aid = data.get("agent_id", "")
        role_str = data.get("role", "MARKET_DATA")
        try:
            role = AgentRole(role_str)
        except ValueError:
            role = AgentRole.MARKET_DATA
        # Create minimal agent instance
        from .base import BaseAgent
        # We can't easily reconstruct BaseAgent from saved state,
        # so just track the definition
        self._agent_definitions[aid] = data
        self._role_agents[role].add(aid)
