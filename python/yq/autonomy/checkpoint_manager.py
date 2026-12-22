"""Checkpoint Manager for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple



class CheckpointType(Enum):
    """Types of checkpoints."""
    INCREMENTAL = "incremental"
    FULL = "full"

class CheckpointStatus(Enum):
    """Status of a checkpoint."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"

@dataclass
class Checkpoint:
    """A checkpoint for state persistence."""
    checkpoint_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    checkpoint_type: CheckpointType = CheckpointType.INCREMENTAL
    data: Dict[str, Any] = field(default_factory=dict)
    checksum: str = ""
    timestamp: float = field(default_factory=time.time)
    description: str = ""

class CheckpointManager:
    """Manages incremental and full checkpoints with checksums."""

    def __init__(self):
        self.checkpoints: Dict[str, Checkpoint] = {}
        self.audit_trail: List[Dict[str, Any]] = []

    def create_checkpoint(self, checkpoint_type: CheckpointType, data: Dict[str, Any],
                          description: str = "") -> Checkpoint:
        """Create a new checkpoint."""
        # Calculate checksum
        data_json = json.dumps(data, sort_keys=True)
        checksum = hash(data_json) % (10**8)

        checkpoint = Checkpoint(
            checkpoint_type=checkpoint_type,
            data=data,
            checksum=str(checksum),
            description=description,
        )
        self.checkpoints[checkpoint.checkpoint_id] = checkpoint
        self._log_audit("create_checkpoint", {"checkpoint_id": checkpoint.checkpoint_id, "type": checkpoint_type.value})
        return checkpoint

    def get_checkpoint(self, checkpoint_id: str) -> Optional[Checkpoint]:
        """Get a checkpoint by ID."""
        return self.checkpoints.get(checkpoint_id)

    def get_all_checkpoints(self) -> List[Checkpoint]:
        """Get all checkpoints."""
        return list(self.checkpoints.values())

    def get_latest_checkpoint(self) -> Optional[Checkpoint]:
        """Get the latest checkpoint."""
        if not self.checkpoints:
            return None
        return max(self.checkpoints.values(), key=lambda c: c.timestamp)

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