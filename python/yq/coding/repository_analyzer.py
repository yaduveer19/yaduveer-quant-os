"""Repository Analyzer — inspects project structure, dependencies, and risk."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from .contracts import CodingAgentRole, CodingPermissionScope


class RepositoryAnalyzer:
    """Analyzes repository structure for coding agents."""

    def __init__(self, repo_path: Optional[str] = None):
        self._repo_path = Path(repo_path) if repo_path else Path(".")
        self._cache: Dict[str, Any] = {}
        self._initialized: bool = False

    def initialize(self) -> bool:
        """Scan repository structure."""
        try:
            if not self._repo_path.exists():
                return False
            # Count files by type
            py_files = list(self._repo_path.rglob("*.py"))
            self._cache["total_python_files"] = len(py_files)
            # Identify key directories
            key_dirs = [d for d in self._repo_path.iterdir() if d.is_dir()]
            self._cache["key_directories"] = [d.name for d in key_dirs]
            # Look for config files
            config_files = list(self._repo_path.rglob("*.json"))
            self._cache["config_files"] = [str(f.relative_to(self._repo_path)) for f in config_files]
            self._initialized = True
            return True
        except Exception:
            return False

    def analyze_structure(self) -> Dict[str, Any]:
        """Return repository structure analysis."""
        if not self._initialized:
            self.initialize()
        return {
            "repo_path": str(self._repo_path),
            "total_python_files": self._cache.get("total_python_files", 0),
            "key_directories": self._cache.get("key_directories", []),
            "config_files": self._cache.get("config_files", []),
        }

    def check_imports(self) -> List[Dict[str, Any]]:
        """Check for import issues in Python files."""
        issues: List[Dict[str, Any]] = []
        if not self._initialized:
            self.initialize()
        py_files = self._cache.get("total_python_files", 0)
        # Simple check: report file count (real import checking would need AST)
        issues.append({
            "type": "FILE_COUNT",
            "total_python_files": py_files,
            "note": "Real import analysis requires AST inspection",
        })
        return issues

    def check_dependencies(self) -> Dict[str, Any]:
        """Check project dependencies (stub)."""
        try:
            import importlib.metadata
            dist = importlib.metadata.distribution("yq")
            return {
                "project": "yq",
                "version": dist.version if dist else "unknown",
                "has_dependencies": True,
            }
        except Exception:
            return {"project": "yq", "version": "unknown", "has_dependencies": False}

    def stats(self) -> Dict[str, Any]:
        """Get analyzer statistics."""
        return {
            "repo_path": str(self._repo_path),
            "initialized": self._initialized,
        }
