# Phase 9A: Autonomous Control Plane

## Purpose

The Autonomous Control Plane is the central nervous system of YADUVEER QUANT OS. It provides the supervisory layer that understands the current state of the entire system, identifies incomplete features, determines priorities, generates technical plans, allocates tasks to specialist agents, monitors execution, detects and recovers from failed/stalled tasks, reassigns work when necessary, verifies completed work independently, updates the roadmap, and maintains a complete audit trail.

## Core Components

### AutonomousSupervisor

The main supervisor class that operates at autonomy levels 0-6.

**Key Responsibilities:**
1. **Observe** — Read-only inspection and monitoring of system state
2. **Identify incomplete features** — Check which features are incomplete
3. **Determine priorities** — Prioritize features based on impact, dependencies, and risks
4. **Generate plan** — Create technical plan for implementing prioritized features
5. **Allocate tasks** — Assign tasks to specialist agents based on the plan
6. **Monitor execution** — Monitor execution of assigned tasks
7. **Detect failed tasks** — Detect failed or stalled tasks
8. **Reassign work** — Reassign work when tasks fail or stall
9. **Verify completed work** — Independently verify completed work
10. **Update roadmap** — Update the roadmap based on completed work

**State Machine:**
- `IDLE` — No active operations
- `OBSERVING` — Reading system state
- `PLANNING` — Planning and prioritization
- `EXECUTING` — Task allocation and execution
- `RECOVERING` — Failed task recovery
- `SHUTTING_DOWN` — Graceful shutdown

### ControlPlane

Orchestrates the full improvement cycle: observe → identify → plan → implement → test → review.

**run_improvement_cycle()** method executes the full cycle:
1. Observe current system state
2. Identify problems
3. Research solutions
4. Create implementation plan
5. Implement the plan
6. Test the implementation
7. Review test results

**Safety:** Level 7 (EXTERNAL_OPERATIONS) permanently disabled. No real-money trading, no credential extraction, no access bypass.

### SystemSnapshot

Snapshot of current system state including:
- `timestamp`: When snapshot was taken
- `version`: Package version (autonomy_v1)
- `components`: Component status dictionary
- `health`: Overall health status ("unknown" initially)
- `active_agents`: Number of active agents
- `queued_tasks`: Number of queued tasks
- `completed_tasks`: Number of completed tasks
- `failed_tasks`: Number of failed tasks

### AssignedTask

Task assigned to an agent with:
- `task_id`: UUID-based unique identifier
- `description`: Task description
- `priority`: Priority level (0-10 scale)
- `assignee`: Agent assigned to task
- `status`: pending|running|completed|failed|stalled
- `created_at`: Timestamp when task was created
- `completed_at`: Timestamp when task completed (None if not completed)
- `result`: Task result (None if not completed)

## Decision Engine

Every important autonomous decision has:
- **Decision ID** — UUID-based unique identifier
- **Objective** — What the decision aims to achieve
- **Current system state** — Snapshot of relevant system metrics
- **Supporting evidence** — Data and observations supporting the decision
- **Alternatives considered** — List of alternative actions evaluated
- **Expected benefit** — Expected benefit/value of the selected action
- **Estimated resource cost** — Resources required to execute
- **Risks** — Identified risks and mitigation strategies
- **Selected action** — The chosen action
- **Verification criteria** — How success will be verified
- **Actual outcome** — What actually happened

## Policy Enforcement

### Hard Safety Constraints (Permanent)

| Constraint | Status |
|------------|--------|
| No unauthorized API access | Enforced |
| No credential extraction | Enforced |
| No access-control bypass | Enforced |
| No hidden surveillance | Enforced |
| No uncontrolled shell execution | Enforced |
| No unrestricted financial transactions | Enforced |
| No real-money order execution | Enforced (LIVE_AUTHORIZED unreachable) |
| No self-granted permissions | Enforced |
| No modification of immutable safety policies | Enforced |
| No disabling risk controls | Enforced |
| No deletion of audit records | Enforced |

### Allowed Without Routine Human Intervention

- Research
- Planning
- Coding in isolated workspaces
- Testing
- Debugging
- Documentation
- Backtesting
- Historical replay
- Paper trading
- Read-only market-data monitoring

### Autonomy Level Safety

```python
from yq.autonomy import is_level_safe, AutonomyLevel

# Levels 0-6 are safe
is_level_safe(AutonomyLevel.OBSERVE)   # True
is_level_safe(AutonomyLevel.SUPERVISE) # True

# Level 7 is permanently blocked
is_level_safe(AutonomyLevel.EXTERNAL_OPERATIONS)  # False
```

## Agent State Tracking

Agent states tracked by AgentOrchestrator:
- `REGISTERED` — Agent registered but not ready
- `READY` — Agent ready for task assignment
- `RUNNING` — Agent currently executing a task
- `IDLE` — Agent available for new tasks
- `FAILED` — Agent has failed (recoverable with max 3 retries)
- `NOT_CONNECTED` — Agent not connected to the system

**Status display** accurately shows counts for each state.

## Audit Trail

All autonomous operations log to an immutable audit trail with:
- Event ID (UUID-based)
- Event type (DECISION, ACTION, CHANGE, VIOLATION, RECOVERY)
- Description
- Autonomy level
- Timestamp
- Metadata (including SHA-256 hash chain for immutability)
- Resolution status

The hash chain ensures: each event's hash includes the previous event's hash, making the entire trail tamper-evident.

## Resource Management

Target environment: Windows 11, Ryzen 3 7320U, 8 GB RAM, 512 GB SSD.

**Resource Limits:**
- Max CPU: 80%
- Max memory: 4 GB (from 8 GB total, budget constrained)
- Max concurrent agents: 4
- Max queue size: 1000

**ResourceManager** checks limits before allocation and denies requests that would exceed limits.

## Test Verification

The control plane has been verified to:
- Create and manage SystemSnapshot correctly
- Run improvement cycles without errors
- Enforce autonomy level safety (Level 7 blocked)
- Maintain audit trail with hash chain
- Detect and reassign failed tasks
- Operate within resource limits

All tests pass: 187 passed, 1 skipped (no regressions).