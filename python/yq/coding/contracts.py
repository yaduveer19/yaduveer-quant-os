"""Typed contracts for the YADUVEER QUANT OS Coding Harness."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set


class CodingAgentRole(str, Enum):
    CHIEF_CODING_ARCHITECT = "chief_coding_architect"
    REPOSITORY_ANALYST = "repository_analyst"
    SOFTWARE_ARCHITECT = "software_architect"
    PYTHON_DEVELOPER = "python_developer"
    RUST_DEVELOPER = "rust_developer"
    FRONTEND_DEVELOPER = "frontend_developer"
    BACKEND_DEVELOPER = "backend_developer"
    API_DEVELOPER = "api_developer"
    WEBSOCKET_DEVELOPER = "websocket_developer"
    DATABASE_ENGINEER = "database_engineer"
    QUANT_DEVELOPER = "quant_developer"
    ML_ENGINEER = "ml_engineer"
    DEVOPS_ENGINEER = "devops_engineer"
    DEBUGGING_SPECIALIST = "debugging_specialist"
    UNIT_TEST_SPECIALIST = "unit_test_specialist"
    INTEGRATION_TEST_SPECIALIST = "integration_test_specialist"
    PERFORMANCE_ENGINEER = "performance_engineer"
    SECURITY_ENGINEER = "security_engineer"
    CODE_REVIEWER = "code_reviewer"
    DOCUMENTATION_ENGINEER = "documentation_engineer"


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


class CodingTaskStatus(str, Enum):
    TASK_CREATED = "TASK_CREATED"
    TASK_ANALYSIS = "TASK_ANALYSIS"
    REPOSITORY_INSPECTION = "REPOSITORY_INSPECTION"
    IMPLEMENTATION_PLAN = "IMPLEMENTATION_PLAN"
    CODE_GENERATION = "CODE_GENERATION"
    STATIC_ANALYSIS = "STATIC_ANALYSIS"
    UNIT_TESTS = "UNIT_TESTS"
    INTEGRATION_TESTS = "INTEGRATION_TESTS"
    SECURITY_REVIEW = "SECURITY_REVIEW"
    CODE_REVIEW = "CODE_REVIEW"
    HUMAN_APPROVAL = "HUMAN_APPROVAL"
    PATCH_APPLIED = "PATCH_APPLIED"
    AUDIT_RECORDED = "AUDIT_RECORDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class CodingWorkflowStep(str, Enum):
    TASK_CREATED = "TASK_CREATED"
    TASK_ANALYSIS = "TASK_ANALYSIS"
    REPOSITORY_INSPECTION = "REPOSITORY_INSPECTION"
    IMPLEMENTATION_PLAN = "IMPLEMENTATION_PLAN"
    CODE_GENERATION = "CODE_GENERATION"
    STATIC_ANALYSIS = "STATIC_ANALYSIS"
    UNIT_TESTS = "UNIT_TESTS"
    INTEGRATION_TESTS = "INTEGRATION_TESTS"
    SECURITY_REVIEW = "SECURITY_REVIEW"
    CODE_REVIEW = "CODE_REVIEW"
    HUMAN_APPROVAL = "HUMAN_APPROVAL"
    PATCH_APPLIED = "PATCH_APPLIED"
    AUDIT_RECORDED = "AUDIT_RECORDED"


@dataclass
class CodingAgentContract:
    agent_id: str
    name: str
    role: CodingAgentRole
    description: str
    version: str = "1.0.0"
    capabilities: List[str] = field(default_factory=list)
    input_contract: Dict[str, Any] = field(default_factory=dict)
    output_contract: Dict[str, Any] = field(default_factory=dict)
    dependencies: List[str] = field(default_factory=list)
    execution_mode: str = "ON_DEMAND"
    priority: int = 5
    permission_scope: Set[CodingPermissionScope] = field(default_factory=set)
    timeout_ms: int = 30000
    max_retries: int = 3
    health_status: str = "REGISTERED"
    current_task: Optional[str] = None
    success_count: int = 0
    failure_count: int = 0
    audit_trail: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class CodingTaskContract:
    task_id: str
    title: str
    description: str
    requested_by: str = "user"
    assigned_role: Optional[CodingAgentRole] = None
    status: CodingTaskStatus = CodingTaskStatus.TASK_CREATED
    priority: int = 5
    created_at_ms: int = 0
    updated_at_ms: int = 0
    steps_completed: List[str] = field(default_factory=list)
    steps_failed: List[str] = field(default_factory=list)
    artifacts: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    approval_required: bool = True
    approved_by: Optional[str] = None
    approved_at_ms: Optional[int] = None
    workspace_path: Optional[str] = None
    patch_id: Optional[str] = None
    audit_id: Optional[str] = None


@dataclass
class CodingProviderInfo:
    provider_name: str
    model_name: str
    availability: str = "UNKNOWN"  # AVAILABLE, UNAVAILABLE, UNKNOWN
    auth_status: str = "NOT_CONFIGURED"  # CONFIGURED, NOT_CONFIGURED, INVALID
    capabilities: List[str] = field(default_factory=list)
    context_limit: Optional[int] = None
    rate_limit: Optional[str] = None
    cost_metadata: Optional[str] = None
    timeout_ms: int = 30000
    retry_policy: Dict[str, Any] = field(default_factory=dict)
    health: str = "UNKNOWN"
    last_success_ms: Optional[int] = None
    last_error: Optional[str] = None

CODING_HARNESS_VERSION = "coding_harness_v1"
CODING_HARNESS_MODE = "ISOLATED_FROM_TRADING_ENGINE"