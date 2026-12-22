"""Change Approval Manager — manages human approval for code changes."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .contracts import CodingTaskContract, CodingTaskStatus


class ChangeApprovalManager:
    """Manages human approval workflow for code changes."""

    def __init__(self, approvals_file: Optional[str] = None):
        self._approvals_file = Path(approvals_file) if approvals_file else Path("config/approvals.json")
        self._approvals: Dict[str, Dict[str, Any]] = {}
        self._pending: List[str] = []
        self._load()

    def _load(self) -> None:
        """Load existing approvals."""
        try:
            if self._approvals_file.exists():
                with open(self._approvals_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._approvals = data.get("approvals", {})
                self._pending = data.get("pending", [])
        except Exception:
            pass

    def _save(self) -> None:
        """Save approvals to disk."""
        try:
            self._approvals_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self._approvals_file, "w", encoding="utf-8") as f:
                json.dump({"approvals": self._approvals, "pending": self._pending}, f, indent=2)
        except Exception:
            pass

    def submit_for_approval(self, task: CodingTaskContract, proposal: Dict[str, Any]) -> str:
        """Submit a change proposal for human approval. Returns approval_id."""
        approval_id = f"APPROVAL-{int(time.time() * 1000)}"
        self._approvals[approval_id] = {
            "task_id": task.task_id,
            "proposal": proposal,
            "status": "PENDING",
            "submitted_at_ms": int(time.time() * 1000),
        }
        self._pending.append(approval_id)
        self._save()
        return approval_id

    def approve(self, approval_id: str, approved_by: str) -> bool:
        """Approve a pending change."""
        if approval_id not in self._approvals:
            return False
        if approval_id not in self._pending:
            return False
        self._approvals[approval_id]["status"] = "APPROVED"
        self._approvals[approval_id]["approved_by"] = approved_by
        self._approvals[approval_id]["approved_at_ms"] = int(time.time() * 1000)
        self._pending.remove(approval_id)
        self._save()
        return True

    def reject(self, approval_id: str, rejected_by: str, reason: str) -> bool:
        """Reject a pending change."""
        if approval_id not in self._approvals:
            return False
        if approval_id not in self._pending:
            return False
        self._approvals[approval_id]["status"] = "REJECTED"
        self._approvals[approval_id]["rejected_by"] = rejected_by
        self._approvals[approval_id]["rejection_reason"] = reason
        self._approvals[approval_id]["rejected_at_ms"] = int(time.time() * 1000)
        self._pending.remove(approval_id)
        self._save()
        return True

    def get_pending(self) -> List[Dict[str, Any]]:
        """Get all pending approvals."""
        return [
            {"approval_id": aid, **self._approvals[aid]}
            for aid in self._pending
            if aid in self._approvals
        ]

    def get_status(self, approval_id: str) -> Optional[Dict[str, Any]]:
        """Get status of an approval."""
        return self._approvals.get(approval_id)

    def stats(self) -> Dict[str, Any]:
        """Get approval manager statistics."""
        return {
            "total_approvals": len(self._approvals),
            "pending": len(self._pending),
            "approved": len([a for a in self._approvals.values() if a["status"] == "APPROVED"]),
            "rejected": len([a for a in self._approvals.values() if a["status"] == "REJECTED"]),
        }
