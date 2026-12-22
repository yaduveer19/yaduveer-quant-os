"""Coding Agent Permissions — RBAC for coding agents."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional, Set

from .contracts import CodingAgentRole, CodingPermissionScope, CodingAgentContract


class CodingAgentPermissions:
    """Role-based permission management for coding agents."""

    # Default permissions per role
    ROLE_PERMISSIONS: Dict[CodingAgentRole, Set[CodingPermissionScope]] = {
        CodingAgentRole.CHIEF_CODING_ARCHITECT: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.CODE_PROPOSE,
            CodingPermissionScope.CODE_GENERATE,
            CodingPermissionScope.CODE_REVIEW,
            CodingPermissionScope.SECURITY_REVIEW,
            CodingPermissionScope.DOCUMENTATION_WRITE,
        },
        CodingAgentRole.REPOSITORY_ANALYST: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.DEPENDENCY_ANALYZE,
            CodingPermissionScope.REPOSITORY_INSPECT,
        },
        CodingAgentRole.SOFTWARE_ARCHITECT: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.CODE_PROPOSE,
            CodingPermissionScope.CODE_GENERATE,
            CodingPermissionScope.CODE_REVIEW,
        },
        CodingAgentRole.PYTHON_DEVELOPER: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.CODE_GENERATE,
            CodingPermissionScope.CODE_REVIEW,
            CodingPermissionScope.CODE_DEBUG,
        },
        CodingAgentRole.RUST_DEVELOPER: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.CODE_GENERATE,
        },
        CodingAgentRole.FRONTEND_DEVELOPER: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.CODE_PROPOSE,
        },
        CodingAgentRole.BACKEND_DEVELOPER: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.CODE_GENERATE,
        },
        CodingAgentRole.API_DEVELOPER: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.CODE_PROPOSE,
        },
        CodingAgentRole.WEBSOCKET_DEVELOPER: {
            CodingPermissionScope.CODE_READ,
        },
        CodingAgentRole.DATABASE_ENGINEER: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.DEPENDENCY_ANALYZE,
        },
        CodingAgentRole.QUANT_DEVELOPER: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.DEPENDENCY_ANALYZE,
            CodingPermissionScope.CODE_PROPOSE,
        },
        CodingAgentRole.ML_ENGINEER: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.CODE_PROPOSE,
        },
        CodingAgentRole.DEVOPS_ENGINEER: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.DEPENDENCY_ANALYZE,
        },
        CodingAgentRole.DEBUGGING_SPECIALIST: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.CODE_DEBUG,
        },
        CodingAgentRole.UNIT_TEST_SPECIALIST: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.CODE_TEST,
        },
        CodingAgentRole.INTEGRATION_TEST_SPECIALIST: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.CODE_TEST,
        },
        CodingAgentRole.PERFORMANCE_ENGINEER: {
            CodingPermissionScope.CODE_READ,
        },
        CodingAgentRole.SECURITY_ENGINEER: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.SECURITY_REVIEW,
            CodingPermissionScope.CODE_PROPOSE,
        },
        CodingAgentRole.CODE_REVIEWER: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.CODE_REVIEW,
        },
        CodingAgentRole.DOCUMENTATION_ENGINEER: {
            CodingPermissionScope.CODE_READ,
            CodingPermissionScope.DOCUMENTATION_WRITE,
        },
    }

    def __init__(self):
        self._agent_scopes: Dict[str, Set[CodingPermissionScope]] = (
            defaultdict(set)
        )  # agent_id -> granted scopes

    def has_permission(self, agent_id: str, scope: CodingPermissionScope,
                      agent_role: Optional[CodingAgentRole] = None) -> bool:
        """Check if agent has a permission scope (granted or default)."""
        # Check explicitly granted permissions
        if scope in self._agent_scopes.get(agent_id, set()):
            return True
        # Check role-based default permissions
        if agent_role is not None:
            role_perms = self.ROLE_PERMISSIONS.get(agent_role, set())
            if scope in role_perms:
                return True
        return False

    def grant_permission(self, agent_id: str, scope: CodingPermissionScope) -> bool:
        """Explicitly grant a permission scope to an agent."""
        self._agent_scopes[agent_id].add(scope)
        return True

    def revoke_permission(self, agent_id: str, scope: CodingPermissionScope) -> bool:
        """Revoke an explicitly granted permission scope."""
        self._agent_scopes[agent_id].discard(scope)
        return True

    def agent_scopes(self, agent_id: str) -> Set[CodingPermissionScope]:
        """Get all scopes for an agent (default + granted)."""
        default = self.ROLE_PERMISSIONS.get(CodingAgentRole, set())
        granted = self._agent_scopes.get(agent_id, set())
        return default | granted

    @staticmethod
    def can_modify_risk(agent_id: str, granted_scopes: Optional[Set] = None) -> bool:
        """Check if agent can modify risk - always False for coding agents."""
        return False

    @staticmethod
    def can_place_live_order(agent_id: str, granted_scopes: Optional[Set] = None) -> bool:
        """Check if agent can place live orders - always False."""
        return False

    @staticmethod
    def can_modify_security_controls(agent_id: str, granted_scopes: Optional[Set] = None) -> bool:
        """Check if agent can modify security controls - always False."""
        return False
