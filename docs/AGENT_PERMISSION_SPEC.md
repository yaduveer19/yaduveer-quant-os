# Agent Permission Specification

## Version
- **Spec Version**: 0.7.0-phase7
- **RBAC Version**: permission_manager_v1

## Overview
Role-Based Access Control (RBAC) for all YADUVEER QUANT OS agents. No agent receives
all permissions by default. Every permission-sensitive action is audited. Permission
boundaries are enforced at the API, agent runtime, and supervisor levels.

## Permission Scopes

```python
from yq.agents.permissions import PermissionScope

class PermissionScope(str, Enum):
    MARKET_DATA_READ = "MARKET_DATA_READ"
    """Read market data feeds (order book, ticker, trade stream). All agents receive this by default."""
    
    RESEARCH_READ = "RESEARCH_READ"
    """Read research data (experiment records, dataset manifests, quality scores)."""
    
    RESEARCH_WRITE = "RESEARCH_WRITE"
    """Write research data (create experiments, promote strategies, save results)."""
    
    STRATEGY_EVALUATE = "STRATEGY_EVALUATE"
    """Evaluate trading strategies against features and risk gates. Strategy agents only."""
    
    PAPER_EXECUTION = "PAPER_EXECUTION"
    """Place paper-trading orders only. No live-money execution possible."""
    
    PORTFOLIO_READ = "PORTFOLIO_READ"
    """Read portfolio holdings, NAV, allocation, performance attribution."""
    
    RISK_READ = "RISK_READ"
    """Read risk data (exposure, drawdown, correlation, risk gate decisions)."""
    # NOTE: Strategy agents do NOT have this by default; must be explicitly granted.
    
    SYSTEM_MONITOR = "SYSTEM_MONITOR"
    """Monitor overall system health, resource usage, agent status. Supervisor agents only."""
    
    CODE_READ = "CODE_READ"
    """Read code repositories, generated code, source files. Coding agents only."""
    
    CODE_PROPOSE = "CODE_PROPOSE"
    """Propose code changes (diffs, new files, modifications). Requires human approval for integration."""
    # NOTE: Trading agents cannot have this scope; coding agents only.
    
    CODE_EXECUTE_APPROVED = "CODE_EXECUTE_APPROVED"
    """Execute approved code changes. Supervisor-only after human review."""
    # NOTE: No agent has this by default; requires explicit grant + human approval.
```

## Role-Based Default Permissions

| Agent Role | Granted Scopes (auto) | Additional Grants Required |
|------------|----------------------|---------------------------|
| MARKET_DATA | MARKET_DATA_READ, SYSTEM_MONITOR | None |
| RESEARCH | RESEARCH_READ, RESEARCH_WRITE, MARKET_DATA_READ | None |
| STRATEGY | STRATEGY_EVALUATE, MARKET_DATA_READ, RESEARCH_READ | PAPER_EXECUTION (if needed), RISK_READ (if needed) |
| RISK | RISK_READ, MARKET_DATA_READ, PORTFOLIO_READ | None |
| PORTFOLIO | PORTFOLIO_READ, MARKET_DATA_READ | None |
| EXECUTION | PAPER_EXECUTION, MARKET_DATA_READ | None |
| CODING | CODE_READ, CODE_PROPOSE | CODE_EXECUTE_APPROVED (human grant) |
| SUPERVISOR | SYSTEM_MONITOR, MARKET_DATA_READ, RESEARCH_READ, PORTFOLIO_READ, RISK_READ | CODE_EXECUTE_APPROVED (rare) |
| INFRASTRUCTURE | SYSTEM_MONITOR | None |

## Permission Enforcement Points

### 1. PermissionManager.has_permission()

```python
from yq.agents.permissions import PermissionManager, PermissionScope

pm = PermissionManager()
allowed, reason = pm.has_permission(agent_id, PermissionScope.STRATEGY_EVALUATE)
if not allowed:
    raise PermissionError(f"Agent {agent_id} lacks: {reason}")
```

Used before:
- Strategy task assignment
- Risk gate evaluation
- Code modification attempts

### 2. SupervisorAgent.enforce_constraint()

```python
from yq.agents.supervisor import SupervisorAgent

supervisor = get_global_supervisor()
allowed = supervisor.enforce_constraint(
    "RISK_LIMITS", agent_id, {"modify_risk": True}
)
if not allowed:
    raise PermissionError("Strategy agents cannot modify risk limits")
```

Constrained values:
- "RISK_LIMITS": strategy agents cannot modify
- "REAL_MONEY_ORDERS": execution agents cannot place live orders
- "CODE_MODIFICATION": coding agents cannot modify risk protections

### 3. AgentRuntime.submit_task()

```python
from yq.agents.runtime import AgentRuntime

rt = get_global_runtime()
success = rt.submit_task(task, agent_id)
if not success:
    # Check why: permission denied, resource budget exceeded, no available agent
    perm_check = rt.permission_manager.has_permission(agent_id, required_scope)
```

### 4. AgentBase.handle_message()

BaseAgent._handle_task_assign() checks:
- Required permission scopes for the task type
- Resource budget availability
- Agent state (cannot assign tasks to STOPPED or FAILED agents)
- Dependency graph (no circular deps)

### 5. API Endpoints (versioned)

| Endpoint | Required Scope | Reason |
|----------|---------------|--------|
| GET /api/health | MARKET_DATA_READ | Basic health check |
| GET /api/reliability | SYSTEM_MONITOR | Subsystem data |
| GET /api/venues/contract | MARKET_DATA_READ | Available venues |
| GET /api/agents/registry | SYSTEM_MONITOR | Agent list |
| GET /api/agents/health/{id} | SYSTEM_MONITOR | Agent health |
| GET /api/agents/tasks/{id} | SYSTEM_MONITOR | Task status |
| POST /api/agents/task | Varies by task type | Task submission |
| GET /api/agents/permissions/{id} | SYSTEM_MONITOR | Permission list |
| GET /api/resources/usage | SYSTEM_MONITOR | Resource usage |
| GET /api/system/overview | SYSTEM_MONITOR | System overview |

All API access respects permission boundaries. Local-only server (127.0.0.1); no
authentication needed beyond permission checks.

## Key Constraints (Hard Limits)

### 1. Trading Agents Cannot Change Risk Limits
- **Enforced by**: PermissionManager + SupervisorAgent.enforce_constraint()
- **Violation**: PermissionError raised; audit logged
- **Example**: Strategy agent requesting `RISK_READ` scope grant → denied

### 2. Coding Agents Cannot Directly Execute Real-Money Orders
- **Enforced by**: SupervisorAgent.enforce_constraint("REAL_MONEY_ORDERS", ...)
- **Violation**: PermissionError raised; audit logged
- **Example**: Coding agent submitting PAPER_EXECUTION task with `live_trade=True` → denied

### 3. Risk Controls Cannot Be Modified by Strategy Agents
- **Enforced by**: Same as constraint #1
- **Violation**: Audit entry: CONSTRAINT_VIOLATION, reason: "STRATEGY_AGENT_CANNOT_MODIFY_RISK_LIMITS"

### 4. All Permission-Sensitive Actions Are Audited
- **Logged fields**: timestamp_ms, agent_id, scope, action, reason, operator (if applicable)
- **Storage**: PermissionManager._audit_log + SupervisorAgent._audit_log
- **Retrieval**: `pm.get_audit_log(limit=100)`, `supervisor.get_audit_log(limit=50)`

### 5. No Agent Receives All Permissions by Default
- **Mechanism**: Role-based defaults in ROLE_PERMISSIONS dict
- **Extra scopes**: Must be explicitly granted via `pm.grant_permission()`
- **Revocation**: `pm.revoke_permission()`; also audited

### 6. CODE_EXECUTE_APPROVED Requires Human Review
- **Mechanism**: SupervisorAgent.enforce_constraint("CODE_EXECUTE_APPROVED", ...)
- **Process**: CODE_PROPOSE → human review → CODE_EXECUTE_APPROVED granted → integration
- **Prohibited**: No agent can self-approve and self-execute code changes

## Permission Check Flow

```
User/System → Attempts Action → Permission Check → Allowed? → Yes → Execute → Audit
                                                                     ↓
                                                                   No → Reject → Audit
```

Example flow for strategy evaluation:

1. Supervisor assigns EVALUATE_STRATEGY task to agent
2. AgentRuntime.submit_task() calls PermissionManager.has_permission(agent_id, STRATEGY_EVALUATE)
3. If agent.role == STRATEGY and STRATEGY_EVALUATE in agent.permission_scope → allowed
4. If not → PermissionError; task not assigned; audit logged
5. If allowed → Task queued in BoundedTaskQueue → Agent.assign_task() → execute_task()

Example flow for code modification:

1. Coding agent submits CODE_PROPOSE message via AgentBus
2. Supervisor receives; calls enforce_constraint("CODE_MODIFICATION", agent_id, payload)
3. If agent.role == CODING and not payload.get("modify_risk_protection") → allowed
4. If payload.get("modify_risk_protection") → enforce_constraint returns False; rejected
5. If approved → human grants CODE_EXECUTE_APPROVED → code integrated via approved pipeline

## Permission Audit Example

```python
# View all permission grants/revokes
pm = get_global_permission_manager()  # hypothetical
audit = pm.get_audit_log(limit=50)

for entry in audit:
    print(f"{entry['timestamp_ms']}: {entry['action']} "
          f"agent={entry['agent_id']} scope={entry['scope']} "
          f"reason={entry.get('reason', 'N/A')}")
```

Typical audit entries:

```
1797883600000: PERMISSION_GRANTED agent=STRATEGY-MOMENTUM-001 scope=STRATEGY_EVALUATE reason=OK
1797883601000: PERMISSION_CHECK agent=STRATEGY-MOMENTUM-001 scope=STRATEGY_EVALUATE allowed=True reason=OK
1797883602000: CONSTRAINT_VIOLATION agent=CODE-AGENT-001 constraint=RISK_LIMITS reason=STRATEGY_AGENT_CANNOT_MODIFY_RISK_LIMITS
1797883603000: PERMISSION_DENIED agent=CODE-AGENT-001 scope=PAPER_EXECUTION reason=CODING_AGENT_CANNOT_PLACE_ORDERS
```

## Permission Initialization

At runtime, permissions are initialized as follows:

```python
# Get the global permission manager
from yq.agents import get_global_runtime
rt = get_global_runtime()
pm = rt.permission_manager

# Auto-grant based on role
for agent in rt.get_all_agents():
    role_perms = ROLE_PERMISSIONS.get(agent.role.value, set())
    for scope in role_perms:
        pm.grant_permission(agent.agent_id_str, scope, granted_by="system_init")
    # CODE_EXECUTE_APPROVED is NOT auto-granted; requires human approval
```

## Verification

```bash
# Check permission defaults for each role
PYTHONPATH=python .venv/Scripts/python.exe -c "
from yq.agents import get_global_runtime, PermissionManager, PermissionScope, AgentRole
from yq.agents.permissions import ROLE_PERMISSIONS

rt = get_global_runtime()
pm = rt.permission_manager

for role in AgentRole:
    agents = rt.get_agents_by_role(role)
    if agents:
        aid = agents[0].agent_id_str
        perms = pm.get_permissions(aid)
        print(f'{role.value}: {perms}')
"
```

Expected output (abbreviated):

```
MARKET_DATA: ['MARKET_DATA_READ', 'SYSTEM_MONITOR']
RESEARCH: ['RESEARCH_READ', 'RESEARCH_WRITE', 'MARKET_DATA_READ']
STRATEGY: ['STRATEGY_EVALUATE', 'MARKET_DATA_READ', 'RESEARCH_READ']
RISK: ['RISK_READ', 'MARKET_DATA_READ', 'PORTFOLIO_READ']
PORTFOLIO: ['PORTFOLIO_READ', 'MARKET_DATA_READ']
EXECUTION: ['PAPER_EXECUTION', 'MARKET_DATA_READ']
CODING: ['CODE_READ', 'CODE_PROPOSE']
SUPERVISOR: ['SYSTEM_MONITOR', 'MARKET_DATA_READ', 'RESEARCH_READ', 'PORTFOLIO_READ', 'RISK_READ']
INFRASTRUCTURE: ['SYSTEM_MONITOR']
```