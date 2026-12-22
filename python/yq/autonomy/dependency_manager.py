"""Dependency Manager for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple



class DependencyType(Enum):
    """Types of dependencies."""
    REQUIRES = "requires"
    BLOCKS = "blocks"
    TRIGGERS = "triggers"
    INHIBITS = "inhibits"


@dataclass
class DependencyRecord:
    """A dependency record."""
    dependency_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    source: str = ""
    target: str = ""
    dependency_type: DependencyType = DependencyType.REQUIRES
    strength: float = 1.0
    status: str = "active"


class DependencyGraph:
    """Manages dependency relationships between components."""

    def __init__(self):
        self.dependencies: Dict[str, List[DependencyRecord]] = {}
        self.audit_trail: List[Dict[str, Any]] = []

    def add_dependency(self, source: str, target: str, dep_type: DependencyType = DependencyType.REQUIRES,
                       strength: float = 1.0) -> DependencyRecord:
        """Add a dependency relationship."""
        record = DependencyRecord(
            source=source,
            target=target,
            dependency_type=dep_type,
            strength=strength,
        )
        if source not in self.dependencies:
            self.dependencies[source] = []
        self.dependencies[source].append(record)
        self._log_audit("add_dependency", {"dependency_id": record.dependency_id})
        return record

    def get_dependencies(self, source: str) -> List[DependencyRecord]:
        """Get all dependencies for a source component."""
        return self.dependencies.get(source, [])

    def get_dependents(self, target: str) -> List[DependencyRecord]:
        """Get all components that depend on a target."""
        result = []
        for source_deps in self.dependencies.values():
            for dep in source_deps:
                if dep.target == target:
                    result.append(dep)
        return result

    def check_cycle(self) -> bool:
        """Check if there are any circular dependencies."""
        visited = set()
        rec_stack = set()

        def dfs(node: str) -> bool:
            visited.add(node)
            rec_stack.add(node)

            for dep in self.dependencies.get(node, []):
                neighbor = dep.target
                if neighbor not in visited:
                    if dfs(neighbor):
                        return True
                elif neighbor in rec_stack:
                    return True

            rec_stack.remove(node)
            return False

        for node in self.dependencies:
            if node not in visited:
                if dfs(node):
                    return True
        return False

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