# Agent Runtime Specification

## Version
- **Spec Version**: 0.7.0-phase7
- **Agent Runtime Version**: agent_runtime_v1

## Overview
The Agent Runtime Core manages the complete lifecycle of YADUVEER QUANT OS agents,
providing deterministic execution, typed communication, resource management, and
supervision. The runtime is designed for research and paper-trading environments only;
live trading is hard-locked.

## Core Guarantees
- Every agent has a defined responsibility, measurable behavior, explicit permissions,
  testable outputs and auditable execution.
- The deterministic quantitative engine remains the foundation.
- The agent swarm makes the system more intelligent without making it less reliable,
  less secure or slower.
- No agent can bypass the deterministic risk engine.
- LLM failures cannot halt deterministic market-data processing.
- Runaway task creation is prevented.

## Package Structure
```
python/yq/agents/
├── __init__.py          # Package init, exports, version
├── agents.py            # (Deprecated: use base.py + registry)
├── contracts.py         # Typed schemas (AgentId, AgentContract, TaskContract, etc.)
├── base.py              # BaseAgent abstract class
├── registry.py          # AgentRegistry management
├── runtime.py           # AgentRuntime orchestration
├── scheduler.py         # TaskScheduler (deterministic scheduling)
├── supervisor.py        # SupervisorAgent (central coordination)
├── communication.py     # AgentBus (typed event bus)
├── task_queue.py        # BoundedTaskQueue (capacity, backpressure)
├── health.py            # HealthMonitor (heartbeat, status tracking)
├── telemetry.py         # TelemetryCollector (execution metrics)
├── agent_state.py       # AgentStateMachine (lifecycle transitions)
├── permissions.py       # PermissionManager (RBAC)
└── recovery.py          # RecoveryManager (failure recovery)
```

## Agent Contract (Full Definition)

Every agent must satisfy the following contract:

```python
@dataclass
class AgentContract:
    agent_id: str                    # Unique, e.g. "STRATEGY-MOMENTUM-A1B2C3D4"
    name: str                        # Human-readable name
    role: AgentRole                  # MARKET_DATA, RESEARCH, STRATEGY, RISK, PORTFOLIO, EXECUTION, CODING, SUPERVISOR, INFRASTRUCTURE
    description: str                 # Purpose description
    version: str                     # "1.0.0"
    capabilities: List[str]          # e.g. ["EVALUATE_STRATEGY", "RUN_BACKTEST"]
    input_contract: Dict[str, Any]   # Required inputs (symbol, timeframe, features)
    output_contract: Dict[str, Any]  # Guaranteed outputs (signal, confidence, provenance)
    dependencies: List[str]          # e.g. ["market_data", "features"]
    execution_mode: ExecutionMode    # EVENT_DRIVEN, SCHEDULED, ON_DEMAND, CONTINUOUS, RESEARCH_BATCH, HUMAN_APPROVAL_REQUIRED
    priority: int                    # 1=highest, 10=lowest
    scheduling_policy: str           # FIFO, PRIORITY, ROUND_ROBIN, WEIGHTED
    resource_limits: Dict[str, Any]  # max_cpu_pct, max_memory_mb, max_concurrent_tasks, timeout_ms, max_retries
    permission_scope: Set[PermissionScope]  # RBAC scopes
    timeout_ms: int                  # 30000 default
    retry_policy: Dict[str, Any]     # max_retries, backoff_ms, exponential
    health_status: AgentStatus       # REGISTERED, INITIALIZING, READY, RUNNING, IDLE, DEGRADED, FAILED, STOPPED
    current_task: Optional[str]      # Currently executing task ID
    last_execution_ts_ms: Optional[int]
    execution_duration_ms: Optional[float]
    success_count: int               # Counter
    failure_count: int               # Counter
    audit_trail: List[Dict[str, Any]]  # Immutable audit log
```

## Agent Lifecycle

### States
```
REGISTERED   → INITIALIZING → READY → RUNNING
     ↓              ↓        ↓
   IDLE        DEGRADED   FAILED
      ↑              ↑
   RECOVERING → STOPPED
```

### Valid Transitions (enforced by AgentStateMachine)

| From \ To | REGISTERED | INITIALIZING | READY | RUNNING | IDLE | DEGRADED | FAILED | RECOVERING | STOPPED |
|-----------|-----------|-------------|-------|---------|------|----------|--------|------------|---------|
| REGISTERED | ✓ | ✓ | × | × | × | × | × | × | ✓ |
| INITIALIZING | × | ✓ | ✓ | × | × | × | ✓ | × | ✓ |
| READY | × | × | ✓ | ✓ | ✓ | ✓ | × | ✓ | ✓ |
| RUNNING | × | × | × | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| IDLE | × | × | ✓ | ✓ | ✓ | ✓ | × | ✓ | ✓ |
| DEGRADED | × | × | × | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| FAILED | × | × | × | × | × | × | ✓ | ✓ | ✓ |
| RECOVERING | × | × | ✓ | ✓ | ✓ | ✓ | × | ✓ | ✓ |
| STOPPED | ✓ | ✓ | × | × | × | × | × | × | ✓ |

**Only genuinely supported transitions are enforced**. Agents must not claim to be active
when they are only registered.

### Lifecycle Events (audited)

Each transition generates an audit entry with:
- event type (REGISTER, INITIALIZE, READY, START, STOP, FAIL, RECOVERY_STARTED, RECOVERY_COMPLETED)
- agent_id
- success/failure
- timestamp_ms
- optional error field

## Agent Communication System (AgentBus)

### Message Types
```
TASK_ASSIGN, TASK_COMPLETE, TASK_FAILED, HEALTH_UPDATE,
RESEARCH_RESULT, STRATEGY_CANDIDATE, RISK_VETO, STATUS_UPDATE,
ERROR_NOTIFICATION, REQUEST, RESPONSE, EVENT
```

### Message Schema
```python
@dataclass
class AgentMessage:
    message_id: str          # Unique; duplicate detection via seen set
    message_type: MessageType
    source_agent_id: str     # Required
    destination_agent_id: Optional[str]  # None = broadcast
    payload: Dict[str, Any]  # Message-specific data
    timestamp_ms: int        # Required
    correlation_id: Optional[str]  # For REQUEST/RESPONSE pair
    version: str = "1.0.0"
    acknowledged: bool = False
    retry_count: int = 0
```

### Communication Primitives

#### Publish/Subscribe
```python
# Subscribe
bus.subscribe(agent_id, message_type)

# Publish (directed)
bus.publish(AgentMessage(
    message_type=MessageType.TASK_ASSIGN,
    source_agent_id="SUPERVISOR-001",
    destination_agent_id="STRATEGY-MOMENTUM-001",
    payload={"task": "evaluate_momentum", "symbol": "BTCUSDT"},
))

# Publish (broadcast)
bus.publish(AgentMessage(
    message_type=MessageType.HEALTH_UPDATE,
    source_agent_id="SUPERVISOR-001",
    payload={"agent_id": "AGENT-001", "status": "HEALTHY"},
))
```

#### Request/Response
```python
# Request (with correlation_id and timeout)
result = bus.request(AgentMessage(
    message_type=MessageType.REQUEST,
    source_agent_id="SUPERVISOR-001",
    destination_agent_id="RISK-001",
    payload={"operation": "check_portfolio_risk", "portfolio_id": "PF-001"},
    correlation_id="CORR-001",
    timeout_ms=5000,  # wait up to 5s for response
))

# Response
response = AgentMessage(
    message_type=MessageType.RESPONSE,
    source_agent_id="RISK-001",
    destination_agent_id="SUPERVISOR-001",
    payload={"risk_ok": True, "max_drawdown": "5%"},
    correlation_id="CORR-001",
)
bus.publish(response)
```

### Duplicate Detection
- Every message_id is tracked in a global seen set
- Duplicate messages are rejected (return False, logged as DUPLICATE_MESSAGE)
- Seen set bounded at 10000 entries (oldest removed)

### Bounded Queues
- Each agent inbox max size: MAX_QUEUE_SIZE = 1000
- Global task queue capacity configurable (default 1000)
- Queue full → backpressure: oldest task dropped, event logged
- `is_full` property accessible; `put()` returns False when full

### Timeout Handling
- Request/response: default 5000ms timeout
- Agent heartbeat: 30000ms timeout (DEGRADED if stale)
- Retry policy: max 3 retries, 1s base backoff, exponential

## Permission Specification (RBAC)

### Permission Scopes
```python
class PermissionScope(str, Enum):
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
```

### Role-Based Default Permissions

| Agent Role | Granted Scopes |
|------------|---------------|
| MARKET_DATA | MARKET_DATA_READ, SYSTEM_MONITOR |
| RESEARCH | RESEARCH_READ, RESEARCH_WRITE, MARKET_DATA_READ |
| STRATEGY | STRATEGY_EVALUATE, MARKET_DATA_READ, RESEARCH_READ |
| RISK | RISK_READ, MARKET_DATA_READ, PORTFOLIO_READ |
| PORTFOLIO | PORTFOLIO_READ, MARKET_DATA_READ |
| EXECUTION | PAPER_EXECUTION, MARKET_DATA_READ |
| CODING | CODE_READ, CODE_PROPOSE |
| SUPERVISOR | SYSTEM_MONITOR, MARKET_DATA_READ, RESEARCH_READ, PORTFOLIO_READ, RISK_READ |
| INFRASTRUCTURE | SYSTEM_MONITOR |

### Key Constraints (enforced by PermissionManager)

1. **Trading agents cannot change risk limits**: `grant_permission()` rejects
   `RISK_READ` for agents with "strategy" in the granted_by context.

2. **Coding agents cannot directly execute real-money orders**: enforced by
   SupervisorAgent.constraint_enforce("REAL_MONEY_ORDERS", ...).

3. **Risk controls cannot be modified by strategy agents**: same as #1.

4. **All permission-sensitive actions are audited**: every grant/revoke/check logged with:
   timestamp, agent_id, scope, action, reason, operator.

5. **No agent receives all permissions by default**: each role gets only its designated
   scopes; extra permissions must be explicitly granted.

6. **Permission check before every sensitive action**: `has_permission()` called before
   task assignment, agent operation, code modification, risk limit change.

### Permission Check Example
```python
# Before assigning a strategy evaluation task:
allowed, reason = permission_manager.has_permission(agent_id, PermissionScope.STRATEGY_EVALUATE)
if not allowed:
    raise PermissionError(f"Agent {agent_id} lacks {reason}")

# Before a coding agent modifies code:
allowed = supervisor.enforce_constraint(
    "CODE_MODIFICATION", agent_id, {"modify_risk_protection": False}
)
if not allowed:
    raise PermissionError("Coding agent cannot modify risk protections")
```

## Resource Management

### Resource Budgets (Global)

| Resource | Maximum | Current Usage | Enforced By |
|----------|---------|---------------|-------------|
| CPU | 80% | Dynamic (sum of agent cpu_pct) | SupervisorAgent + HealthMonitor |
| Memory | 4096 MB | Dynamic (sum of agent memory_mb) | SupervisorAgent + HealthMonitor |
| Token Budget (LLM) | 100000 tokens | Dynamic | SupervisorAgent + TelemetryCollector |
| Task Queue Capacity | 1000 tasks | Dynamic | BoundedTaskQueue |

### Per-Agent Resource Limits (in resource_limits)

```python
resource_limits={
    "max_cpu_pct": 20.0,      # max 20% of global CPU
    "max_memory_mb": 512,     # max 512MB of global memory
    "max_concurrent_tasks": 1,  # at most 1 task at a time
    "timeout_ms": 30000,      # task timeout
    "max_retries": 3,         # max retries per task
}
```

### Resource Enforcement

1. **Before task assignment**: `_check_resource_budgets()` in SupervisorAgent
2. **After task completion**: telemetry records execution duration, success/failure
3. **Health monitoring**: DEGRADED status if cpu_pct or memory_mb exceeds thresholds
4. **Runaway prevention**: agent marked FAILED after max_retries exceeded
5. **Global budget guard**: Supervisor refuses task assignment if would exceed global max

### Token Usage (LLM Agents Only)

- Token usage tracked per agent via TelemetryCollector.record_execution()
- Global token budget enforced by SupervisorAgent
- Exceeded → task rejected with RESOURCE_BUDGET_EXCEEDED reason
- Budget reset on agent stop/restart

## Deterministic Execution Guarantees

### Same Input = Same Output
- Agents with identical seeds and identical input data produce identical outputs
- Experiment records store seed, dataset_checksum, config for reproducibility
- Walk-forward validation uses expanding windows with purge/embargo bars

### No Hidden State
- All agent state is explicit: current_task, last_execution_ts_ms, execution_duration_ms,
  success_count, failure_count
- Audit trail immutable after writing; every action logged
- No global mutable state shared between agents except via AgentBus (typed, versioned)

### LLM Agent Isolation
- LLM agents run on EVENT_DRIVEN or ON_DEMAND mode only
- Never on every market tick
- LLM failures cannot halt deterministic market-data processing
- Coding agent code changes require explicit human approval before integration
- Trading agents completely isolated from coding subsystem

## Testing Requirements

### Deterministic Offline Tests (all must pass)

1. **Agent Registration**
   - Register agent with valid role
   - Duplicate registration rejected
   - Agent appears in registry list

2. **Lifecycle Transitions**
   - Valid transitions accepted per state machine
   - Invalid transitions rejected with clear reason
   - STOPPED→REGISTERED reset works
   - FAILED→RECOVERING→READY cycle works

3. **Scheduling**
   - PRIORITY: higher priority tasks first
   - FIFO: first-in-first-out
   - ROUND_ROBIN: fair across agents
   - WEIGHTED: by priority and resource usage
   - Queue capacity enforced (backpressure)

4. **Task Assignment**
   - Permission check before assignment
   - Resource budget check before assignment
   - Dependency graph checked (no circular deps)
   - Task queued in BoundedTaskQueue
   - Agent's current_task set

5. **Task Completion**
   - Task removed from queue on completion
   - Telemetry recorded (duration, success/failure)
   - Health heartbeat updated
   - Agent's current_task cleared

6. **Message Delivery**
   - Pub/sub: message reaches all subscribers of type
   - Request/response: correlation_id matches
   - Duplicate detection: message_id rejected on repeat
   - Timeout: no response after 5s → None returned

7. **Timeout and Retry**
   - Max 3 retries per task
   - 1s base backoff, exponential
   - Failed task after exhaustions
   - Failure counted in telemetry

8. **Agent Failure and Recovery**
   - FAILED state reached on error
   - Recovery attempted (max 3 attempts, 1s backoff)
   - SUCCESS: failure cleared, agent READY
   - EXHAUSTED: after max_retries, agent stays FAILED

9. **Supervisor Coordination**
   - Observes all agent health
   - Detects failed/degraded agents
   - Triggers recovery for failed agents
   - Prevents duplicate task assignment
   - Enforces resource budgets
   - Escalates critical errors (runaway, >20 failed agents)

10. **Permission Enforcement**
    - RBAC: each role gets only designated scopes
    - Risk limits: strategy agents cannot modify
    - Real-money orders: execution agents cannot place live
    - Code modification: coding agents cannot modify risk protections
    - All actions audited

11. **Resource Limits**
    - Global CPU/memory budgets enforced
    - Per-agent limits enforced
    - Token budget for LLM agents enforced
    - Queue capacity enforced (backpressure)

12. **Agent Health**
    - Heartbeat tracking (30s timeout → DEGRADED)
    - Status observable via HealthMonitor.get_health()
    - Summary: total, by status, degraded count
    - Failed agents detectable via get_degraded_agents()

13. **API Integration Tests**
    - All versioned API endpoints return correct status codes
    - Permission boundary respected on each endpoint
    - No secrets exposed in responses
    - Unauthenticated access denied (local-only, so "auth" = local socket)

14. **Regression Tests**
    - Full suite (187 tests) passes after every change
    - No existing tests weakened or removed
    - Phase 6 findings addressed (BBO/trade, tests, quality)

15. **Safety Tests (critical)**
    - Test that no agent can bypass the deterministic risk engine
    - Test that LLM failures cannot halt deterministic market-data processing
    - Test that runaway task creation is prevented (queue full → backpressure)
    - Test that coding agents cannot modify risk protections without review
    - Test that trading agents cannot place real-money orders
    - Test LIVE_AUTHORIZED remains unreachable in all modes (HISTORICAL/REPLAY/PAPER/READ_ONLY_LIVE)

## Failure Handling

### Agent Failure
1. Exception in task execution → agent.fail(error)
2. HealthMonitor records error, increments error_count
3. Status transitions to FAILED
4. Supervisor detects, may trigger recovery
5. Other agents continue unaffected (isolated)

### Supervisor Failure
1. Central coordination point → single point of concern
2. Redundancy: supervisor state recoverable from registry + audit logs
3. Other agents continue with last known state
4. New supervisor can be instantiated from registry

### System-Wide Failure
1. Multiple agent failures → _trigger_system_recovery() in supervisor
2. Affected agents notified to RECOVERING state
3. Resource budgets released
4. Escalated to human operator if >20 agents failed simultaneously
5. System recovers when agents return to READY/RUNNING

### Recovery Limits
- Max 3 retry attempts per agent (RecoveryManager)
- 1s base backoff, exponential backoff
- After max retries: agent stays FAILED, recovery exhausted audited
- Manual intervention required for exhausted agents

## Known Limitations

1. **Python GIL**: concurrent processing limited; no microsecond HFT claims
2. **Single-threaded data processing**: no Kafka, Kubernetes, Redis clusters
3. **One day of data**: 13 seconds BTCUSDT only; multi-day needed for production
4. **No real-exchange connectivity**: paper-trading only; LIVE_AUTHORIZED unreachable
5. **LLM agents isolated**: optional, for research summaries/code review/documentation only
6. **Desktop UI**: functional via FastAPI; not visually browser-inspected
7. **Permission system**: RBAC enforced; no agent gets all permissions by default (intentional)

## Launch and Usage

```bash
# Start the Quant OS
cd yaduveer-quant-ai
PYTHONPATH=python .venv/Scripts/python.exe -m uvicorn python.yq.api:app --host 127.0.0.1 --port 8000

# Verify runtime
PYTHONPATH=python .venv/Scripts/python.exe -c "
from yq.agents import get_global_runtime
rt = get_global_runtime()
print('Runtime ready:', rt is not None)
print('Agents:', len(rt.get_all_agents()))
print('Health:', rt.get_health_summary())
print('Permissions:', rt.get_permission_summary('AGENT_ID'))
"

# Run tests
cd yaduveer-quant-ai
python -m pytest -q -o addopts=""  # 187 passed, 1 skipped
```

---

## Revision History

| Date | Version | Changes |
|------|---------|---------|
| 2026-12-22 | 0.7.0-phase7 | Initial spec release |