"""YADUVEER QUANT OS — Autonomous Coding Harness.

Independent from the Quant Trading Engine.
Provides controlled code generation, review, testing, and integration
with human approval gates.

All code changes require explicit human approval before execution or integration.
Coding agents cannot modify risk protections or security controls.
"""

# Core modules
from .contracts import (
    CodingAgentRole,
    CodingAgentContract,
    CodingTaskContract,
    CodingPermissionScope,
    CodingTaskStatus,
    CodingProviderInfo,
)
from .registry import CodingAgentRegistry
from .runtime import CodingAgentRuntime
from .scheduler import CodingTaskScheduler
from .task_queue import CodingTaskQueue
from .supervisor import CodingAgentSupervisor
from .communication import CodingAgentCommunication
from .permissions import CodingAgentPermissions
from .repository_analyzer import RepositoryAnalyzer
from .code_generator import CodeGenerator
from .code_debugger import CodeDebugger
from .test_generator import TestGenerator
from .test_runner import TestRunner
from .code_reviewer import CodeReviewer
from .security_reviewer import SecurityReviewer
from .documentation_agent import DocumentationAgent
from .dependency_analyzer import DependencyAnalyzer
from .patch_manager import PatchManager
from .change_approval_manager import ChangeApprovalManager
from .audit_logger import CodingAuditLogger
from .workspace_manager import CodingWorkspaceManager

__all__ = [
    "CodingAgentRole",
    "CodingAgentContract",
    "CodingTaskContract",
    "CodingPermissionScope",
    "CodingTaskStatus",
    "CodingProviderInfo",
    "CODING_HARNESS_VERSION",
    "CODING_HARNESS_MODE",
    "CodingAgentRegistry",
    "CodingAgentRuntime",
    "CodingTaskScheduler",
    "CodingTaskQueue",
    "CodingAgentSupervisor",
    "CodingAgentCommunication",
    "CodingAgentPermissions",
    "RepositoryAnalyzer",
    "CodeGenerator",
    "CodeDebugger",
    "TestGenerator",
    "TestRunner",
    "CodeReviewer",
    "SecurityReviewer",
    "DocumentationAgent",
    "DependencyAnalyzer",
    "PatchManager",
    "ChangeApprovalManager",
    "CodingAuditLogger",
    "CodingWorkspaceManager",
]

CODING_HARNESS_VERSION = "coding_harness_v1"
CODING_HARNESS_MODE = "ISOLATED_FROM_TRADING_ENGINE"
