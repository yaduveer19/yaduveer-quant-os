"""Base agent class for all YADUVEER QUANT OS agents.

Every agent must extend BaseAgent and implement the core methods.
Provides lifecycle management, contract enforcement, and integration hooks.
"""

from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Set

from .contracts import (
    AgentId,
    AgentStatus,
    AgentRole,
    MessageType,
    AgentContract,
    TaskContract,
    AgentHealth,
    AgentTelemetry,
)


class BaseAgent(ABC):
    """Base class for all agents in the YADUVEER QUANT OS.

    Provides:
    - Unique agent ID generation
    - Lifecycle state management (via AgentStateMachine)
    - Health monitoring integration
    - Telemetry tracking
    - Permission checking
    - Communication bus integration
    - Task queue integration
    - Audit trail maintenance
    """

    def __init__(
        self,
        name: str,
        role: AgentRole,
        description: str = "",
        execution_mode: Optional[ExecutionMode] = None,
        permission_scope: Optional[Set["PermissionScope"]] = None,
        **kwargs: Any,
    ):
        # Generate unique agent ID
        self._agent_id: AgentId = AgentId(f"{role.value}-{uuid.uuid4().hex[:12].upper()}")

        # Lifecycle state machine
        self._state_machine: AgentStateMachine = AgentStateMachine(agent_id=self._agent_id.value)

        # Core attributes
        self._name = name
        self._role = role
        self._description = description
        self._execution_mode: ExecutionMode = execution_mode or ExecutionMode.ON_DEMAND

        # Contract definition
        self._contract: AgentContract = AgentContract(
            agent_id=self._agent_id.value,
            name=name,
            role=role,
            description=description,
        )

        # Permission management
        from .permissions import PermissionManager
        self._permission_manager: PermissionManager = PermissionManager()
        self._permission_manager.register_agent(self._agent_id.value, role.value)

        # Health monitoring
        from .health import HealthMonitor
        self._health_monitor: HealthMonitor = HealthMonitor()
        self._health_monitor.register_agent(self._agent_id.value)

        # Telemetry tracking
        from .telemetry import TelemetryCollector
        self._telemetry: TelemetryCollector = TelemetryCollector()
        self._telemetry.register_agent(self._agent_id.value)

        # Task queue integration
        from .task_queue import get_global_task_queue
        self._task_queue: BoundedTaskQueue = get_global_task_queue()

        # Communication bus integration
        from .communication import get_global_bus
        self._bus: "AgentBus" = get_global_bus()
        self._bus.subscribe(self._agent_id.value, self._get_message_types())

        # Audit trail
        self._audit_entries: List[Dict[str, Any]] = []

        # Internal state
        self._initialized: bool = False
        self._running: bool = False
        self._last_heartbeat: float = time.time()
        self._last_task_start: Optional[float] = None
        self._current_task_id: Optional[str] = None

    # -----------------------------------------------------------------
    # Core properties
    # -----------------------------------------------------------------

    @property
    def agent_id(self) -> AgentId:
        return self._agent_id

    @property
    def agent_id_str(self) -> str:
        return str(self._agent_id)

    @property
    def name(self) -> str:
        return self._name

    @property
    def role(self) -> AgentRole:
        return self._role

    @property
    def status(self) -> AgentStatus:
        return self._state_machine.state

    @property
    def contract(self) -> AgentContract:
        return self._contract

    @property
    def execution_mode(self) -> ExecutionMode:
        return self._execution_mode

    # -----------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------

    def register(self) -> None:
        """Register the agent (initial state)."""
        self._state_machine.transition_to(AgentStatus.REGISTERED)
        self._initialized = False
        self._running = False
        self._bus.register_handler(self._agent_id_str, self._handle_message)
        self._audit({
            "event": "REGISTER",
            "agent_id": self._agent_id_str,
            "state": self._state_machine.state.value,
        })

    def initialize(self) -> bool:
        """Initialize the agent. Returns True if successful."""
        if not self._state_machine.can_transition_to(AgentStatus.INITIALIZING):
            return False
        success = self._do_initialize()
        if success:
            self._state_machine.transition_to(AgentStatus.INITIALIZING)
        self._audit({
            "event": "INITIALIZE",
            "success": success,
            "state": self._state_machine.state.value,
        })
        return success

    def ready(self) -> bool:
        """Transition agent to READY state."""
        if not self._state_machine.can_transition_to(AgentStatus.READY):
            return False
        self._state_machine.transition_to(AgentStatus.READY)
        self._initialized = True
        self._audit({
            "event": "READY",
            "agent_id": self._agent_id_str,
            "state": self._state_machine.state.value,
        })
        return True

    def start(self) -> bool:
        """Start the agent (transition to RUNNING)."""
        if not self._state_machine.can_transition_to(AgentStatus.RUNNING):
            return False
        self._state_machine.transition_to(AgentStatus.RUNNING)
        self._running = True
        self._audit({
            "event": "START",
            "agent_id": self._agent_id_str,
            "state": self._state_machine.state.value,
        })
        return True

    def stop(self) -> bool:
        """Stop the agent."""
        if not self._state_machine.can_transition_to(AgentStatus.STOPPED):
            return False
        self._state_machine.transition_to(AgentStatus.STOPPED)
        self._running = False
        self._audit({
            "event": "STOP",
            "agent_id": self._agent_id_str,
            "state": self._state_machine.state.value,
        })
        return True

    def fail(self, error: str) -> None:
        """Mark agent as FAILED."""
        if self._state_machine.can_transition_to(AgentStatus.FAILED):
            self._state_machine.transition_to(AgentStatus.FAILED)
            self._health_monitor.record_error(self._agent_id_str, error)
            self._audit({
                "event": "FAIL",
                "agent_id": self._agent_id_str,
                "error": error,
                "state": self._state_machine.state.value,
            })

    def recover(self) -> None:
        """Attempt recovery from FAILED state."""
        if self._state_machine.can_transition_to(AgentStatus.RECOVERING):
            self._state_machine.transition_to(AgentStatus.RECOVERING)
        # After recovery, transition to READY
        if self._state_machine.can_transition_to(AgentStatus.READY):
            self._state_machine.transition_to(AgentStatus.READY)

    # -----------------------------------------------------------------
    # Task management
    # -----------------------------------------------------------------

    def assign_task(self, task: TaskContract) -> bool:
        """Assign a task to this agent. Returns True if accepted."""
        # Check capacity: prevent unbounded task creation
        if self._task_queue.size > 50 and self._role != AgentRole.SUPERVISOR:
            self._audit({"event": "TASK_REJECTED", "reason": "QUEUE_FULL", "task_id": task.task_id})
            return False

        # Check permissions
        from .permissions import PermissionScope
        required_scopes = self._get_task_required_scopes(task)
        for scope in required_scopes:
            if not self._permission_manager.has_permission(self._agent_id_str, scope):
                self._audit({
                    "event": "TASK_PERMISSION_DENIED",
                    "task_id": task.task_id,
                    "missing_scope": scope.value,
                })
                return False

        # Queue the task
        self._task_queue.put(task)
        self._state_machine.current_task = task.task_id
        self._audit({
            "event": "TASK_ASSIGNED",
            "task_id": task.task_id,
            "agent_id": self._agent_id_str,
        })
        return True

    def complete_task(self, task_id: str, result: Dict[str, Any]) -> bool:
        """Mark a task as completed with result."""
        # Complete the task in the queue
        self._task_queue.remove(task_id)
        self._state_machine.current_task = None

        # Record telemetry
        duration = int(time.time() * 1000) - (self._last_task_start or int(time.time() * 1000))
        from .telemetry import TelemetryCollector
        self._telemetry.record_execution(
            self._agent_id_str,
            duration_ms=duration,
            success=True,
            queue_wait_ms=duration,  # simplified
            token_usage=result.get("token_usage", 0),
        )

        # Update health
        self._health_monitor.heartbeat(self._agent_id_str)
        self._audit({
            "event": "TASK_COMPLETED",
            "task_id": task_id,
            "agent_id": self._agent_id_str,
            "result": result,
        })
        return True

    def fail_task(self, task_id: str, error: str) -> bool:
        """Mark a task as failed."""
        self._task_queue.remove(task_id)
        self._state_machine.current_task = None

        # Record telemetry
        duration = int(time.time() * 1000) - (self._last_task_start or int(time.time() * 1000))
        self._telemetry.record_execution(
            self._agent_id_str,
            duration_ms=duration,
            success=False,
            queue_wait_ms=duration,
        )

        self._health_monitor.record_error(self._agent_id_str, error)
        self._audit({
            "event": "TASK_FAILED",
            "task_id": task_id,
            "agent_id": self._agent_id_str,
            "error": error,
        })
        return True

    # -----------------------------------------------------------------
    # Message handling
    # -----------------------------------------------------------------

    def _get_message_types(self) -> Set[MessageType]:
        """Return the message types this agent subscribes to."""
        return {MessageType.EVENT, MessageType.TASK_ASSIGN, MessageType.TASK_COMPLETE,
                MessageType.TASK_FAILED, MessageType.HEALTH_UPDATE}

    def _handle_message(self, message: Any) -> None:
        """Handle an incoming message. Override in subclasses."""
        pass

    def handle_message(self, message: AgentMessage) -> None:
        """Process an incoming agent message."""
        msg_type = message.message_type

        # Basic routing based on message type
        if msg_type == MessageType.TASK_ASSIGN:
            self._handle_task_assign(message)
        elif msg_type == MessageType.TASK_COMPLETE:
            self._handle_task_complete(message)
        elif msg_type == MessageType.TASK_FAILED:
            self._handle_task_failed(message)
        elif msg_type == MessageType.HEALTH_UPDATE:
            self._handle_health_update(message)
        elif msg_type == MessageType.EVENT:
            self._handle_event(message)
        else:
            self._audit({"event": "UNHANDLED_MESSAGE", "type": msg_type.value})

    def _handle_task_assign(self, message: AgentMessage) -> None:
        """Handle a task assignment message."""
        task_data = message.payload
        task = TaskContract(
            task_id=task_data.get("task_id", ""),
            agent_id=task_data.get("agent_id", self._agent_id_str),
            task_type=task_data.get("task_type", ""),
            payload=task_data.get("payload", {}),
            priority=task_data.get("priority", 5),
            timeout_ms=task_data.get("timeout_ms", 30000),
        )
        self.assign_task(task)

    def _handle_task_complete(self, message: AgentMessage) -> None:
        """Handle a task completion message."""
        task_id = message.payload.get("task_id", "")
        result = message.payload.get("result", {})
        self.complete_task(task_id, result)

    def _handle_task_failed(self, message: AgentMessage) -> None:
        """Handle a task failure message."""
        task_id = message.payload.get("task_id", "")
        error = message.payload.get("error", "")
        self.fail_task(task_id, error)

    def _handle_health_update(self, message: AgentMessage) -> None:
        """Handle a health update message."""
        payload = message.payload
        self._health_monitor.heartbeat(
            agent_id=payload.get("agent_id", self._agent_id_str),
            cpu_pct=payload.get("cpu_pct"),
            memory_mb=payload.get("memory_mb"),
            task_queue_size=payload.get("task_queue_size", 0),
            active_tasks=payload.get("active_tasks", 0),
        )

    def _handle_event(self, message: AgentMessage) -> None:
        """Handle a generic event message. Override in subclasses."""
        pass

    # -----------------------------------------------------------------
    # Permission helpers
    # -----------------------------------------------------------------

    def _get_task_required_scopes(self, task: TaskContract) -> Set[PermissionScope]:
        """Determine required permission scopes for a task type."""
        task_type = task.task_type.upper()
        scope_map: dict[str, Set[PermissionScope]] = {
            "EVALUATE_STRATEGY": {PermissionScope.STRATEGY_EVALUATE, PermissionScope.MARKET_DATA_READ},
            "RUN_BACKTEST": {PermissionScope.RESEARCH_READ, PermissionScope.MARKET_DATA_READ},
            "ANALYZE_DATA": {PermissionScope.RESEARCH_READ, PermissionScope.MARKET_DATA_READ},
            "GENERATE_SIGNAL": {PermissionScope.STRATEGY_EVALUATE, PermissionScope.MARKET_DATA_READ},
            "PAPER_TRADE": {PermissionScope.PAPER_EXECUTION, PermissionScope.MARKET_DATA_READ},
            "PORTFOLIO_REBALANCE": {PermissionScope.PORTFOLIO_READ, PermissionScope.MARKET_DATA_READ},
            "RISK_CHECK": {PermissionScope.RISK_READ, PermissionScope.MARKET_DATA_READ},
            "CODE_REVIEW": {PermissionScope.CODE_READ, PermissionScope.CODE_PROPOSE},
            "MODIFY_CODE": {PermissionScope.CODE_PROPOSE},
            "CREATE_DOCS": {PermissionScope.RESEARCH_READ},
        }
        return scope_map.get(task_type, set())

    # -----------------------------------------------------------------
    # Audit trail
    # -----------------------------------------------------------------

    def _audit(self, entry: Dict[str, Any]) -> None:
        entry["timestamp_ms"] = int(time.time() * 1000)
        entry["agent_id"] = self._agent_id_str
        self._audit_entries.append(entry)
        # Keep audit trail bounded
        if len(self._audit_entries) > 500:
            self._audit_entries = self._audit_entries[-250:]

    def get_audit_trail(self) -> List[Dict[str, Any]]:
        return list(self._audit_entries)

    # -----------------------------------------------------------------
    # Lifecycle hooks (override in subclasses)
    # -----------------------------------------------------------------

    @abstractmethod
    def _do_initialize(self) -> bool:
        """Subclass-specific initialization. Return True if successful."""
        return False

    @abstractmethod
    def handle_message(self, message: AgentMessage) -> None:
        """Subclass-specific message handling. Called for every received message."""
        pass

    @abstractmethod
    def execute_task(self, task: TaskContract) -> Any:
        """Subclass-specific task execution. Called when the agent processes a task."""
        return None
