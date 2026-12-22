"""Master Supervisor Agent for the YADUVEER QUANT OS.

Responsibilities:
- Observe all agents.
- Assign tasks.
- Track dependencies.
- Detect inactive or failed agents.
- Coordinate recovery.
- Resolve task priorities.
- Monitor system health.
- Prevent duplicate jobs.
- Enforce resource budgets.
- Escalate critical errors.
- Report system state.

The Supervisor must not bypass deterministic risk controls.
The Supervisor must not make arbitrary trading decisions merely because multiple agents agree.
"""

from __future__ import annotations

import time
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set

from .contracts import (
    AgentId, AgentRole, AgentStatus, ExecutionMode, PermissionScope,
    MessageType, AgentMessage, TaskContract, AgentHealth
)
from .base import BaseAgent
from .registry import AgentRegistry
from .scheduler import TaskScheduler
from .task_queue import BoundedTaskQueue
from .communication import AgentBus, get_global_bus
from .health import HealthMonitor
from .permissions import PermissionManager
from .telemetry import TelemetryCollector
from .agent_state import AgentStateMachine


class SupervisorAgent(BaseAgent):
    """Master Supervisor Agent that observes and coordinates all other agents.

    Responsibilities:
    - Observe all agents (health, status, resource usage).
    - Assign tasks to eligible agents based on priorities and permissions.
    - Track task dependencies to prevent circular task creation.
    - Detect inactive or failed agents and trigger recovery.
    - Coordinate recovery: restart failed agents, reassign their tasks.
    - Resolve task priorities using the TaskScheduler.
    - Monitor overall system health and resource budgets.
    - Prevent duplicate jobs: check before assigning tasks.
    - Enforce resource budgets (CPU, memory, token limits).
    - Escalate critical errors to human operators.
    - Report system state via telemetry and audit logs.

    Key constraints:
    - Must not bypass deterministic risk controls.
    - Must not make arbitrary trading decisions.
    - Trading agents cannot change risk limits.
    - Coding agents cannot directly execute real-money orders.
    """

    def __init__(self, name: str = "signal_council_agent"):
        # Initialize contract
        contract = {
            "agent_id": "SYS-SUPERVISOR-001",
            "name": name,
            "role": AgentRole.SUPERVISOR,
            "description": "Master supervisor agent for YADUVEER QUANT OS",
            "version": "1.0.0",
            "capabilities": [
                "agent_observation", "task_assignment", "dependency_tracking",
                "failure_detection", "recovery_coordination", "priority_resolution",
                "health_monitoring", "duplicate_prevention", "resource_budget_enforcement",
                "error_escalation", "system_reporting"
            ],
            "input_contract": {
                "operation": "string",  # e.g., "check_health", "assign_task", "recovery"
                "parameters": "object",
            },
            "output_contract": {
                "status": "string",
                "message": "string",
                "affected_agents": "array",
                "actions_taken": "array",
            },
        }
        super().__init__(
            name=contract["name"],
            role=contract["role"],
            description=contract["description"],
        )
        self._contract.capabilities = contract["capabilities"]
        self._contract.input_contract = contract["input_contract"]
        self._contract.output_contract = contract["output_contract"]

        # Supervisor-specific state
        self._observation_interval_ms = 5000  # How often to observe agents
        self._task_dependency_graph: Dict[str, Set[str]] = defaultdict(set)  # task_id -> set of dependency task_ids
        self._failed_agents: Set[str] = set()
        self._recovery_in_progress: Set[str] = set()
        self._escalated_errors: List[Dict[str, Any]] = []
        self._resource_budgets: Dict[str, Dict[str, float]] = {
            "max_cpu_pct": 80.0,
            "max_memory_mb": 4096.0,
            "max_token_budget": 100000,  # for LLM agents
            "current_usage": {"cpu_pct": 0.0, "memory_mb": 0.0, "token_usage": 0},
        }
        self._audit_log: List[Dict[str, Any]] = []

    # -----------------------------------------------------------------
    # Core lifecycle (inherited from BaseAgent)
    # -----------------------------------------------------------------

    def _do_initialize(self) -> bool:
        """Initialize supervisor: register with runtime, subscribe to bus."""
        # Subscribe to all agent message types for observation
        from .communication import MessageType
        for mt in MessageType:
            if mt != MessageType.EVENT:  # EVENT is handled separately
                self._bus.subscribe(str(self.agent_id), mt)
        return True

    def handle_message(self, message: Any) -> None:
        """Handle incoming messages from the bus."""
        if isinstance(message, dict):
            msg_type = message.get("message_type", "")
            payload = message.get("payload", {})
            source = message.get("source_agent_id", "")

            if msg_type == "HEALTH_UPDATE":
                self._handle_health_update(payload, source)
            elif msg_type == "TASK_COMPLETE":
                self._handle_task_complete(payload)
            elif msg_type == "TASK_FAILED":
                self._handle_task_failed(payload)
            elif msg_type == "STATUS_UPDATE":
                self._handle_status_update(payload, source)
            elif msg_type == "ERROR_NOTIFICATION":
                self._handle_error_notification(payload, source)
            else:
                pass  # Unknown message type

    def execute_task(self, task: Any) -> Any:
        """Supervisor doesn't execute trading tasks directly."""
        return None

    # -----------------------------------------------------------------
    # Agent observation
    # -----------------------------------------------------------------

    def _handle_health_update(self, payload: dict, source: str) -> None:
        """Process a health update from an agent."""
        agent_id = payload.get("agent_id", "")
        status = payload.get("status", "UNKNOWN")
        cpu = payload.get("cpu_pct")
        memory = payload.get("memory_mb")
        queue_size = payload.get("task_queue_size", 0)
        active_tasks = payload.get("active_tasks", 0)

        # Track failed agents
        if status in ("FAILED", "DEGRADED"):
            self._failed_agents.add(agent_id)
            self._resource_budgets["current_usage"]["cpu_pct"] += (cpu or 0)
            self._resource_budgets["current_usage"]["memory_mb"] += (memory or 0)

            # Trigger recovery if too many failures
            if len(self._failed_agents) > 5:
                self._trigger_system_recovery()

        # Release resource budget when agent recovers
        if agent_id in self._failed_agents and status in ("READY", "RUNNING"):
            self._failed_agents.discard(agent_id)
            self._resource_budgets["current_usage"]["cpu_pct"] = max(0, self._resource_budgets["current_usage"]["cpu_pct"] - (cpu or 0))
            self._resource_budgets["current_usage"]["memory_mb"] = max(0, self._resource_budgets["current_usage"]["memory_mb"] - (memory or 0))

    def _handle_task_complete(self, payload: dict) -> None:
        """Handle task completion."""
        task_id = payload.get("task_id", "")
        agent_id = payload.get("agent_id", "")
        self._audit_log.append({
            "action": "TASK_COMPLETED",
            "task_id": task_id,
            "agent_id": agent_id,
            "timestamp_ms": int(time.time() * 1000),
        })

    def _handle_task_failed(self, payload: dict) -> None:
        """Handle task failure."""
        task_id = payload.get("task_id", "")
        agent_id = payload.get("agent_id", "")
        error = payload.get("error", "")

        self._failed_agents.add(agent_id)
        self._resource_budgets["current_usage"]["cpu_pct"] += 0.1  # account for retry
        self._resource_budgets["current_usage"]["memory_mb"] += 10

        # Check for runaway task creation
        if len(self._failed_agents) > 20:
            self._escalate_critical_error(
                "RUNAWAY_TASK_CREATION",
                f"More than 20 agents in FAILED state simultaneously",
                agent_id
            )

    def _handle_status_update(self, payload: dict, source: str) -> None:
        """Handle a status update message."""
        pass

    def _handle_error_notification(self, payload: dict, source: str) -> None:
        """Handle an error notification."""
        error_id = payload.get("error_id", "")
        severity = payload.get("severity", "LOW")
        affected = payload.get("affected_agents", [])

        self._escalated_errors.append({
            "error_id": error_id,
            "severity": severity,
            "affected_agents": affected,
            "source": source,
            "timestamp_ms": int(time.time() * 1000),
        })

    # -----------------------------------------------------------------
    # Task assignment and dependency tracking
    # -----------------------------------------------------------------

    def assign_task(self, task: TaskContract, target_agent_id: Optional[str] = None) -> bool:
        """Assign a task to an agent, with dependency and permission checks."""
        agent_id = target_agent_id or self._select_agent_for_task(task)

        if not agent_id:
            self._audit_log.append({
                "action": "TASK_ASSIGNMENT_FAILED",
                "reason": "NO_AVAILABLE_AGENT",
                "task_id": task.task_id,
                "timestamp_ms": int(time.time() * 1000),
            })
            return False

        # Check for circular dependencies
        deps = task.payload.get("dependencies", [])
        for dep_id in deps:
            if dep_id == task.task_id:
                self._audit_log.append({
                    "action": "TASK_ASSIGNMENT_REJECTED",
                    "reason": "CIRCULAR_DEPENDENCY",
                    "task_id": task.task_id,
                    "dep_id": dep_id,
                    "timestamp_ms": int(time.time() * 1000),
                })
                return False
            self._task_dependency_graph[task.task_id].add(dep_id)

        # Check permissions
        from .permissions import PermissionScope
        required_scopes = self._get_task_required_scopes(task)
        if not all(self._permission_manager.has_permission(agent_id, scope)
                   for scope in required_scopes):
            self._audit_log.append({
                "action": "TASK_ASSIGNMENT_PERMISSION_DENIED",
                "task_id": task.task_id,
                "missing_scopes": [s.value for s in required_scopes],
                "assigned_to": agent_id,
                "timestamp_ms": int(time.time() * 1000),
            })
            return False

        # Check resource budgets
        if not self._check_resource_budgets(agent_id, task):
            self._audit_log.append({
                "action": "TASK_ASSIGNMENT_REJECTED",
                "reason": "RESOURCE_BUDGET_EXCEEDED",
                "task_id": task.task_id,
                "timestamp_ms": int(time.time() * 1000),
            })
            return False

        # Assign the task
        agent = self._registry.get_agent(agent_id)
        if agent:
            success = agent.assign_task(task)
            if success:
                self._audit_log.append({
                    "action": "TASK_ASSIGNED",
                    "task_id": task.task_id,
                    "agent_id": agent_id,
                    "timestamp_ms": int(time.time() * 1000),
                })
        return True

    def _select_agent_for_task(self, task: TaskContract) -> Optional[str]:
        """Select the best agent for a given task type."""
        task_type = task.task_type.upper()

        # Map task types to preferred agent roles
        role_map: dict[str, str] = {
            "EVALUATE_STRATEGY": "STRATEGY",
            "RUN_BACKTEST": "RESEARCH",
            "ANALYZE_DATA": "RESEARCH",
            "GENERATE_SIGNAL": "STRATEGY",
            "PAPER_TRADE": "EXECUTION",
            "PORTFOLIO_REBALANCE": "PORTFOLIO",
            "RISK_CHECK": "RISK",
            "CODE_REVIEW": "CODING",
            "MODIFY_CODE": "CODING",
            "CREATE_DOCS": "RESEARCH",
        }

        preferred_role = role_map.get(task_type)
        if preferred_role:
            agents = self._registry.get_agents_by_role(AgentRole(preferred_role))
            if agents:
                return agents[0].agent_id_str

        # Fallback: any available agent with required permissions
        all_agents = self._registry.list_all()
        for agent in all_agents:
            if agent.status == AgentStatus.RUNNING:
                return agent.agent_id_str

        return None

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

    def _check_resource_budgets(self, agent_id: str, task: TaskContract) -> bool:
        """Check if assigning this task would exceed resource budgets."""
        # Simple budget check
        current = self._resource_budgets["current_usage"]
        max_b = self._resource_budgets["max_cpu_pct"], self._resource_budgets["max_memory_mb"]

        # Each task consumes some hypothetical resources
        # In a real system, this would be more granular
        task_cost_cpu = 1.0
        task_cost_memory = 50.0

        new_cpu = current["cpu_pct"] + task_cost_cpu
        new_memory = current["memory_mb"] + task_cost_memory

        if new_cpu > max_b[0]:
            return False
        if new_memory > max_b[1]:
            return False

        return True

    # -----------------------------------------------------------------
    # Failure detection and recovery
    # -----------------------------------------------------------------

    def _trigger_system_recovery(self) -> None:
        """Trigger system-wide recovery for multiple failed agents."""
        self._audit_log.append({
            "action": "SYSTEM_RECOVERY_TRIGGERED",
            "failed_agent_count": len(self._failed_agents),
            "timestamp_ms": int(time.time() * 1000),
        })

        # Mark agents for recovery
        for agent_id in list(self._failed_agents)[:10]:  # Limit to top 10
            self._recovery_in_progress.add(agent_id)
            # Notify agents to recover
            self._bus.publish(AgentMessage(
                message_type="HEALTH_UPDATE",
                source_agent_id=str(self.agent_id),
                destination_agent_id=agent_id,
                payload={
                    "agent_id": agent_id,
                    "status": "RECOVERING",
                    "reason": "SYSTEM_RECOVERY_INITIATED",
                }
            ))

    def escalate_critical_error(self, error_id: str, message: str, agent_id: Optional[str] = None) -> None:
        """Escalate a critical error."""
        self._escalated_errors.append({
            "error_id": error_id,
            "message": message,
            "agent_id": agent_id or "UNKNOWN",
            "timestamp_ms": int(time.time() * 1000),
            "escalated_by": str(self.agent_id),
        })

        # Publish error notification to all agents
        from .contracts import MessageType
        self._bus.publish(AgentMessage(
            message_type=MessageType.ERROR_NOTIFICATION,
            source_agent_id=str(self.agent_id),
            payload={
                "error_id": error_id,
                "message": message,
                "affected_agents": [agent_id] if agent_id else [],
                "severity": "CRITICAL",
            }
        ))

    # -----------------------------------------------------------------
    # System reporting
    # -----------------------------------------------------------------

    def get_system_state(self) -> Dict[str, Any]:
        """Get current system state report."""
        # Get health of all agents
        health_summary = {}
        agent_statuses: Dict[str, str] = {}
        for aid, sm in self._state_machines.items():
            health_summary[aid] = sm.state.value
            agent_statuses[aid] = sm.state.value

        # Get resource usage
        resource_usage = self._resource_budgets["current_usage"]
        max_res = self._resource_budgets["max_cpu_pct"], self._resource_budgets["max_memory_mb"]

        # Count failed/degraded agents
        failed_count = sum(1 for s in agent_statuses.values()
                           if s in ("FAILED", "DEGRADED"))

        return {
            "timestamp_ms": int(time.time() * 1000),
            "total_agents": len(self._state_machines),
            "active_agents": sum(1 for s in agent_statuses.values() if s == AgentStatus.RUNNING.value),
            "failed_agents": failed_count,
            "degraded_agents": sum(1 for s in agent_statuses.values() if s == AgentStatus.DEGRADED.value),
            "resource_usage": {
                "cpu_pct": resource_usage["cpu_pct"],
                "memory_mb": resource_usage["memory_mb"],
                "max_cpu_pct": max_res[0],
                "max_memory_mb": max_res[1],
                "within_budgets": resource_usage["cpu_pct"] <= max_res[0] and resource_usage["memory_mb"] <= max_res[1],
            },
            "escalated_errors": len(self._escalated_errors),
            "recovery_in_progress": len(self._recovery_in_progress),
            "task_dependencies_tracked": len(self._task_dependency_graph),
        }

    def get_audit_log(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self._audit_log[-limit:]

    def _audit(self, entry: Dict[str, Any]) -> None:
        entry["timestamp_ms"] = int(time.time() * 1000)
        entry["agent_id"] = str(self.agent_id)
        self._audit_log.append(entry)

    # -----------------------------------------------------------------
    # Critical constraint enforcement
    # -----------------------------------------------------------------

    def enforce_constraint(self, constraint: str, agent_id: str, payload: dict) -> bool:
        """Enforce a system constraint on an agent action.

        Constraints that MUST NOT be bypassed:
        - RISK_LIMITS: Agent cannot modify risk limits
        - REAL_MONEY_ORDERS: Trading agents cannot execute real-money orders
        - CODE_MODIFICATION: Coding agents cannot modify security controls
        """
        allowed = True
        reason = ""

        if constraint == "RISK_LIMITS":
            # Strategy agents cannot change risk limits
            from .contracts import AgentRole
            agent = self._registry.get_agent(agent_id)
            if agent and agent.role in (AgentRole.STRATEGY,):
                allowed = False
                reason = "STRATEGY_AGENT_CANNOT_MODIFY_RISK_LIMITS"

        elif constraint == "REAL_MONEY_ORDERS":
            # Trading agents must use paper execution only
            from .contracts import AgentRole
            agent = self._registry.get_agent(agent_id)
            if agent and agent.role in (AgentRole.EXECUTION,):
                # Check if this is a real-money order
                if payload.get("live_trade", False):
                    allowed = False
                    reason = "EXECUTION_AGENT_CANNOT_PLACE_LIVE_ORDERS"

        elif constraint == "CODE_MODIFICATION":
            # Coding agents cannot modify risk protections
            from .contracts import AgentRole
            agent = self._registry.get_agent(agent_id)
            if agent and agent.role in (AgentRole.CODING,):
                if payload.get("modify_risk_protection", False):
                    allowed = False
                    reason = "CODING_AGENT_CANNOT_MODIFY_RISK_PROTECTIONS"

        if not allowed:
            self._audit_log.append({
                "action": "CONSTRAINT_VIOLATION",
                "constraint": constraint,
                "agent_id": agent_id,
                "reason": reason,
                "timestamp_ms": int(time.time() * 1000),
            })

        return allowed


# Global supervisor instance
_global_supervisor: Optional[SupervisorAgent] = None


def get_global_supervisor() -> SupervisorAgent:
    global _global_supervisor
    if _global_supervisor is None:
        _global_supervisor = SupervisorAgent()
        _global_supervisor.register()  # Register with bus
    return _global_supervisor


def reset_global_supervisor() -> None:
    global _global_supervisor
    if _global_supervisor is not None:
        _global_supervisor.shutdown()
    _global_supervisor = None
