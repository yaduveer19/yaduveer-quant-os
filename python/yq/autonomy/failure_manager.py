"""Failure Manager for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple



class FailureCategory(Enum):
    """Categories of failures."""
    SYSTEM = "system"
    AGENT = "agent"
    NETWORK = "network"
    DATA = "data"
    COMPUTE = "compute"
    UNKNOWN = "unknown"


class FailureSeverity(Enum):
    """Severity of a failure."""
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class RecoveryStatus(Enum):
    """Status of recovery."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class FailureRecord:
    """A failure record."""
    failure_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    category: FailureCategory = FailureCategory.UNKNOWN
    severity: FailureSeverity = FailureSeverity.MEDIUM
    description: str = ""
    source: str = ""
    retry_count: int = 0
    max_retries: int = 3
    status: str = "active"
    timestamp: float = field(default_factory=time.time)


@dataclass
class RecoveryPlan:
    """A recovery plan for a failure."""
    plan_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    failure_id: str = ""
    steps: List[Dict[str, Any]] = field(default_factory=list)
    status: RecoveryStatus = RecoveryStatus.PENDING
    timestamp: float = field(default_factory=time.time)


class FailureManager:
    """Manages failures and recovery plans.

    Max 3 retries with exponential backoff.
    """

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.failures: Dict[str, FailureRecord] = {}
        self.recovery_plans: Dict[str, RecoveryPlan] = {}
        self.audit_trail: List[Dict[str, Any]] = []

    def record_failure(self, category: FailureCategory, description: str, source: str = "",
                       severity: FailureSeverity = FailureSeverity.MEDIUM) -> FailureRecord:
        """Record a new failure."""
        failure = FailureRecord(
            category=category,
            description=description,
            source=source,
            severity=severity,
        )
        self.failures[failure.failure_id] = failure
        self._log_audit("record_failure", {"failure_id": failure.failure_id, "category": category.value})
        return failure

    def create_recovery_plan(self, failure_id: str, steps: List[Dict[str, Any]] = None) -> RecoveryPlan:
        """Create a recovery plan for a failure."""
        plan = RecoveryPlan(failure_id=failure_id, steps=steps or [])
        self.recovery_plans[plan.plan_id] = plan
        self._log_audit("create_recovery_plan", {"plan_id": plan.plan_id})
        return plan

    def retry_failure(self, failure_id: str) -> bool:
        """Retry a failed operation with exponential backoff."""
        failure = self.failures.get(failure_id)
        if not failure:
            return False
        if failure.retry_count >= failure.max_retries:
            return False
        failure.retry_count += 1
        backoff = 2 ** failure.retry_count
        self._log_audit("retry_failure", {"failure_id": failure_id, "retry": failure.retry_count, "backoff": backoff})
        return True

    def get_failures(self) -> List[FailureRecord]:
        """Get all failures."""
        return list(self.failures.values())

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