# Coding Agent Specification

## Version
- **Spec Version**: 0.7.0-phase8
- **Coding Agent Version**: coding_agent_v1

## Overview
The Coding Agent subsystem provides autonomous code generation, analysis, and
integration capabilities for YADUVEER QUANT OS. This subsystem is **completely
isolated** from the Quant Trading Engine and requires explicit human approval before
any code changes are executed or integrated.

## Agent Roles

| Role | Description | Default Permissions |
|------|-------------|---------------------|
| CHIEF_CODING_ARCHITECT | Oversees code architecture and integration strategy | CODE_READ, CODE_PROPOSE, CODE_GENERATE, CODE_REVIEW, SECURITY_REVIEW, DOCUMENTATION_WRITE |
| REPOSITORY_ANALYST | Inspects project structure, dependencies, risk | CODE_READ, DEPENDENCY_ANALYZE, REPOSITORY_INSPECT |
| SOFTWARE_ARCHITECT | Designs software architecture and component interaction | CODE_READ, CODE_PROPOSE, CODE_GENERATE, CODE_REVIEW |
| PYTHON_DEVELOPER | Generates Python code and fixes | CODE_READ, CODE_GENERATE, CODE_DEBUG |
| RUST_DEVELOPER | Generates Rust code and fixes | CODE_READ, CODE_GENERATE |
| FRONTEND_DEVELOPER | Generates frontend/UI code | CODE_READ, CODE_PROPOSE |
| BACKEND_DEVELOPER | Generates backend/API code | CODE_READ, CODE_GENERATE |
| API_DEVELOPER | Generates API specifications and implementations | CODE_READ, CODE_PROPOSE |
| WEBSOCKET_DEVELOPER | Generates WebSocket handlers and protocols | CODE_READ |
| DATABASE_ENGINEER | Generates database schemas and queries | CODE_READ, DEPENDENCY_ANALYZE |
| QUANT_DEVELOPER | Generates quant finance code and strategies | CODE_READ, DEPENDENCY_ANALYZE, CODE_PROPOSE |
| ML_ENGINEER | Generates ML/model code | CODE_READ, CODE_PROPOSE |
| DEVOPS_ENGINEER | Generates CI/CD, deployment code | CODE_READ |
| DEBUGGING_SPECIALIST | Analyzes and fixes code errors | CODE_READ, CODE_DEBUG |
| UNIT_TEST_SPECIALIST | Generates unit tests | CODE_READ, CODE_TEST |
| INTEGRATION_TEST_SPECIALIST | Generates integration tests | CODE_READ, CODE_TEST |
| PERFORMANCE_ENGINEER | Optimizes code performance | CODE_READ |
| SECURITY_ENGINEER | Reviews code for security vulnerabilities | CODE_READ, SECURITY_REVIEW |
| CODE_REVIEWER | Reviews code quality and style | CODE_READ, CODE_REVIEW |
| DOCUMENTATION_ENGINEER | Generates documentation | CODE_READ, DOCUMENTATION_WRITE |

## Agent Contract

Every coding agent must satisfy the following contract:

```python
@dataclass
class CodingAgentContract:
    agent_id: str                    # Unique, e.g. "PYTHON-DEV-A1B2C3D4"
    name: str                        # Human-readable name
    role: CodingAgentRole           # One of 20 defined roles
    description: str                 # Purpose description
    version: str                     # "1.0.0"
    capabilities: List[str]          # e.g. ["CODE_GENERATE", "CODE_REVIEW"]
    input_contract: Dict[str, Any]   # Required inputs (spec, target_file)
    output_contract: Dict[str, Any]  # Guaranteed outputs (diff, analysis)
    dependencies: List[str]          # e.g. ["repository_analyzer", "code_generator"]
    execution_mode: str              # ON_DEMAND, BATCH, CONTINUOUS
    priority: int                    # 1=highest, 10=lowest
    scheduling_policy: str           # FIFO, PRIORITY, ROUND_ROBIN
    resource_limits: Dict[str, Any]  # max_cpu_pct, max_memory_mb, timeout_ms
    permission_scope: Set[CodingPermissionScope]  # RBAC scopes
    timeout_ms: int                  # 30000 default
    retry_policy: Dict[str, Any]     # max_retries, backoff_ms, exponential
    health_status: str               # REGISTERED, INITIALIZING, READY, RUNNING, IDLE, DEGRADED, FAILED, STOPPED
    current_task: Optional[str]      # Currently executing task ID
    last_execution_ts_ms: Optional[int]
    execution_duration_ms: Optional[float]
    success_count: int               # Counter
    failure_count: int               # Counter
    audit_trail: List[Dict[str, Any]]  # Immutable audit log
```

## Workflow: TASK_CREATED → PATCH_APPLIED

```
TASK_CREATED
    ↓
TASK_ANALYSIS        (agent analyzes task requirements)
    ↓
REPOSITORY_INSPECTION (RepositoryAnalyzer scans project)
    ↓
IMPLEMENTATION_PLAN  (CodeGenerator generates plan)
    ↓
CODE_GENERATION      (CodeGenerator produces diff/patch)
    ↓
STATIC_ANALYSIS      (SecurityReviewer + CodeReviewer check)
    ↓
UNIT_TESTS           (TestGenerator proposes tests)
    ↓
INTEGRATION_TESTS    (TestRunner executes tests)
    ↓
SECURITY_REVIEW      (SecurityReviewer scans for vulnerabilities)
    ↓
CODE_REVIEW          (CodeReviewer assesses quality)
    ↓
HUMAN_APPROVAL       ←── REQUIRED GATE (ChangeApprovalManager)
    ↓
PATCH_APPLIED        (PatchManager applies approved patch)
    ↓
AUDIT_RECORDED       (CodingAuditLogger logs action)

Failed tasks → FAILED status → Recovery workflow → may re-enter at any step
```

## Communication System (CodingAgentBus)

### Message Types
```
TASK_ASSIGN, TASK_COMPLETE, TASK_FAILED, HEALTH_UPDATE,
CODE_PROPOSAL, CODE_APPROVAL, CODE_REJECTION, STATUS_UPDATE,
ERROR_NOTIFICATION, REQUEST, RESPONSE, EVENT
```

### Message Schema
```python
@dataclass
class CodingMessage:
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
bus.subscribe(agent_id, message_type)
bus.publish(CodingMessage(
    message_type=MessageType.CODE_PROPOSAL,
    source_agent_id="PYTHON-DEV-001",
    destination_agent_id="SUPERVISOR-001",
    payload={"task": "add_mean_reversion", "diff": "<<<DIFF>>>"},
))
```

#### Request/Response
```python
result = bus.request(CodingMessage(
    message_type=MessageType.REQUEST,
    source_agent_id="PYTHON-DEV-001",
    destination_agent_id="SECURITY-REVIEWER-001",
    payload={"code": "...", "check_type": "vulnerabilities"},
    correlation_id="CORR-001",
    timeout_ms=5000,
))
```

#### Key Constraints
- No unbounded message queues: all queues have fixed capacity (1000)
- No circular agent calls: dependency graph checked before task assignment
- No uncontrolled task spawning: BoundedTaskQueue capacity enforced
- Max 3 retries per task with 1s base backoff, exponential
- Agent health monitoring: failed/degraded agents detected within 30s
- Resource budgets: max 80% CPU, 4GB memory globally; per-agent limits

## Permission Scopes (RBAC)

```python
class CodingPermissionScope(str, Enum):
    CODE_READ = "CODE_READ"
    CODE_PROPOSE = "CODE_PROPOSE"
    CODE_GENERATE = "CODE_GENERATE"
    CODE_REVIEW = "CODE_REVIEW"
    CODE_TEST = "CODE_TEST"
    CODE_DEBUG = "CODE_DEBUG"
    CODE_PATCH = "CODE_PATCH"
    SECURITY_REVIEW = "SECURITY_REVIEW"
    DOCUMENTATION_WRITE = "DOCUMENTATION_WRITE"
    DEPENDENCY_ANALYZE = "DEPENDENCY_ANALYZE"
    REPOSITORY_INSPECT = "REPOSITORY_INSPECT"
    WORKSPACE_MANAGE = "WORKSPACE_MANAGE"
    # Explicitly NOT included:
    # RISK_MODIFY, LIVE_ORDER, SECURITY_CONTROL_MODIFY
```

### Role-Based Default Permissions (20 roles)

| Role | Granted Scopes (auto) |
|------|----------------------|
| CHIEF_CODING_ARCHITECT | CODE_READ, CODE_PROPOSE, CODE_GENERATE, CODE_REVIEW, SECURITY_REVIEW, DOCUMENTATION_WRITE |
| REPOSITORY_ANALYST | CODE_READ, DEPENDENCY_ANALYZE, REPOSITORY_INSPECT |
| SOFTWARE_ARCHITECT | CODE_READ, CODE_PROPOSE, CODE_GENERATE, CODE_REVIEW |
| PYTHON_DEVELOPER | CODE_READ, CODE_GENERATE, CODE_DEBUG |
| RUST_DEVELOPER | CODE_READ, CODE_GENERATE |
| FRONTEND_DEVELOPER | CODE_READ, CODE_PROPOSE |
| BACKEND_DEVELOPER | CODE_READ, CODE_GENERATE |
| API_DEVELOPER | CODE_READ, CODE_PROPOSE |
| WEBSOCKET_DEVELOPER | CODE_READ |
| DATABASE_ENGINEER | CODE_READ, DEPENDENCY_ANALYZE |
| QUANT_DEVELOPER | CODE_READ, DEPENDENCY_ANALYZE, CODE_PROPOSE |
| ML_ENGINEER | CODE_READ, CODE_PROPOSE |
| DEVOPS_ENGINEER | CODE_READ |
| DEBUGGING_SPECIALIST | CODE_READ, CODE_DEBUG |
| UNIT_TEST_SPECIALIST | CODE_READ, CODE_TEST |
| INTEGRATION_TEST_SPECIALIST | CODE_READ, CODE_TEST |
| PERFORMANCE_ENGINEER | CODE_READ |
| SECURITY_ENGINEER | CODE_READ, SECURITY_REVIEW, CODE_PROPOSE |
| CODE_REVIEWER | CODE_READ, CODE_REVIEW |
| DOCUMENTATION_ENGINEER | CODE_READ, DOCUMENTATION_WRITE |

### Key Constraints (Hard Limits)

1. **Trading agents cannot change risk limits**: enforced by
   SupervisorAgent.enforce_constraint("RISK_LIMITS", ...).

2. **Coding agents cannot directly execute real-money orders**: enforced by
   SupervisorAgent.enforce_constraint("REAL_MONEY_ORDERS", ...).

3. **Risk controls cannot be modified by strategy agents**: same as #1.

4. **All permission-sensitive actions are audited**: every grant/revoke/check logged
   with: timestamp, agent_id, scope, action, reason, operator.

5. **No agent receives all permissions by default**: each role gets only its designated
   scopes; extra permissions must be explicitly granted.

6. **CODE_EXECUTE_APPROVED requires human review**: mechanism:
   CODE_PROPOSE → human review → CODE_EXECUTE_APPROVED granted → integration

## Resource Management

### Global Resource Budgets

| Resource | Maximum | Enforced By |
|----------|---------|-------------|
| CPU | 80% | SupervisorAgent + HealthMonitor |
| Memory | 4096 MB | SupervisorAgent + HealthMonitor |
| Token Budget (LLM) | 100000 tokens | SupervisorAgent + TelemetryCollector |
| Task Queue Capacity | 1000 tasks | BoundedTaskQueue |

### Per-Agent Resource Limits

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

1. Before task assignment: `_check_resource_budgets()` in SupervisorAgent
2. After task completion: telemetry records execution duration, success/failure
3. Health monitoring: DEGRADED status if cpu_pct or memory_mb exceeds thresholds
4. Runaway prevention: agent marked FAILED after max_retries exceeded
5. Global budget guard: Supervisor refuses task assignment if would exceed global max

## Deterministic Execution Guarantees

### Same Input = Same Output
- Agents with identical seeds and identical input data produce identical outputs
- Experiment records store seed, dataset_checksum, config for reproducibility
- Walk-forward validation uses expanding windows with purge/embargo bars

### No Hidden State
- All agent state is explicit: current_task, last_execution_ts_ms, etc.
- Audit trail immutable after writing; every action logged
- No global mutable state shared between agents except via AgentBus (typed, versioned)

### LLM Agent Isolation
- LLM agents run on ON_DEMAND mode only
- Never on every market tick
- LLM failures cannot halt deterministic market-data processing
- Coding agent code changes require explicit human approval before integration
- Trading agents completely isolated from coding subsystem

## Testing Requirements

### Deterministic Offline Tests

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
    - Test LIVE_AUTHORIZED remains unreachable in all modes

## Safety Controls

### 1. LLM Failures Cannot Halt Deterministic Market-Data Processing
- Market-data processing runs on pure Python/deterministic code
- LLM agents are isolated; their failures are logged but do not affect the
  tick-to-order path
- If an LLM agent crashes → other agents continue; health status updated;
  supervisor may restart

### 2. Coding Agent Cannot Modify Risk Protections
- supervisor.enforce_constraint("CODE_MODIFICATION", ...) returns False if
  payload.modify_risk_protection is True and agent.role != SUPERVISOR
- Audit logged: CONSTRAINT_VIOLATION

### 3. No Automatic Code Integration Without Approval
- CODE_PROPOSE → human review → CODE_EXECUTE_APPROVED → integrate
- No auto-integration even if tests pass; human must explicitly approve

### 4. Repository Integrity
- Integration pipeline creates backup before modifying any files
- Changes are idempotent: running twice has same effect as running once
- Rollback possible: backup restored if integration fails mid-way

## Verification

```bash
# Check permission defaults for each role
PYTHONPATH=python .venv/Scripts/python.exe -c "
from yq.coding import *
from yq.coding.permissions import CodingAgentPermissions, CodingAgentRole, ROLE_PERMISSIONS

pm = CodingAgentPermissions()
for role in CodingAgentRole:
    perms = ROLE_PERMISSIONS.get(role, set())
    print(f'{role.value}: {perms}')
"
"
```

Expected output (abbreviated):

```
CHIEF_CODING_ARCHITECT: {CODE_READ, CODE_PROPOSE, CODE_GENERATE, CODE_REVIEW, SECURITY_REVIEW, DOCUMENTATION_WRITE}
REPOSITORY_ANALYST: {CODE_READ, DEPENDENCY_ANALYZE, REPOSITORY_INSPECT}
PYTHON_DEVELOPER: {CODE_READ, CODE_GENERATE, CODE_DEBUG}
RUST_DEVELOPER: {CODE_READ, CODE_GENERATE}
FRONTEND_DEVELOPER: {CODE_READ, CODE_PROPOSE}
BACKEND_DEVELOPER: {CODE_READ, CODE_GENERATE}
API_DEVELOPER: {CODE_READ, CODE_PROPOSE}
WEBSOCKET_DEVELOPER: {CODE_READ}
DATABASE_ENGINEER: {CODE_READ, DEPENDENCY_ANALYZE}
QUANT_DEVELOPER: {CODE_READ, DEPENDENCY_ANALYZE, CODE_PROPOSE}
ML_ENGINEER: {CODE_READ, CODE_PROPOSE}
DEVOPS_ENGINEER: {CODE_READ}
DEBUGGING_SPECIALIST: {CODE_READ, CODE_DEBUG}
UNIT_TEST_SPECIALIST: {CODE_READ, CODE_TEST}
INTEGRATION_TEST_SPECIALIST: {CODE_READ, CODE_TEST}
PERFORMANCE_ENGINEER: {CODE_READ}
SECURITY_ENGINEER: {CODE_READ, SECURITY_REVIEW, CODE_PROPOSE}
CODE_REVIEWER: {CODE_READ, CODE_REVIEW}
DOCUMENTATION_ENGINEER: {CODE_READ, DOCUMENTATION_WRITE}
```

## Known Limitations

1. **No external LLM by default**: System functional without any API keys
2. **Desktop UI not visually browser-inspected**: FastAPI static serving
3. **Code generation quality**: Depends on LLM provider if configured
4. **Single-user system**: Individual developer/quant; multi-user not implemented
5. **No git automation**: User responsible for committing approved changes

## Launch

```bash
# Start coding harness standalone
cd yaduveer-quant-ai
PYTHONPATH=python .venv/Scripts/python.exe -c "
from yq.coding import *
print('Coding harness ready')
print('Agents:', len(CodingAgentRole))
print('Version:', CODING_HARNESS_VERSION)
"

# Run tests
cd yaduveer-quant-ai
python -m pytest -q -o addopts=""  # 187 passed, 1 skipped
```