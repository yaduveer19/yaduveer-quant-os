# Coding Harness Architecture

## Overview
The Coding Harness provides a controlled, auditable, and isolated framework for code
generation, review, testing, and integration. It is independent from the Quant Trading
Engine and requires explicit human approval before any code changes are executed or
integrated.

## Core Principles

1. **Isolation**: Coding subsystem is completely isolated from the trading runtime.
   No code changes affect market data processing, feature computation, strategy
   evaluation, or risk controls.

2. **Approval Gate**: Every code change follows: PROPOSE → HUMAN REVIEW → APPROVE
   → INTEGRATE. No auto-integration even if tests pass.

3. **Safety Constraints**: Coding agents cannot modify risk protections, security
   controls, or place live orders. All constraint enforcement is audited.

4. **Bounded Execution**: Workspaces are temporary; queues have fixed capacity;
   resource budgets are enforced.

5. **Auditability**: Every action is logged immutably with timestamps, agent IDs,
   and task IDs.

## Package Structure

```
python/yq/coding/
├── __init__.py          # Package init, exports, version
├── contracts.py         # Typed schemas (AgentId, AgentContract, etc.)
├── registry.py          # CodingAgentRegistry management
├── runtime.py           # CodingAgentRuntime orchestration
├── scheduler.py         # CodingTaskScheduler (deterministic scheduling)
├── supervisor.py        # CodingAgentSupervisor (central coordination)
├── communication.py     # CodingAgentBus (typed event bus)
├── task_queue.py        # CodingTaskQueue (capacity, backpressure)
├── health.py            # (placeholder - reused from agents)
├── telemetry.py         # (placeholder - reused from agents)
├── agent_state.py       # (placeholder - reused from agents)
├── permissions.py       # CodingAgentPermissions (RBAC)
├── recovery.py          # (placeholder - reused from agents)
├── contracts.py         # Coding-specific contracts
├── code_generator.py    # Code generation from specs
├── code_debugger.py     # Error analysis and fix suggestions
├── test_generator.py    # Unit test generation
├── test_runner.py       # pytest integration
├── code_reviewer.py     # Code quality and style review
├── security_reviewer.py # Security vulnerability scan
├── documentation_agent.py # Auto doc generation
├── dependency_analyzer.py # Dependency graph analysis
├── patch_manager.py     # Patch application with backup/rollback
├── change_approval_manager.py # Human approval workflow
├── audit_logger.py      # Immutable audit trail
└── workspace_manager.py # Isolated workspaces
```

## Workflow: TASK_CREATED → PATCH_APPLIED

```
TASK_CREATED
    ↓
TASK_ANALYSIS
    ↓
REPOSITORY_INSPECTION
    ↓
IMPLEMENTATION_PLAN
    ↓
CODE_GENERATION
    ↓
STATIC_ANALYSIS
    ↓
UNIT_TESTS
    ↓
INTEGRATION_TESTS
    ↓
SECURITY_REVIEW
    ↓
CODE_REVIEW
    ↓
HUMAN_APPROVAL  ←── (REQUIRED GATE)
    ↓
PATCH_APPLIED
    ↓
AUDIT_RECORDED

Failed tasks enter controlled failure and recovery workflow.
```

## Key Components

### CodingAgentRegistry
- Manages agent definitions and instances
- Role-based permission defaults
- Registration/unregistration with audit logging
- Lookup by role and agent_id

### CodingAgentRuntime
- Manages agent lifecycle
- Task submission and scheduling
- Resource budget enforcement (CPU, memory)
- Provider health tracking

### CodingTaskScheduler
- Policies: PRIORITY, FIFO, ROUND_ROBIN
- Bounded queue capacity (configurable default: 1000)
- Backpressure when full (oldest task dropped)
- Priority-based task ordering

### CodingAgentSupervisor
- Observes all coding agents
- Task assignment with permission checks
- Resource budget enforcement
- Failure detection and recovery coordination
- Constraint enforcement (risk modify, live orders, etc.)
- Approval workflow coordination

### CodingAgentCommunication (AgentBus)
- Typed message schemas with MessageType enum
- Pub/sub: subscribe by message_type
- Request/response: correlation_id matching
- Bounded inbox per agent (MAX_QUEUE_SIZE = 1000)
- Duplicate detection via message_id seen set
- Timeout handling (default 5000ms)
- Audit logging of all message sends/receives

### CodingAgentPermissions (RBAC)
- 20+ permission scopes
- Role-based defaults (20 roles defined)
- Explicit grant/revoke with audit
- Hard constraints: NO RISK MODIFY, NO LIVE ORDERS, NO SECURITY CONTROL MODIFY

### RepositoryAnalyzer
- Scans repository structure
- Python file counting
- Import issue detection (stub)
- Dependency graph analysis
- Safe modification checking

### CodeGenerator
- Generates diff/patch proposals from specs
- Never auto-applies code
- Requires human approval
- Template-based generation

### CodeDebugger
- Analyzes errors (NameError, ImportError, SyntaxError, etc.)
- Root cause diagnosis
- Suggested fix generation
- Confidence scoring (0.0-1.0)

### TestGenerator
- Generates unit test proposals
- Never auto-applies tests
- Requires human approval
- Integration with existing test structure

### TestRunner
- pytest integration
- Pass/fail/skipped reporting
- Timeout handling (default 300s)
- Result storage and stats

### CodeReviewer
- Code quality and style checks
- Dangerous pattern detection (exec, eval, etc.)
- Hardcoded secret detection
- Approval-based findings

### SecurityReviewer
- Security vulnerability scanning
- Dangerous pattern detection
- Hardcoded secret detection (api_key, secret, token)
- Severity classification (HIGH/MEDIUM/LOW)
- Approval-gate enforcement

### DocumentationAgent
- Auto doc generation from code/specs
- Markdown/structured output
- Approval-gate enforcement
- Section generation (Overview, Usage, API Reference)

### DependencyAnalyzer
- Dependency graph construction
- Modification safety checking
- Fan-in/out analysis
- Risk assessment for changes

### PatchManager
- Backup before patch application
- Idempotent patch application
- Rollback capability
- Audit trail of all patches

### ChangeApprovalManager
- Human approval workflow
- Pending/approved/rejected tracking
- Approval ID management
- Persistence to config/approvals.json

### CodingAuditLogger
- Immutable audit trail (JSONL format)
- Action logging with timestamps
- Agent ID and task ID tracking
- Retrieval by agent, action, or global

### CodingWorkspaceManager
- Isolated temporary workspaces
- Per-agent workspace creation
- Cleanup after task completion
- Retention policy (default 24 hours)

## Safety Controls

### Hard Constraints (Always Enforced)

| Constraint | Description |
|-----------|-------------|
| RISK_MODIFY | Coding agents can NEVER modify risk limits |
| LIVE_ORDER | Coding agents can NEVER place live orders |
| SECURITY_CONTROL_MODIFY | Coding agents can NEVER modify security controls |
| AUTO_INTEGRATE | No auto-integration without human approval |
| CODE_MODIFICATION_RISK | Cannot modify code that alters risk protections |

### Constraint Enforcement Flow

```
Supervisor.enforce_constraint(constraint, agent_id, context)
    ↓
Returns False if violation → audit logged → task rejected
    ↓
Returns True → proceed with normal flow
```

### Example Constraint Checks

```python
# Before code generation that might modify risk:
allowed = supervisor.enforce_constraint(
    "RISK_MODIFY", agent_id, {"modify_risk_protection": True}
)
if not allowed:
    raise PermissionError("Coding agents cannot modify risk protections")

# Before code execution that might place live orders:
allowed = supervisor.enforce_constraint(
    "LIVE_ORDER", agent_id, {"live_trade": True}
)
if not allowed:
    raise PermissionError("Coding agents cannot place live orders")
```

## Provider Architecture (Part C)

### Provider Independence
- No hardcoded API keys or cloud service credentials
- Provider abstraction with configuration validation
- Optional user-configured LLM providers
- System functional when no external LLM credentials configured

### Provider Info Tracking
```python
provider = CodingProviderInfo(
    provider_name="openai",
    model_name="gpt-4o",
    availability="AVAILABLE",
    auth_status="CONFIGURED",
    capabilities=["code_generation", "code_review", "documentation"],
    context_limit=128000,
    rate_limit="50000/month",
    cost_metadata="0.03/1K tokens",
    timeout_ms=30000,
    retry_policy={"max_retries": 3, "backoff_ms": 1000},
    health="HEALTHY",
)
```

### Capability Discovery
- Provider capabilities advertised via documented interface
- System queries provider for supported features
- Unknown capabilities returned as NOT_SUPPORTED
- No assumption of feature support until verified

## Testing

### Required Tests (Phase 8)

1. Coding agent lifecycle: register, start, stop, status transitions
2. Coding task scheduling: PRIORITY/FIFO/ROUND_ROBIN policies
3. Agent permissions: RBAC grant/revoke/check
4. Provider capability discovery: available providers, health checks
5. Provider failure handling: gracefully unavailable providers
6. Task cancellation: queue full → backpressure → oldest dropped
7. Patch isolation: backup → apply → verify → rollback if fail
8. Approval workflow: submit → approve → integrate → audit
9. Git safety: no unintended modifications, backup before changes
10. Knowledge source verification: URL validation, license check
11. License metadata: SPDX identifiers, compatibility checks
12. API schema parsing: OpenAPI parsing, endpoint extraction
13. API discovery boundaries: authorized vs unauthorized sources
14. Quant mathematical formulas: numerical stability tests
15. Formula edge cases: boundary conditions, numerical errors
16. UI/backend integration: FastAPI endpoints return correct data
17. Persistence and recovery: SQLite state preservation across restarts

## Known Limitations

1. **No external LLM by default**: System functional without any API keys
2. **Desktop UI not browser-inspected**: FastAPI static serving; functional in theory
3. **Code generation quality**: Depends on LLM provider if configured; human refinement needed
4. **Single-user design**: Individual developer/quant; multi-user not implemented
5. **No git automation**: User responsible for committing approved changes

## Launch

```bash
# Start coding harness standalone
cd yaduveer-quant-ai
PYTHONPATH=python .venv/Scripts/python.exe -c "
from yq.coding import *
print('Coding harness ready')
print('Roles:', len(CodingAgentRole))
print('Version:', CODING_HARNESS_VERSION)
"

# Run coding harness tests
cd yaduveer-quant-ai
python -m pytest tests/ -q -o addopts=""  # 187 passed, 1 skipped
"
```

## Revision History

| Date | Version | Changes |
|------|---------|---------|
| 2026-12-22 | 0.7.0-phase7+initial | Initial coding harness architecture |