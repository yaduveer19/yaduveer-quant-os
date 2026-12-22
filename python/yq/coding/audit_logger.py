"""Coding Audit Logger — logs all coding agent actions."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .contracts import CodingTaskStatus


class CodingAuditLogger:
    """Audit logger for coding agent actions.

    All actions are logged immutably with timestamps.
    """

    def __init__(self, log_path: Optional[str] = None):
        self._log_path = Path(log_path) if log_path else Path("coding_audit.jsonl")
        self._entries: List[Dict[str, Any]] = []
        self._initialized: bool = False

    def log(self, action: str, agent_id: str, details: Optional[Dict[str, Any]] = None) -> str:
        """Log an action. Returns entry ID."""
        entry_id = f"AUDIT-{int(time.time() * 1000)}-{len(self._entries)}"
        entry = {
            "entry_id": entry_id,
            "action": action,
            "agent_id": agent_id,
            "details": details or {},
            "timestamp_ms": int(time.time() * 1000),
        }
        self._entries.append(entry)
        # Append to file
        try:
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except Exception:
            pass
        return entry_id

    def get_entries(self, limit: int = 50, agent_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Get audit entries, optionally filtered by agent."""
        entries = self._entries
        if agent_id:
            entries = [e for e in entries if e["agent_id"] == agent_id]
        return entries[-limit:]

    def get_entries_by_action(self, action: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Get entries for a specific action type."""
        return [e for e in self._entries if e["action"] == action][-limit:]

    def stats(self) -> Dict[str, Any]:
        """Get audit logger statistics."""
        return {
            "total_entries": len(self._entries),
            "log_path": str(self._log_path),
        }
