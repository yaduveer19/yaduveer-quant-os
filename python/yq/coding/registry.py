"""Coding Agent Registry — manages agent definitions, instances, and role tracking."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from .contracts import (
    CodingAgentContract,
    CodingAgentRole,
    CodingPermissionScope,
    CodingTaskContract,
    CodingTaskStatus,
    CodingProviderInfo,
)


class CodingAgentRegistry:
    """Registry for coding agent definitions and instances."""

    def __init__(self, registry_path: Optional[str] = None):
        self._registry_path = (
            Path(registry_path) if registry_path else Path("coding_agent_registry.json")
        )
        self._agents: Dict[str, CodingAgentContract] = {}  # agent_id -> contract
        self._role_agents: Dict[CodingAgentRole, Set[str]] = (
            defaultdict(set)
        )  # role -> set of agent_ids
        self._instances: Dict[str, Any] = {}  # agent_id -> runtime instance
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
            data = {"agents": [self._agent_to_dict(a) for a in self._agents.values()]}
            with open(self._registry_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, default=str)
        except Exception:
            pass
        self._initialized = True

    def register(self, agent: CodingAgentContract) -> bool:
        """Register a coding agent contract."""
        aid = str(agent.agent_id)
        if aid in self._agents:
            return False
        self._agents[aid] = agent
        self._role_agents[agent.role].add(aid)
        self._initialized = True
        return True

    def unregister(self, agent_id: str) -> bool:
        """Unregister a coding agent."""
        aid = str(agent_id)
        if aid not in self._agents:
            return False
        agent = self._agents.pop(aid)
        self._role_agents[agent.role].discard(aid)
        self._initialized = True
        return True

    def get_agent(self, agent_id: str) -> Optional[CodingAgentContract]:
        """Get agent contract by ID."""
        return self._agents.get(agent_id)

    def get_agents_by_role(self, role: CodingAgentRole) -> List[CodingAgentContract]:
        """Get all agents of a given role."""
        aid_set = self._role_agents.get(role, set())
        return [self._agents[aid] for aid in aid_set if aid in self._agents]

    def list_all(self) -> List[CodingAgentContract]:
        """List all registered coding agents."""
        return list(self._agents.values())

    def can_perform(self, agent_id: str, scope: CodingPermissionScope) -> bool:
        """Check if agent has permission scope."""
        agent = self._agents.get(agent_id)
        if agent is None:
            return False
        return scope in agent.permission_scope

    def grant_permission(self, agent_id: str, scope: CodingPermissionScope) -> bool:
        """Grant a permission scope to an agent."""
        agent = self._agents.get(agent_id)
        if agent is None:
            return False
        agent.permission_scope.add(scope)
        return True

    def revoke_permission(self, agent_id: str, scope: CodingPermissionScope) -> bool:
        """Revoke a permission scope from an agent."""
        agent = self._agents.get(agent_id)
        if agent is None:
            return False
        agent.permission_scope.discard(scope)
        return True

    def _agent_to_dict(self, agent: CodingAgentContract) -> Dict[str, Any]:
        return {
            "agent_id": agent.agent_id,
            "name": agent.name,
            "role": agent.role.value,
            "description": agent.description,
            "version": agent.version,
            "capabilities": agent.capabilities,
            "permission_scope": [s.value for s in agent.permission_scope],
        }

    def _register_from_definition(self, data: dict) -> None:
        """Register agent from saved definition."""
        aid = data.get("agent_id", "")
        role_str = data.get("role", "market_data")
        try:
            from .contracts import CodingAgentRole
            role = CodingAgentRole(role_str)
        except ValueError:
            role = CodingAgentRole.REPOSITORY_ANALYST
        from .contracts import CodingAgentContract
        agent = CodingAgentContract(
            agent_id=aid,
            name=data.get("name", aid),
            role=role,
            description=data.get("description", ""),
        )
        self.register(agent)
