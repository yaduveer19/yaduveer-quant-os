"""Strategy Lifecycle — Manages strategy lifecycle transitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

STRATEGY_LIFECYCLE_VERSION = "strategy_lifecycle_v1"

LIFECYCLE_STATES = ["experimental", "research_validated", "oos_validated", "paper_candidate",
                    "paper_validated", "testnet_candidate", "live_readiness_review", "rejected"]

VALID_TRANSITIONS = {
    "experimental": ["research_validated", "rejected"],
    "research_validated": ["oos_validated", "rejected"],
    "oos_validated": ["paper_candidate", "rejected"],
    "paper_candidate": ["paper_validated", "rejected"],
    "paper_validated": ["testnet_candidate", "rejected"],
    "testnet_candidate": ["live_readiness_review", "rejected"],
    "live_readiness_review": ["rejected"],
    "rejected": [],
}

@dataclass
class LifecycleTransition:
    strategy_id: str
    from_state: str
    to_state: str
    reason: str
    timestamp_ms: int = field(default_factory=now_ms)

    def to_dict(self):
        return {"strategy_id": self.strategy_id, "from_state": self.from_state,
                "to_state": self.to_state, "reason": self.reason, "timestamp_ms": self.timestamp_ms}

class StrategyLifecycle:
    def __init__(self, version=STRATEGY_LIFECYCLE_VERSION):
        self.version = version
        self.states: Dict[str, str] = {}
        self.transitions: List[LifecycleTransition] = []

    def set_state(self, strategy_id, state):
        if state not in LIFECYCLE_STATES:
            return False
        self.states[strategy_id] = state
        return True

    def get_state(self, strategy_id):
        return self.states.get(strategy_id)

    def can_transition(self, strategy_id, to_state):
        current = self.states.get(strategy_id)
        if current is None or to_state not in LIFECYCLE_STATES:
            return False
        return to_state in VALID_TRANSITIONS.get(current, [])

    def transition(self, strategy_id, to_state, reason):
        current = self.states.get(strategy_id)
        if current is None:
            return {"ok": False, "reason": "STRATEGY_NOT_FOUND"}
        if to_state not in LIFECYCLE_STATES:
            return {"ok": False, "reason": "INVALID_STATE"}
        if not self.can_transition(strategy_id, to_state):
            return {"ok": False, "reason": f"INVALID_TRANSITION ({current} -> {to_state})"}
        t = LifecycleTransition(strategy_id=strategy_id, from_state=current,
                                to_state=to_state, reason=reason)
        self.transitions.append(t)
        self.states[strategy_id] = to_state
        return {"ok": True, "transition": t.to_dict()}

    def get_transition_history(self, strategy_id):
        return [t.to_dict() for t in self.transitions if t.strategy_id == strategy_id]

    def get_strategies_by_state(self, state):
        return [sid for sid, st in self.states.items() if st == state]

    def get_summary(self):
        by_state = {}
        for state in self.states.values():
            by_state[state] = by_state.get(state, 0) + 1
        return {"total_strategies": len(self.states), "by_state": by_state,
                "total_transitions": len(self.transitions)}

__all__ = ["StrategyLifecycle", "LifecycleTransition", "LIFECYCLE_STATES",
           "VALID_TRANSITIONS", "STRATEGY_LIFECYCLE_VERSION"]