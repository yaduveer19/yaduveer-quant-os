"""Typed contracts and schemas for the agent runtime.

All messages, tasks, and agent definitions use these contracts to ensure
type safety and version compatibility across the agent swarm.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Dict, List, Optional, Set


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class AgentStatus(str, Enum):
    """Agent lifecycle states."""
    REGISTERED = "REGISTERED"
    INITIALIZING = "INITIALIZING"
    READY = "READY"
    RUNNING = "RUNNING"
    IDLE = "IDLE"
    DEGRADED = "DEGRADED"
    FAILED = "FAILED"
    RECOVERING = "RECOVERING"
    STOPPED = "STOPPED"


class ExecutionMode(str, Enum):
    """Agent execution categories."""
    EVENT_DRIVEN = "EVENT_DRIVEN"
    SCHEDULED = "SCHEDULED"
    ON_DEMAND = "ON_DEMAND"
    CONTINUOUS = "CONTINUOUS"
    RESEARCH_BATCH = "RESEARCH_BATCH"
    HUMAN_APPROVAL_REQUIRED = "HUMAN_APPROVAL_REQUIRED"


class PermissionScope(str, Enum):
    """Role-based permission scopes."""
    MARKET_DATA_READ = "MARKET_DATA_READ"
    RESEARCH_READ = "RESEARCH_READ"
    RESEARCH_WRITE = "RESEARCH_WRITE"
    STRATEGY_EVALUATE = "STRATEGY_EVALUATE"
    PAPER_EXECUTION = "PAPER_EXECUTION"
    PORTFOLIO_READ = "PORTFOLIO_READ"
    RISK_READ = "RISK_READ"
    SYSTEM_MONITOR = "SYSTEM_MONITOR"
    CODE_READ = "CODE_READ"
    CODE_PROPOSE = "CODE_PROPOSE"
    CODE_EXECUTE_APPROVED = "CODE_EXECUTE_APPROVED"


class MessageType(str, Enum):
    """Typed message types for agent communication."""
    TASK_ASSIGN = "TASK_ASSIGN"
    TASK_COMPLETE = "TASK_COMPLETE"
    TASK_FAILED = "TASK_FAILED"
    HEALTH_UPDATE = "HEALTH_UPDATE"
    RESEARCH_RESULT = "RESEARCH_RESULT"
    STRATEGY_CANDIDATE = "STRATEGY_CANDIDATE"
    RISK_VETO = "RISK_VETO"
    STATUS_UPDATE = "STATUS_UPDATE"
    ERROR_NOTIFICATION = "ERROR_NOTIFICATION"
    REQUEST = "REQUEST"
    RESPONSE = "RESPONSE"
    EVENT = "EVENT"


class AgentRole(str, Enum):
    """Agent role categories."""
    MARKET_DATA = "MARKET_DATA"
    RESEARCH = "RESEARCH"
    STRATEGY = "STRATEGY"
    RISK = "RISK"
    PORTFOLIO = "PORTFOLIO"
    EXECUTION = "EXECUTION"
    CODING = "CODING"
    SUPERVISOR = "SUPERVISOR"
    INFRASTRUCTURE = "INFRASTRUCTURE"


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass
class AgentId:
    """Unique agent identifier."""
    value: str

    def __str__(self) -> str:
        return self.value

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, AgentId):
            return self.value == other.value
        return self.value == str(other)

    def __hash__(self) -> int:
        return hash(self.value)


@dataclass
class AgentContract:
    """Full agent contract definition."""
    agent_id: str
    name: str
    role: AgentRole
    description: str = ""
    version: str = "1.0.0"
    capabilities: List[str] = field(default_factory=list)
    input_contract: Dict[str, Any] = field(default_factory=dict)
    output_contract: Dict[str, Any] = field(default_factory=dict)
    dependencies: List[str] = field(default_factory=list)
    execution_mode: ExecutionMode = ExecutionMode.ON_DEMAND
    priority: int = 5  # 1=highest, 10=lowest
    scheduling_policy: str = "FIFO"
    resource_limits: Dict[str, Any] = field(default_factory=lambda: {
        "max_cpu_pct": 20.0,
        "max_memory_mb": 512,
        "max_concurrent_tasks": 1,
        "timeout_ms": 30000,
        "max_retries": 3,
    })
    permission_scope: Set[PermissionScope] = field(default_factory=set)
    timeout_ms: int = 30000
    retry_policy: Dict[str, Any] = field(default_factory=lambda: {
        "max_retries": 3,
        "backoff_ms": 1000,
        "exponential": True,
    })
    health_status: AgentStatus = AgentStatus.REGISTERED
    current_task: Optional[str] = None
    last_execution_ts_ms: Optional[int] = None
    execution_duration_ms: Optional[float] = None
    success_count: int = 0
    failure_count: int = 0
    audit_trail: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["role"] = self.role.value if isinstance(self.role, Enum) else self.role
        d["execution_mode"] = self.execution_mode.value if isinstance(self.execution_mode, Enum) else self.execution_mode
        d["permission_scope"] = [p.value if isinstance(p, Enum) else p for p in self.permission_scope]
        d["health_status"] = self.health_status.value if isinstance(self.health_status, Enum) else self.health_status
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "AgentContract":
        d = dict(d)
        if "role" in d and isinstance(d["role"], str):
            d["role"] = AgentRole(d["role"])
        if "execution_mode" in d and isinstance(d["execution_mode"], str):
            d["execution_mode"] = ExecutionMode(d["execution_mode"])
        if "permission_scope" in d and isinstance(d["permission_scope"], list):
            d["permission_scope"] = {PermissionScope(p) if isinstance(p, str) else p for p in d["permission_scope"]}
        if "health_status" in d and isinstance(d["health_status"], str):
            d["health_status"] = AgentStatus(d["health_status"])
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class TaskContract:
    """Task definition for agent execution."""
    task_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16].upper())
    agent_id: str = ""
    task_type: str = ""
    payload: Dict[str, Any] = field(default_factory=dict)
    priority: int = 5
    timeout_ms: int = 30000
    retry_count: int = 0
    max_retries: int = 3
    created_at_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    started_at_ms: Optional[int] = None
    completed_at_ms: Optional[int] = None
    status: str = "PENDING"  # PENDING, RUNNING, COMPLETED, FAILED, TIMEOUT, CANCELLED
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    correlation_id: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AgentMessage:
    """Typed message for agent communication."""
    message_id: str = field(default_factory=lambda: uuid.uuid4().hex[:20].upper())
    message_type: MessageType = MessageType.EVENT
    source_agent_id: str = ""
    destination_agent_id: Optional[str] = None  # None = broadcast
    payload: Dict[str, Any] = field(default_factory=dict)
    timestamp_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    correlation_id: Optional[str] = None
    version: str = "1.0.0"
    acknowledged: bool = False
    retry_count: int = 0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["message_type"] = self.message_type.value if isinstance(self.message_type, Enum) else self.message_type
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "AgentMessage":
        d = dict(d)
        if "message_type" in d and isinstance(d["message_type"], str):
            d["message_type"] = MessageType(d["message_type"])
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class AgentHealth:
    """Agent health status."""
    agent_id: str
    status: AgentStatus = AgentStatus.REGISTERED
    last_heartbeat_ms: Optional[int] = None
    cpu_pct: Optional[float] = None
    memory_mb: Optional[float] = None
    task_queue_size: int = 0
    active_tasks: int = 0
    error_count: int = 0
    last_error: Optional[str] = None
    uptime_ms: int = 0
    degraded_reason: Optional[str] = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value if isinstance(self.status, Enum) else self.status
        return d


@dataclass
class AgentTelemetry:
    """Agent performance and resource telemetry."""
    agent_id: str
    task_count: int = 0
    success_count: int = 0
    failure_count: int = 0
    timeout_count: int = 0
    avg_execution_ms: float = 0.0
    max_execution_ms: float = 0.0
    min_execution_ms: float = 0.0
    queue_wait_ms_avg: float = 0.0
    token_usage: int = 0  # for LLM agents
    last_updated_ms: int = 0

    def to_dict(self) -> dict:
        return asdict(self)
