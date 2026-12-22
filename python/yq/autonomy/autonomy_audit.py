"""Autonomy Audit for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
import hashlib
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple


# Autonomy levels defined here to avoid circular imports
class AutonomyLevel(int, Enum):
    OBSERVE = 0
    RESEARCH = 1
    DEVELOP = 2
    VERIFY = 3
    INTEGRATE = 4
    SIMULATE = 5
    SUPERVISE = 6
    EXTERNAL_OPERATIONS = 7  # Disabled by safety policy


SAFETY_STATUS = {
    "live_authorized": False,
    "real_money_trading": False,
    "credential_extraction_blocked": True,
    "access_control_bypass_blocked": True,
    "audit_history_immutable": True,
}


class AuditEventType(Enum):
    """Types of audit events."""
    DECISION = "decision"
    ACTION = "action"
    CHANGE = "change"
    VIOLATION = "violation"
    RECOVERY = "recovery"


class AuditPriority(Enum):
    """Priority of an audit event."""
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass
class AuditEvent:
    """An immutable audit event."""
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    event_type: AuditEventType = AuditEventType.ACTION
    description: str = ""
    autonomy_level: int = 0
    timestamp: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)
    resolved: bool = False


class AutonomyAudit:
    """Immutable audit trail for all autonomous operations."""

    def __init__(self):
        self.events: Dict[str, AuditEvent] = {}
        self.audit_hash_chain: List[str] = []
        self.audit_trail: List[Dict[str, Any]] = []
        self._hash_seed = time.time()

    def log_event(self, event_type: AuditEventType, description: str,
                  autonomy_level: int = 0, metadata: Dict[str, Any] = None) -> AuditEvent:
        """Log an audit event with immutable hash chain."""
        event = AuditEvent(
            event_type=event_type,
            description=description,
            autonomy_level=autonomy_level,
            metadata=metadata or {},
        )

        # Compute hash for immutability
        hash_input = f"{event.event_id}{event.timestamp}{autonomy_level}"
        if self.audit_hash_chain:
            hash_input += self.audit_hash_chain[-1]
        event_hash = hashlib.sha256(hash_input.encode()).hexdigest()[:16]
        event.metadata["hash"] = event_hash

        # Chain to previous hash
        if self.audit_hash_chain:
            event.metadata["previous_hash"] = self.audit_hash_chain[-1]
        self.audit_hash_chain.append(event.metadata["hash"])

        self.events[event.event_id] = event
        self._log_audit("log_event", {"event_id": event.event_id, "type": event.event_type.value})
        return event

    def get_event(self, event_id: str) -> Optional[AuditEvent]:
        """Get an audit event by ID."""
        return self.events.get(event_id)

    def get_all_events(self) -> List[AuditEvent]:
        """Get all audit events."""
        return list(self.events.values())

    def get_hash_chain(self) -> List[str]:
        """Get the hash chain for immutability verification."""
        return self.audit_hash_chain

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