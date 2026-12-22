"""Coding Workspace Manager — isolated workspaces for coding agents."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .contracts import CodingAgentRole


class CodingWorkspaceManager:
    """Manages isolated workspaces for coding agents.

    Each agent gets a temporary workspace for code generation and testing.
    Workspaces are cleaned up after task completion.
    """

    def __init__(self, base_dir: Optional[str] = None):
        self._base_dir = Path(base_dir) if base_dir else Path(tempfile.gettempdir()) / "yq_coding_workspaces"
        self._base_dir.mkdir(parents=True, exist_ok=True)
        self._workspaces: Dict[str, Path] = {}  # workspace_id -> Path
        self._cleanup_retention_hours = 24

    def create_workspace(self, workspace_id: str, agent_id: str) -> Path:
        """Create an isolated workspace for an agent."""
        ws_path = self._base_dir / f"ws_{workspace_id}_{agent_id}"
        # Clean if exists
        if ws_path.exists():
            shutil.rmtree(ws_path)
        ws_path.mkdir(parents=True, exist_ok=True)
        self._workspaces[workspace_id] = ws_path
        return ws_path

    def get_workspace(self, workspace_id: str) -> Optional[Path]:
        """Get workspace path by ID."""
        return self._workspaces.get(workspace_id)

    def cleanup_workspace(self, workspace_id: str) -> bool:
        """Clean up a workspace."""
        ws_path = self._workspaces.pop(workspace_id, None)
        if ws_path and ws_path.exists():
            try:
                shutil.rmtree(ws_path)
                return True
            except Exception:
                return False
        return False

    def cleanup_all_older_than(self, hours: int = 24) -> int:
        """Clean up workspaces older than specified hours."""
        count = 0
        now = time.time()
        for ws_path in self._base_dir.glob("ws_*"):
            try:
                mtime = ws_path.stat().st_mtime
                if now - mtime > hours * 3600:
                    shutil.rmtree(ws_path)
                    count += 1
            except Exception:
                pass
        return count

    def list_workspaces(self) -> List[Dict[str, Any]]:
        """List all active workspaces."""
        return [
            {
                "workspace_id": ws_path.name,
                "path": str(ws_path),
                "exists": ws_path.exists(),
            }
            for ws_path in self._base_dir.glob("ws_*")
            if ws_path.exists()
        ]

    def stats(self) -> Dict[str, Any]:
        """Get workspace manager statistics."""
        return {
            "active_workspaces": len(self._workspaces),
            "base_dir": str(self._base_dir),
            "retention_hours": self._cleanup_retention_hours,
        }
