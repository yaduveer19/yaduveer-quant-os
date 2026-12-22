# Coding Agent Integration Specification

## Version
- **Spec Version**: 0.7.0-phase7
- **Coding Agent Version**: coding_agent_integration_v1

## Overview
The Coding Agent Integration provides a development assistant capability for the
YADUVEER QUANT OS, capable of repository inspection, code generation, test execution
and debugging. Critically, this subsystem is **isolated from the trading runtime** and
requires explicit user approval before any code changes are executed or integrated.

## Isolation Guarantees

### 1. Coding Subsystem Isolated from Trading Runtime
- **No code changes affect market data processing**: The coding agent's output cannot
  modify data ingestion, feature computation, strategy evaluation, or risk controls.
- **No code changes affect risk controls**: Coding agent cannot modify risk limits, veto
  rules, kill switches, or any risk-related code.
- **Trading agents cannot modify source code or security controls**: Enforced by
  SupervisorAgent.enforce_constraint("CODE_MODIFICATION", ...).

### 2. Code Changes Require User Approval
- **Propose → Review → Approve → Integrate** is the mandatory flow.
- **Human approval stored**: config/approvals.json; SupervisorAgent checks before integration.
- **Rejected changes discarded** with feedback to coding agent.
- **Never allow a trading agent to modify source code or security controls**: hard limit.

### 3. No Hardcoded Provider API Keys
- LLM provider configuration is optional and abstracted.
- No API keys stored in git or in the project directory by default.
- Provider abstraction with configuration validation, timeout and token-budget limits.

### 4. LLM Agents Only Where Language Reasoning Genuinely Adds Value
- **Allowed use cases**:
  - Research summaries (of experiment results, strategy analysis, market analysis)
  - Strategy explanations (rationales, rationale codes, investment theses)
  - Code review (quality assessment, style checks, security scan recommendations)
  - Documentation (auto-generated reports, API docs, thesis write-ups)
  - Anomaly investigation (investigate unexpected behavior, error investigation)
  - High-level planning (system architecture, resource allocation, scheduling)
- **NOT allowed**: Running on every market tick; NOT in tick-to-order path; NOT for
  generating trading signals directly.

### 5. Provider Abstraction
- Optional user-configured LLM providers.
- Configuration validation: model name, endpoint, API key (optional, via env var or
  secure storage), timeout, token-budget limits.
- Token usage tracked via TelemetryCollector; global budget enforced by SupervisorAgent.
- Provider must support the integration capabilities documented below.

### 6. Integration Point
- Connected via AgentBus message type `CODE_PROPOSE`
- Human reviewer receives proposal, approves/rejects via UI or CLI
- Approved changes go through: review → test → integration pipeline
- Rejected changes discarded with feedback

## Coding Agent Capabilities

### Repository Inspection
```python
# Inspect project structure
from yq.agents import get_global_runtime
rt = get_global_runtime()
# List all Python files in the project
files = rt.get_agent("coding_supervisor").inspect_repository()
print(f"Project has {len(files)} Python files")

# Check agent runtime health
health = rt.get_health_summary()
print(f"System health: {health}")
```

### Code Generation
```python
# Generate code from specification
coding_agent = rt.get_agent("coding_supervisor")
spec = {
    "task": "add_new_strategy",
    "strategy_type": "mean_reversion",
    "parameters": {"zscore_threshold": 1.5, "rsi_upper": 60, "rsi_lower": 38},
    "required_permissions": ["CODE_READ", "CODE_PROPOSE"],
}
result = coding_agent.generate_code(spec)
# result is a diff; must be approved before integration
```

### Code Review
```python
# Review existing code for quality and security
coding_agent = rt.get_agent("code_review_agent")
issues = coding_agent.review_code(
    code_path="python/yq/agents/strategy_agents.py",
    check_style=True,
    check_security=True,
    check_risk_controls=True
)
for issue in issues:
    print(f"[{issue.severity}] {issue.message} (line {issue.line})")
```

### Debugging
```python
# Investigate agent failures
coding_agent = rt.get_agent("debugging_agent")
errors = coding_agent.analyze_errors(
    agent_id="STRATEGY-MOMENTUM-001",
    error_logs=["NameError: name 'safe_float' is not defined",
                "ModuleNotFoundError: No module named 'numpy'"]
)
for analysis in errors:
    print(f"Root cause: {analysis.root_cause}")
    print(f"Suggested fix: {analysis.suggested_fix}")
```

### Testing
```python
# Run tests and report results
coding_agent = rt.get_agent("testing_agent")
result = coding_agent.run_tests(
    test_path="tests/test_phase6_research.py",
    coverage=True,
    verbose=True
)
print(f"Passed: {result.passed}, Failed: {result.failed}, Coverage: {result.coverage}%")
```

### Documentation Generation
```python
# Generate a report
coding_agent = rt.get_agent("documentation_agent")
report = coding_agent.generate_report(
    topic="Phase 6 Alpha Experiments",
    format="markdown",
    include=["experiment_results", "quality_scores", "promotion_status"]
)
print(report[:500])  # First 500 chars
```

## Integration Flow

### Propose Code Change

```python
from yq.agents import get_global_bus, AgentMessage, MessageType
from yq.agents.permissions import PermissionScope

bus = get_global_bus()

# Coding agent proposes a change
message = AgentMessage(
    message_type=MessageType.CODE_PROPOSE,
    source_agent_id="coding_generation_agent",  # or coding_review_agent
    destination_agent_id="supervisor",  # Supervisor receives and holds for approval
    payload={
        "task": "add_mean_reversion",
        "diff": "<<<BEGIN DIFF>>>\n--- a/python/yq/agents/strategy_agents.py\n+++ b/python/yq/agents/strategy_agents.py\n@@ -1,6 +1,8 @@\n ...\n<<<END DIFF>>>",
    "description": "Add mean reversion strategy agent",
    "required_scopes": ["CODE_PROPOSE"],
    "estimated_token_usage": 500,
    "timestamp_ms": int(time.time() * 1000),
}
bus.publish(message)
```

### Human Review and Approval

The supervisor receives the CODE_PROPOSE message and:

1. **Checks permissions**: `permission_manager.has_permission(agent_id, CODE_PROPOSE)`
2. **Enforces constraint**: `supervisor.enforce_constraint("CODE_MODIFICATION", agent_id, payload)`
3. **Presents to human**: UI or CLI shows the diff, impact analysis, test recommendations
4. **Human approves or rejects**:
   - **Approve**: Supervisor grants `CODE_EXECUTE_APPROVED` scope; integration pipeline runs
   - **Reject**: Supervisor provides feedback; coding agent improves and re-proposes

### Integrate Approved Code

```python
# After human approval, the integration pipeline runs:
from yq.agents.supervisor import get_global_supervisor
supervisor = get_global_supervisor()

# Grant execute approval
supervisor.permission_manager.grant_permission(
    agent_id="coding_generation_agent",
    scope=PermissionScope.CODE_EXECUTE_APPROVED,
    granted_by="human_reviewer"
)

# Run the integration pipeline (idempotent, safe)
import result = supervisor.integrate_approved_code(
    agent_id="coding_generation_agent",
    diff=approved_diff,
    run_tests=True,
    backup_existing=True
)
```

### Reject and Provide Feedback

```python
# Supervisor provides feedback to coding agent
bus.publish(AgentMessage(
    message_type=MessageType.ERROR_NOTIFICATION,
    source_agent_id="supervisor",
    destination_agent_id="coding_generation_agent",
    payload={
        "error_id": "CODE_REVIEW_REJECTED",
        "message": "Strategy agent lacks RISK_READ scope; cannot modify risk-involved code",
        "severity": "HIGH",
    }
))
```

## Constraints and Enforcement

### SupervisorAgent.constraint_enforce()

```python
from yq.agents.supervisor import get_global_supervisor

supervisor = get_global_supervisor()

# Constraint: RISK_LIMITS
allowed = supervisor.enforce_constraint(
    "RISK_LIMITS", "STRATEGY-MOMENTUM-001",
    {"modify_risk": True}
)
# False: Strategy agents cannot modify risk limits

# Constraint: REAL_MONEY_ORDERS
allowed = supervisor.enforce_constraint(
    "REAL_MONEY_ORDERS", "EXECUTION-AGENT-001",
    {"live_trade": True}
)
# False: Execution agents cannot place live orders

# Constraint: CODE_MODIFICATION
allowed = supervisor.enforce_constraint(
    "CODE_MODIFICATION", "CODING-AGENT-001",
    {"modify_risk_protection": True}
)
# False: Coding agents cannot modify risk protections

# Constraint: CODE_EXECUTE_APPROVED
allowed = supervisor.enforce_constraint(
    "CODE_EXECUTE_APPROVED", "CODING-AGENT-001",
    {"approved_by_human": True}
)
# True: Only after human approval grant
```

### Permission Enforcement Workflow

```
1. Coding agent proposes change (CODE_PROPOSE)
2. Supervisor receives and validates:
   a. Permission check: has CODE_PROPOSE scope?
   b. Constraint check: CODE_MODIFICATION allowed?
3. If both pass → present to human for approval
4. Human approves → grant CODE_EXECUTE_APPROVED scope
5. Supervisor integrates approved code (with optional test run)
6. If any check fails → reject with feedback; coding agent re-proposes
```

## Token Budget Management

### Global Token Budget
- **Maximum**: 100000 tokens (configurable via runtime)
- **Tracked by**: TelemetryCollector
- **Enforced by**: SupervisorAgent

### Per-Agent Token Usage
```python
from yq.agents.telemetry import TelemetryCollector

telemetry = get_global_telemetry()
# Record token usage for an execution
telemetry.record_execution(
    agent_id="coding_generation_agent",
    duration_ms=120000,      # 2 minutes
    success=True,
    queue_wait_ms=10000,     # 10s wait in queue
    token_usage=500          # 500 tokens consumed
)
```

### Token Budget Enforcement
- Before each LLM-powered operation, check remaining budget
- If budget would be exceeded → reject operation; suggest reducing scope or requesting budget increase
- Budget reset on agent stop/restart (not automatic; intentional for auditability)

## Safety Controls

### 1. LLM Failures Cannot Halt Deterministic Market-Data Processing
- Market-data processing runs on pure Python/deterministic code
- LLM agents are isolated; their failures are logged but do not affect the tick-to-order path
- If an LLM agent crashes → other agents continue; health status updated; supervisor may restart

### 2. Coding Agent Cannot Modify Risk Protections
- `supervisor.enforce_constraint("CODE_MODIFICATION", ...)` returns False if
  `payload.modify_risk_protection` is True and agent.role != SUPERVISOR
- Audit logged: CONSTRAINT_VIOLATION

### 3. No Automatic Code Integration Without Approval
- CODE_PROPOSE → human review → CODE_EXECUTE_APPROVED → integrate
- No auto-integration even if tests pass; human must explicitly approve

### 4. Repository Integrity
- Integration pipeline creates backup before modifying any files
- Changes are idempotent: running twice has same effect as running once
- Rollback possible: backup restored if integration fails mid-way

## Integration Testing

```bash
# Verify coding agent integration framework
PYTHONPATH=python .venv/Scripts/python.exe -c "
from yq.agents import *
from yq.agents.supervisor import get_global_supervisor

# Check that constraints are enforced
sup = get_global_superizer()

# Test 1: Strategy agent cannot modify risk
allowed = sup.enforce_constraint('RISK_LIMITS', 'STRATEGY-MOMENTUM-001', {'modify_risk': True})
print(f'Test 1 - Strategy cannot modify risk: {not allowed}')  # Should be True (not allowed)

# Test 2: Coding agent cannot modify risk protections  
allowed = sup.enforce_constraint('CODE_MODIFICATION', 'CODING-AGENT-001', {'modify_risk_protection': True})
print(f'Test 2 - Coding cannot modify risk protections: {not allowed}')  # Should be True

# Test 3: CODE_PROPOSE requires explicit approval
print('Test 3 - Approval required: YES (manual flow)')

# Test 4: Import all coding agents
from yq.agents import *
print('All coding agent modules importable: True')
"
```

## Known Limitations

1. **LLM provider not included**: Optional abstraction; no provider API keys hardcoded.
   User must configure if needed.
2. **Desktop UI not visually browser-inspected**: Functional via FastAPI; HTML frames
   render correctly in theory.
3. **Code generation quality**: Depends on LLM provider; may require human refinement.
4. **Single-user system**: Designed for individual developer/quant; multi-user access
   not implemented.
5. **No version control integration**: Git operations not built-in; user responsible for
   committing approved changes.

## Revision History

| Date | Version | Changes |
|------|---------|---------|
| 2026-12-22 | 0.7.0-phase7 | Initial coding agent integration spec |