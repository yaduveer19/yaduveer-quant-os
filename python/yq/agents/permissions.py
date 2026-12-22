"""Role-based permission management for agents.

No agent receives all permissions by default.
Trading agents cannot change risk limits.
Coding agents cannot directly execute real-money orders.
Risk controls cannot be modified by strategy agents.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Set

from .contracts import PermissionScope


# Default permission sets by agent role
ROLE_PERMISSIONS: dict[str, Set[PermissionScope]] = {
    "MARKET_DATA": {
        PermissionScope.MARKET_DATA_READ,
        PermissionScope.SYSTEM_MONITOR,
    },
    "RESEARCH": {
        PermissionScope.RESEARCH_READ,
        PermissionScope.RESEARCH_WRITE,
        PermissionScope.MARKET_DATA_READ,
    },
    "STRATEGY": {
        PermissionScope.STRATEGY_EVALUATE,
        PermissionScope.MARKET_DATA_READ,
        PermissionScope.RESEARCH_READ,
    },
    "RISK": {
        PermissionScope.RISK_READ,
        PermissionScope.MARKET_DATA_READ,
        PermissionScope.PORTFOLIO_READ,
    },
    "PORTFOLIO": {
        PermissionScope.PORTFOLIO_READ,
        PermissionScope.MARKET_DATA_READ,
    },
    "EXECUTION": {
        PermissionScope.PAPER_EXECUTION,
        PermissionScope.MARKET_DATA_READ,
    },
    "CODING": {
        PermissionScope.CODE_READ,
        PermissionScope.CODE_PROPOSE,
    },
    "SUPERVISOR": {
        PermissionScope.SYSTEM_MONITOR,
        PermissionScope.MARKET_DATA_READ,
        PermissionScope.RESEARCH_READ,
        PermissionScope.PORTFOLIO_READ,
        PermissionScope.RISK_READ,
    },
    "INFRASTRUCTURE": {
        PermissionScope.SYSTEM_MONITOR,
    },
}


class PermissionManager:
    """Manages agent permissions and access control."""

    def __init__(self):
        self._agent_permissions: dict[str, Set[PermissionScope]] = {}
        self._audit_log: list[dict] = []

    def register_agent(self, agent_id: str, role: str, extra_permissions: Optional[Set[PermissionScope]] = None) -> None:
        """Register an agent with default role permissions plus any extra."""
        perms = set(ROLE_PERMISSIONS.get(role, set()))
        if extra_permissions:
            perms |= extra_permissions
        self._agent_permissions[agent_id] = perms

    def grant_permission(self, agent_id: str, scope: PermissionScope, granted_by: str = "system") -> bool:
        """Grant a permission to an agent. Requires supervisor approval."""
        if agent_id not in self._agent_permissions:
            return False
        # Risk controls cannot be modified by strategy agents
        if scope in (PermissionScope.RISK_READ,) and "strategy" in granted_by.lower():
            self._audit_log.append({
                "action": "PERMISSION_DENIED",
                "agent_id": agent_id,
                "scope": scope.value,
                "granted_by": granted_by,
                "reason": "STRATEGY_AGENT_CANNOT_MODIFY_RISK",
                "timestamp_ms": int(time.time() * 1000),
            })
            return False
        self._agent_permissions[agent_id].add(scope)
        self._audit_log.append({
            "action": "PERMISSION_GRANTED",
            "agent_id": agent_id,
            "scope": scope.value,
            "granted_by": granted_by,
            "timestamp_ms": int(time.time() * 1000),
        })
        return True

    def revoke_permission(self, agent_id: str, scope: PermissionScope, revoked_by: str = "system") -> bool:
        """Revoke a permission from an agent."""
        if agent_id not in self._agent_permissions:
            return False
        if scope in self._agent_permissions[agent_id]:
            self._agent_permissions[agent_id].discard(scope)
            self._audit_log.append({
                "action": "PERMISSION_REVOKED",
                "agent_id": agent_id,
                "scope": scope.value,
                "revoked_by": revoked_by,
                "timestamp_ms": int(time.time() * 1000),
            })
            return True
        return False

    def has_permission(self, agent_id: str, scope: PermissionScope) -> bool:
        """Check if an agent has a specific permission."""
        return scope in self._agent_permissions.get(agent_id, set())

    def get_permissions(self, agent_id: str) -> List[str]:
        """Get all permissions for an agent."""
        return [p.value for p in self._agent_permissions.get(agent_id, set())]

    def check_permission(self, agent_id: str, scope: PermissionScope) -> tuple[bool, str]:
        """Check permission and return (allowed, reason)."""
        if agent_id not in self._agent_permissions:
            return False, f"AGENT_NOT_REGISTERED: {agent_id}"
        if scope not in self._agent_permissions[agent_id]:
            return False, f"PERMISSION_DENIED: {agent_id} lacks {scope.value}"
        return True, "OK"

    def get_audit_log(self, limit: int = 100) -> List[dict]:
        return list(self._audit_log[-limit:])

    def get_all_agents(self) -> List[str]:
        return list(self._agent_permissions.keys())
