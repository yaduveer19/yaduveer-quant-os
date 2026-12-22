"""Resource Manager for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple



@dataclass
class ResourceLimits:
    """Resource limits for the system."""
    max_cpu_percent: float = 80.0
    max_memory_mb: float = 4000.0
    max_storage_mb: float = 400000.0
    max_concurrent_agents: int = 4
    max_queue_size: int = 100


@dataclass
class ResourceUsage:
    """Current resource usage."""
    cpu_percent: float = 0.0
    memory_mb: float = 0.0
    storage_mb: float = 0.0
    concurrent_agents: int = 0
    queue_size: int = 0

    @property
    def is_within_limits(self, limits: ResourceLimits) -> bool:
        """Check if usage is within limits."""
        return (
            self.cpu_percent <= limits.max_cpu_percent
            and self.memory_mb <= limits.max_memory_mb
            and self.storage_mb <= limits.max_storage_mb
            and self.concurrent_agents <= limits.max_concurrent_agents
            and self.queue_size <= limits.max_queue_size
        )


@dataclass
class ResourceStatus:
    """Status of resource allocation."""
    status: str = "healthy"
    warnings: List[str] = field(default_factory=list)
    last_check: float = field(default_factory=time.time)


class ResourceManager:
    """Manages resource allocation and constraints.

    Target environment: Windows 11, Ryzen 3 7320U, 8 GB RAM, 512 GB SSD.
    Design for constrained hardware.
    """

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.limits = ResourceLimits()
        self.usage = ResourceUsage()
        self.status = ResourceStatus()
        self.audit_trail: List[Dict[str, Any]] = []

    def check_limits(self) -> ResourceStatus:
        """Check current resource usage against limits."""
        if not self.usage.is_within_limits(self.limits):
            self.status.status = "overloaded"
            self.status.warnings.append("Resource limits exceeded")
            if self.usage.cpu_percent > self.limits.max_cpu_percent:
                self.status.warnings.append(f"CPU at {self.usage.cpu_percent:.1f}%, limit {self.limits.max_cpu_percent}%")
            if self.usage.memory_mb > self.limits.max_memory_mb:
                self.status.warnings.append(f"Memory at {self.usage.memory_mb:.0f}MB, limit {self.limits.max_memory_mb:.0f}MB")
        else:
            self.status.status = "healthy"
        self.status.last_check = time.time()
        return self.status

    def allocate_resources(self, cpu_percent: float, memory_mb: float,
                           concurrent_agents: int, queue_size: int) -> bool:
        """Attempt to allocate resources."""
        test_usage = ResourceUsage(
            cpu_percent=cpu_percent,
            memory_mb=memory_mb,
            concurrent_agents=concurrent_agents,
            queue_size=queue_size,
        )
        if test_usage.is_within_limits(self.limits):
            self.usage = test_usage
            self.status = ResourceStatus(status="healthy")
            self._log_audit("allocate_resources", {"usage": test_usage.__dict__})
            return True
        else:
            self.status.status = "denied"
            self._log_audit("allocate_resources_denied", {"usage": test_usage.__dict__})
            return False

    def release_resources(self, cpu_percent: float = 0.0, memory_mb: float = 0.0,
                          concurrent_agents: int = 0, queue_size: int = 0) -> None:
        """Release previously allocated resources."""
        self.usage = ResourceUsage(
            cpu_percent=max(0.0, self.usage.cpu_percent - cpu_percent),
            memory_mb=max(0.0, self.usage.memory_mb - memory_mb),
            concurrent_agents=max(0, self.usage.concurrent_agents - concurrent_agents),
            queue_size=max(0, self.usage.queue_size - queue_size),
        )
        self.status = ResourceStatus(status="healthy")
        self._log_audit("release_resources", {})

    def _log_audit(self, action: str, details: Dict[str, Any]) -> None:
        """Log an audit entry."""
        entry = {
            "timestamp": time.time(),
            "action": action,
            "details": details,
        }
        self.audit_trail.append(entry)
        if len(self.audit_trail) > 1000:
            self.audit_trail = self.audit_trail[-500:]