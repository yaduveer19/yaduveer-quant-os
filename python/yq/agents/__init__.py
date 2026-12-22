"""YADUVEER QUANT OS Agent Runtime Core.

Multi-agent swarm execution framework for the quantitative trading operating system.
Provides agent lifecycle management, typed communication, task scheduling,
supervision, permissions, health monitoring, and recovery.

All agents are deterministic by default. LLM agents are isolated and optional.
"""

# Backward compatibility: re-export from old yq.quant_agents module
try:
    from ..quant_agents import (  # type: ignore[no-redef]
        AGENT_REGISTRY,
        build_features,
        council_decision,
        evaluate_strategies,
        run_analysis_agents,
        breakout_strategy,
        candle_features,
        AGENT_VERSION,
        CALC_VERSION,
    )
except ImportError:
    # Old module may not exist; graceful fallback
    pass

from .contracts import (
    AgentId,
    AgentRole,
    AgentStatus,
    ExecutionMode,
    PermissionScope,
    MessageType,
    AgentMessage,
    AgentContract,
    TaskContract,
    AgentHealth,
    AgentTelemetry,
)
from .base import BaseAgent
from .registry import AgentRegistry
from .runtime import AgentRuntime
from .scheduler import TaskScheduler
from .supervisor import SupervisorAgent
from .communication import AgentBus
from .task_queue import BoundedTaskQueue
from .agent_state import AgentStateMachine
from .permissions import PermissionManager
from .health import HealthMonitor
from .telemetry import TelemetryCollector
from .recovery import RecoveryManager

__all__ = [
    "AgentId",
    "AgentRole",
    "AgentStatus",
    "ExecutionMode",
    "PermissionScope",
    "MessageType",
    "AgentMessage",
    "AgentContract",
    "TaskContract",
    "AgentHealth",
    "AgentTelemetry",
    "AGENT_REGISTRY",
    "BaseAgent",
    "AgentRegistry",
    "AgentRuntime",
    "TaskScheduler",
    "SupervisorAgent",
    "AgentBus",
    "BoundedTaskQueue",
    "AgentStateMachine",
    "PermissionManager",
    "HealthMonitor",
    "TelemetryCollector",
    "RecoveryManager",
    "build_features",
    "council_decision",
    "evaluate_strategies",
    "run_analysis_agents",
    "breakout_strategy",
    "candle_features",
    "AGENT_VERSION",
    "CALC_VERSION",
]

AGENT_RUNTIME_VERSION = "agent_runtime_v1"
