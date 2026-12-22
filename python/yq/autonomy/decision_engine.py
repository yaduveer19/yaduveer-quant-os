"""Decision Engine for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple



@dataclass
class DecisionRecord:
    """Record of an autonomous decision."""
    decision_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    objective: str = ""
    current_state: Dict[str, Any] = field(default_factory=dict)
    supporting_evidence: List[Dict[str, Any]] = field(default_factory=list)
    alternatives: List[str] = field(default_factory=list)
    expected_benefit: float = 0.0
    estimated_cost: float = 0.0
    risks: List[str] = field(default_factory=list)
    selected_action: str = ""
    verification_criteria: str = ""
    actual_outcome: Optional[str] = None
    status: str = "pending"
    timestamp: float = field(default_factory=time.time)


class DecisionStatus(Enum):
    """Status of a decision."""
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
    FAILED = "failed"


class DecisionEngine:
    """Decision engine that evaluates autonomous decisions.

    Every important autonomous decision must have:
    - Decision ID
    - Objective
    - Current system state
    - Supporting evidence
    - Alternatives considered
    - Expected benefit
    - Estimated resource cost
    - Risks
    - Selected action
    - Verification criteria
    - Actual outcome
    """

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.decisions: Dict[str, DecisionRecord] = {}
        self.audit_trail: List[Dict[str, Any]] = []

    def make_decision(self, objective: str, current_state: Dict[str, Any],
                      alternatives: List[str], expected_benefit: float = 0.0,
                      estimated_cost: float = 0.0, risks: List[str] = None) -> DecisionRecord:
        """Make an autonomous decision."""
        record = DecisionRecord(
            objective=objective,
            current_state=current_state,
            alternatives=alternatives or [],
            expected_benefit=expected_benefit,
            estimated_cost=estimated_cost,
            risks=risks or [],
        )

        # Evaluate alternatives and select the best one
        selected = self._evaluate_alternatives(alternatives, current_state)
        record.selected_action = selected

        # Set verification criteria
        record.verification_criteria = self._set_verification_criteria(record)

        # Safety check
        if not self._is_safe_decision(record):
            record.status = DecisionStatus.REJECTED.value
            record.actual_outcome = "Rejected due to safety constraints"
        else:
            record.status = DecisionStatus.APPROVED.value

        self.decisions[record.decision_id] = record
        self._log_audit("make_decision", {"decision_id": record.decision_id, "status": record.status})
        return record

    def _evaluate_alternatives(self, alternatives: List[str], current_state: Dict[str, Any]) -> str:
        """Evaluate alternatives and return the best one."""
        if not alternatives:
            return "no_action"
        # Simple heuristic: prefer the first alternative that doesn't violate safety
        for alt in alternatives:
            if "safety" not in alt.lower() and "risk" not in alt.lower():
                return alt
        return alternatives[0] if alternatives else "no_action"

    def _set_verification_criteria(self, record: DecisionRecord) -> str:
        """Set verification criteria for the decision."""
        return f"Verify that {record.selected_action} achieves {record.objective}"

    def _is_safe_decision(self, record: DecisionRecord) -> bool:
        """Check if a decision is safe to execute."""
        # Safety: no real-money orders, no permission escalation, no access bypass
        unsafe_keywords = ["trade", "money", "permission", "escalate", "bypass", "deploy"]
        for keyword in unsafe_keywords:
            if keyword in record.selected_action.lower():
                return False
        return True

    def get_decision(self, decision_id: str) -> Optional[DecisionRecord]:
        """Get a decision by ID."""
        return self.decisions.get(decision_id)

    def get_all_decisions(self) -> List[DecisionRecord]:
        """Get all decisions."""
        return list(self.decisions.values())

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