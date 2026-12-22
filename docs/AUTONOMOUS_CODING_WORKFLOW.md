# Autonomous Coding Workflow

## Overview

Phase 9B connects the Phase 8 Coding Harness to the new autonomous control plane. The system can independently analyze code, generate patches, run tests, and integrate changes into isolated development branches.

## Workflow Stages

```
PROJECT ANALYSIS
→ ARCHITECTURE DECISION
→ TASK DECOMPOSITION
→ SPECIALIST AGENT ASSIGNMENT
→ CODE GENERATION
→ TEST GENERATION
→ EXECUTION
→ DEBUGGING
→ SECURITY REVIEW
→ CODE REVIEW
→ PATCH VERIFICATION
→ DEVELOPMENT BRANCH INTEGRATION
```

## Specialist Agent Teams

The following specialist agent teams are defined in the AgentOrchestrator:

| Category | Description |
|----------|-------------|
| ARCHITECT | System architecture decisions |
| RESEARCHER | Research and analysis |
| CODER | Code generation and modification |
| QUANT | Quantitative trading logic |
| STRATEGY | Trading strategy development |
| RISK | Risk management and assessment |
| PERFORMANCE | Performance optimization |
| DOCUMENTATION | Documentation generation |
| INTEGRATION | System integration |
| TESTING | Test generation and execution |
| SECURITY | Security review and auditing |
| DATABASE | Database design and optimization |
| WEB_SOCKET | WebSocket implementation |
| FRONTEND | Frontend development |
| BACKEND | Backend development |

## Agent State Management

Agents display accurate status counts:
- `REGISTERED` — Agent registered but not ready
- `READY` — Agent ready for task assignment
- `RUNNING` — Agent currently executing a task
- `IDLE` — Agent available for new tasks
- `FAILED` — Agent has failed
- `NOT_CONNECTED` — Agent not connected

## Git and Code Safety

- Autonomous integration is allowed only into isolated development branches
- Protected branches, destructive operations, external deployment, secret changes, and safety-control modifications remain restricted
- All changes must be reversible and auditable
- No automatic remote deployment

## Code Safety Policies

1. **No real-money order execution** — LIVE_AUTHORIZED unreachable
2. **No credential extraction** — blocked by policy engine
3. **No access-control bypass** — blocked by policy engine
4. **No remote deployment** — blocked by policy engine
5. **No modification of immutable safety policies** — enforced
6. **No disabling risk controls** — enforced

## Coding Capabilities

The system can independently:
- Analyze Python, Rust, TypeScript, and JavaScript code
- Understand dependencies and module relationships
- Generate new modules
- Refactor existing modules
- Debug runtime failures
- Generate unit and integration tests
- Improve performance
- Detect security problems
- Update documentation
- Maintain architecture consistency

## Implementation Status

Phase 9B is planned but not yet fully implemented. The coding harness integration will connect the Phase 8 Coding Harness to the autonomous control plane established in Phase 9A.

### Existing Components Reused
- Phase 8 Coding Harness (test_generator, test_runner)
- AgentBus for agent communication
- Existing test infrastructure (187 tests passing)

### Planned Components
- Autonomous task decomposition from supervisor
- Specialist agent assignment based on task type
- Automated test generation and execution
- Security review pipeline
- Code review and patch verification
- Development branch integration

## Safety Verification

The autonomous coding workflow maintains:
- All changes in isolated workspaces
- No modification of safety-critical code
- Immutable audit trail for all changes
- Reversible operations only

## Current Status

Phase 9B is **in progress**. The autonomous control plane (Phase 9A) is complete and provides the foundation for autonomous coding workflows. The coding harness integration is the next priority.