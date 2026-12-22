"""Agent state machine implementation.

Manages valid lifecycle transitions and prevents invalid state changes.
"""

from __future__ import annotations

from .contracts import AgentStatus


# Valid state transitions: from_state -> set of allowed to_states
VALID_TRANSITIONS: dict[AgentStatus, set[AgentStatus]] = {
    AgentStatus.REGISTERED: {AgentStatus.INITIALIZING, AgentStatus.STOPPED},
    AgentStatus.INITIALIZING: {AgentStatus.READY, AgentStatus.FAILED, AgentStatus.STOPPED},
    AgentStatus.READY: {AgentStatus.RUNNING, AgentStatus.IDLE, AgentStatus.DEGRADED, AgentStatus.STOPPED},
    AgentStatus.RUNNING: {AgentStatus.IDLE, AgentStatus.READY, AgentStatus.DEGRADED, AgentStatus.FAILED, AgentStatus.STOPPED},
    AgentStatus.IDLE: {AgentStatus.RUNNING, AgentStatus.READY, AgentStatus.DEGRADED, AgentStatus.STOPPED},
    AgentStatus.DEGRADED: {AgentStatus.RECOVERING, AgentStatus.FAILED, AgentStatus.STOPPED, AgentStatus.READY},
    AgentStatus.FAILED: {AgentStatus.RECOVERING, AgentStatus.STOPPED},
    AgentStatus.RECOVERING: {AgentStatus.READY, AgentStatus.FAILED, AgentStatus.STOPPED},
    AgentStatus.STOPPED: {AgentStatus.REGISTERED, AgentStatus.INITIALIZING},
}


class AgentStateMachine:
    """Manages agent lifecycle state transitions."""

    def __init__(self, agent_id: str, initial_state: AgentStatus = AgentStatus.REGISTERED):
        self.agent_id = agent_id
        self._state = initial_state
        self._history: list[dict] = []

    @property
    def state(self) -> AgentStatus:
        return self._state

    def transition_to(self, new_state: AgentStatus) -> bool:
        """Attempt to transition to a new state.

        Returns True if the transition is valid and was applied, False otherwise.
        """
        if new_state == self._state:
            return True  # no-op, same state

        allowed = VALID_TRANSITIONS.get(self._state, set())
        if new_state not in allowed:
            return False

        old_state = self._state
        self._state = new_state
        self._history.append({
            "from": old_state.value,
            "to": new_state.value,
            "timestamp_ms": int(__import__("time").time() * 1000),
        })
        return True

    def can_transition_to(self, new_state: AgentStatus) -> bool:
        """Check if a transition is valid without applying it."""
        if new_state == self._state:
            return True
        allowed = VALID_TRANSITIONS.get(self._state, set())
        return new_state in allowed

    def get_history(self) -> list[dict]:
        return list(self._history)

    def reset(self) -> None:
        """Reset to REGISTERED state (for recovery)."""
        self._state = AgentStatus.REGISTERED
        self._history = []
