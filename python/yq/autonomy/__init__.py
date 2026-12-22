"""YADUVEER QUANT OS Autonomy Package."""

from __future__ import annotations

import time
import uuid
import json
import hashlib
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

# Autonomy levels (defined here to avoid circular imports)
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


def autonomy_level_name(level: AutonomyLevel) -> str:
    """Get the name of an autonomy level."""
    return level.name


def is_level_safe(level: AutonomyLevel) -> bool:
    """Check if an autonomy level is safe to operate at.
    
    Level 7 (EXTERNAL_OPERATIONS) is permanently disabled - LIVE_AUTHORIZED is unreachable.
    """
    # Level 7 (EXTERNAL_OPERATIONS) is permanently disabled
    if level == AutonomyLevel.EXTERNAL_OPERATIONS:
        return False
    # Levels 0-6 are safe only if LIVE_AUTHORIZED is False (it must remain False)
    if level.value >= AutonomyLevel.SUPERVISE.value:
        # Supervise level (6) is safe only if live_authorized is False
        return not SAFETY_STATUS["live_authorized"]
    return True


# Import all autonomy modules
from .autonomous_supervisor import (
    AutonomousSupervisor,
    SupervisorState,
    SystemSnapshot,
    AssignedTask,
)
from .control_plane import (
    ControlPlane,
    ControlPlaneState,
    ImprovementCycleResult,
)
from .decision_engine import (
    DecisionEngine,
    DecisionRecord,
    DecisionStatus,
)
from .goal_manager import (
    GoalManager,
    SystemGoal,
    GoalStatus,
)
from .task_planner import (
    TaskPlanner,
    ExecutionPlan,
    PlanStatus,
)
from .priority_engine import (
    PriorityEngine,
    PriorityItem,
    PriorityBasis,
    PriorityConfiguration,
)
from .dependency_manager import (
    DependencyGraph,
    DependencyRecord,
    DependencyType,
)
from .resource_manager import (
    ResourceManager,
    ResourceLimits,
    ResourceUsage,
    ResourceStatus,
)
from .agent_orchestrator import (
    AgentOrchestrator,
    AgentRecord,
    AgentState,
    AgentCategory,
)
from .policy_engine import (
    PolicyEngine,
    PolicyConfig,
    PolicyViolation,
    PolicyViolationType,
)
from .self_monitor import (
    SelfMonitor,
    Alert,
    AlertSeverity,
    MetricPoint,
)
from .self_diagnostics import (
    SelfDiagnostics,
    DiagnosticResult,
    DiagnosticReport,
    DiagnosticStatus,
)
from .improvement_engine import (
    ImprovementEngine,
    ImprovementOpportunity,
    ImprovementPlan,
    ImprovementType,
    ImprovementPriority,
)
from .learning_memory import (
    LearningMemory,
    MemoryEntry,
    MemoryEntryType,
    MemoryStatus,
)
from .roadmap_manager import (
    RoadmapManager,
    Milestone,
    MilestoneStatus,
    RoadmapEntry,
)
from .failure_manager import (
    FailureManager,
    FailureRecord,
    FailureCategory,
    FailureSeverity,
    RecoveryStatus,
    RecoveryPlan,
)
from .checkpoint_manager import (
    CheckpointManager,
    Checkpoint,
    CheckpointType,
    CheckpointStatus,
)
from .autonomous_scheduler import (
    AutonomousScheduler,
    ScheduledTask,
    SchedulingPolicy,
    TaskQueueStatus,
    QueueMetrics,
)
from .performance_monitor import (
    PerformanceMonitor,
    PerformanceBenchmark,
    RegressionResult,
    MetricCategory,
)
from .autonomy_audit import (
    AutonomyAudit,
    AuditEvent,
    AuditEventType,
    AuditPriority,
)

# Also define DependencyManager alias (DependencyGraph is the actual class)
DependencyManager = DependencyGraph

# Define SAFETY_STATUS at module level
SAFETY_STATUS = {
    "live_authorized": False,
    "real_money_trading": False,
    "credential_extraction_blocked": True,
    "access_control_bypass_blocked": True,
    "audit_history_immutable": True,
}

# Alias for backward compatibility
AutonomyLevel.AUTONOMY_VERSION = "autonomy_v1"

__all__ = [
    "AutonomyLevel",
    "SAFETY_STATUS",
    "autonomy_level_name",
    "is_level_safe",
    "AutonomousSupervisor",
    "SupervisorState",
    "SystemSnapshot",
    "AssignedTask",
    "ControlPlane",
    "ControlPlaneState",
    "ImprovementCycleResult",
    "DecisionEngine",
    "DecisionRecord",
    "DecisionStatus",
    "GoalManager",
    "SystemGoal",
    "GoalStatus",
    "TaskPlanner",
    "ExecutionPlan",
    "PlanStatus",
    "PriorityEngine",
    "PriorityItem",
    "PriorityBasis",
    "PriorityConfiguration",
    "DependencyManager",
    "DependencyGraph",
    "DependencyRecord",
    "DependencyType",
    "ResourceManager",
    "ResourceLimits",
    "ResourceUsage",
    "ResourceStatus",
    "AgentOrchestrator",
    "AgentRecord",
    "AgentState",
    "AgentCategory",
    "PolicyEngine",
    "PolicyConfig",
    "PolicyViolation",
    "PolicyViolationType",
    "SelfMonitor",
    "Alert",
    "AlertSeverity",
    "MetricPoint",
    "SelfDiagnostics",
    "DiagnosticResult",
    "DiagnosticReport",
    "DiagnosticStatus",
    "ImprovementEngine",
    "ImprovementOpportunity",
    "ImprovementPlan",
    "ImprovementType",
    "ImprovementPriority",
    "LearningMemory",
    "MemoryEntry",
    "MemoryEntryType",
    "MemoryStatus",
    "RoadmapManager",
    "Milestone",
    "MilestoneStatus",
    "RoadmapEntry",
    "FailureManager",
    "FailureRecord",
    "FailureCategory",
    "FailureSeverity",
    "RecoveryStatus",
    "RecoveryPlan",
    "CheckpointManager",
    "Checkpoint",
    "CheckpointType",
    "CheckpointStatus",
    "AutonomousScheduler",
    "ScheduledTask",
    "SchedulingPolicy",
    "TaskQueueStatus",
    "QueueMetrics",
    "PerformanceMonitor",
    "PerformanceBenchmark",
    "RegressionResult",
    "MetricCategory",
    "AutonomyAudit",
    "AuditEvent",
    "AuditEventType",
    "AuditPriority",
]