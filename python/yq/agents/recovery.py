"""Agent recovery coordination.

Handles agent failure recovery, restart, and state restoration.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Set

from .contracts import AgentStatus, AgentHealth


class RecoveryManager:
    """Manages agent recovery coordination.

    Responsibilities:
    - Track failed agents.
    - Coordinate recovery attempts.
    - Restore agent state after recovery.
    - Enforce recovery limits (max retries, backoff).
    - Prevent cascading failures.
    """

    def __init__(self, max_retries: int = 3, backoff_ms: int = 1000):
        self.max_retries = max_retries
        self.backoff_ms = backoff_ms
        self._failed_agents: Dict[str, Dict[str, Any]] = {}  # agent_id -> {error, attempts, last_attempt}
        self._recovery_in_progress: Set[str] = set()
        self._audit_log: List[dict] = []

    def mark_failed(self, agent_id: str, error: str) -> None:
        """Mark an agent as failed."""
        if agent_id not in self._failed_agents:
            self._failed_agents[agent_id] = {
                "error": error,
                "attempts": 0,
                "last_attempt_ms": 0,
                "first_failure_ms": int(time.time() * 1000),
            }
        else:
            self._failed_agents[agent_id]["error"] = error

        self._audit_log.append({
            "action": "AGENT_MARKED_FAILED",
            "agent_id": agent_id,
            "error": error,
            "timestamp_ms": int(time.time() * 1000),
        })

    def can_recover(self, agent_id: str) -> bool:
        """Check if an agent can attempt recovery."""
        if agent_id not in self._failed_agents:
            return False
        info = self._failed_agents[agent_id]
        if info["attempts"] >= self.max_retries:
            return False
        # Check backoff
        elapsed = int(time.time() * 1000) - info["last_attempt_ms"]
        if info["last_attempt_ms"] > 0 and elapsed < self.backoff_ms:
            return False
        return agent_id not in self._recovery_in_progress

    def start_recovery(self, agent_id: str) -> bool:
        """Start recovery for an agent."""
        if not self.can_recover(agent_id):
            return False
        self._recovery_in_progress.add(agent_id)
        self._failed_agents[agent_id]["attempts"] += 1
        self._failed_agents[agent_id]["last_attempt_ms"] = int(time.time() * 1000)
        self._audit_log.append({
            "action": "RECOVERY_STARTED",
            "agent_id": agent_id,
            "attempt": self._failed_agents[agent_id]["attempts"],
            "timestamp_ms": int(time.time() * 1000),
        })
        return True

    def complete_recovery(self, agent_id: str, success: bool) -> None:
        """Complete recovery for an agent."""
        self._recovery_in_progress.discard(agent_id)
        info = self._failed_agents.get(agent_id)
        if info is None:
            return
        if success:
            # Clear failure state
            del self._failed_agents[agent_id]
            self._audit_log.append({
                "action": "RECOVERY_COMPLETED",
                "agent_id": agent_id,
                "success": True,
                "timestamp_ms": int(time.time() * 1000),
            })
        else:
            self._audit_log.append({
                "action": "RECOVERY_FAILED",
                "agent_id": agent_id,
                "attempts": info["attempts"],
                "timestamp_ms": int(time.time() * 1000),
            })
            # Check if max retries exceeded
            if info["attempts"] >= self.max_retries:
                self._audit_log.append({
                    "action": "RECOVERY_EXHAUSTED",
                    "agent_id": agent_id,
                    "max_retries": self.max_retries,
                    "timestamp_ms": int(time.time() * 1000),
                })

    def get_failed_agents(self) -> List[str]:
        """Get list of failed agents."""
        return list(self._failed_agents.keys())

    def get_recovery_status(self) -> dict:
        return {
            "failed_agents": len(self._failed_agents),
            "recovery_in_progress": len(self._recovery_in_progress),
            "agents": {
                aid: {
                    "error": info["error"],
                    "attempts": info["attempts"],
                    "first_failure_ms": info["first_failure_ms"],
                }
                for aid, info in self._failed_agents.items()
            },
        }

    def get_audit_log(self, limit: int = 50) -> List[dict]:
        return self._audit_log[-limit:]

    def reset(self) -> None:
        self._failed_agents.clear()
        self._recovery_in_progress.clear()
        self._audit_log.clear()
