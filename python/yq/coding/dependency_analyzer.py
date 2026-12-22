"""Dependency Analyzer — analyzes code dependencies."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from .contracts import CodingAgentRole


class DependencyAnalyzer:
    """Analyzes code dependencies and suggests safe modifications."""

    def __init__(self):
        self._dependency_graph: Dict[str, Set[str]] = defaultdict(set)
        self._initialized: bool = False

    def initialize(self, repo_path: Optional[str] = None) -> bool:
        """Scan repository for dependency information."""
        try:
            path = Path(repo_path) if repo_path else Path(".")
            if not path.exists():
                return False
            # Scan Python files for import statements
            py_files = list(path.rglob("*.py")) if path.exists() else []
            for py_file in py_files:
                try:
                    content = py_file.read_text(encoding="utf-8")
                    # Simple import extraction
                    for line in content.splitlines():
                        line = line.strip()
                        if line.startswith("import ") or line.startswith("from "):
                            self._dependency_graph[str(py_file)].add(line)
                except Exception:
                    continue
            self._initialized = True
            return True
        except Exception:
            return False

    def analyze_dependencies(self, target_file: str) -> Dict[str, Any]:
        """Analyze dependencies for a target file."""
        if not self._initialized:
            self.initialize()
        dependents = self._dependency_graph.get(target_file, set())
        return {
            "target_file": target_file,
            "depends_on": len(dependents),
            "dependencies": list(dependents)[:20],  # Top 20
            "safe_to_modify": len(dependents) < 5,  # Low fan-in = safer
        }

    def check_modification_safety(self, file_to_modify: str, proposed_changes: List[str]) -> Dict[str, Any]:
        """Check if modifying a file is safe based on dependency graph."""
        dependents = self._dependency_graph.get(file_to_modify, set())
        risks = []
        for dep in dependents:
            # Check if proposed changes would affect dependents
            for change in proposed_changes:
                if change in dep:
                    risks.append(f"Change affects dependent: {dep}")

        return {
            "file": file_to_modify,
            "total_dependents": len(dependents),
            "proposed_changes": proposed_changes,
            "risks": risks,
            "modification_approved": len(risks) == 0,
        }

    def stats(self) -> Dict[str, Any]:
        """Get analyzer statistics."""
        return {
            "total_files_tracked": len(self._dependency_graph),
            "initialized": self._initialized,
        }
