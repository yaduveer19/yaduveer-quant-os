"""Data recovery module for Phase 11 market intelligence.

Provides resumable recovery from data gaps, failures, and disconnections.
Implements checkpointing, backfill, and verification of recovered data.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from .data_gap_detector import Gap
from . import DataType


@dataclass
class RecoveryCheckpoint:
    """A recovery checkpoint for a data stream."""
    checkpoint_id: str
    symbol: str
    event_type: DataType
    sequence_id: int
    timestamp_ms: int
    file_path: str
    checksum: str
    created_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "checkpoint_id": self.checkpoint_id,
            "symbol": self.symbol,
            "event_type": self.event_type.value,
            "sequence_id": self.sequence_id,
            "timestamp_ms": self.timestamp_ms,
            "file_path": self.file_path,
            "checksum": self.checksum,
            "created_ms": self.created_ms,
        }


class DataRecovery:
    """Handles data recovery from gaps and interruptions."""

    def __init__(self, checkpoint_dir: str = ".jetro/data_checkpoints"):
        self.checkpoint_dir = checkpoint_dir
        self._checkpoints: Dict[str, RecoveryCheckpoint] = {}
        self._recovery_attempts: Dict[str, int] = {}
        self._max_attempts = 3

    def save_checkpoint(self, checkpoint: RecoveryCheckpoint) -> None:
        """Save a recovery checkpoint."""
        self._checkpoints[checkpoint.checkpoint_id] = checkpoint
        # Persist to disk
        import os
        os.makedirs(self.checkpoint_dir, exist_ok=True)
        path = os.path.join(self.checkpoint_dir, f"{checkpoint.checkpoint_id}.json")
        with open(path, "w") as f:
            import json
            json.dump(checkpoint.to_dict(), f, indent=2)

    def load_checkpoint(self, checkpoint_id: str) -> Optional[RecoveryCheckpoint]:
        """Load a recovery checkpoint."""
        if checkpoint_id in self._checkpoints:
            return self._checkpoints[checkpoint_id]
        # Try to load from disk
        import os, json
        path = os.path.join(self.checkpoint_dir, f"{checkpoint_id}.json")
        if os.path.exists(path):
            with open(path, "r") as f:
                data = json.load(f)
            self._checkpoints[checkpoint_id] = RecoveryCheckpoint(**data)
            return self._checkpoints[checkpoint_id]
        return None

    def recover_from_checkpoint(self, checkpoint_id: str,
                                fetch_data_fn) -> Optional[Dict[str, Any]]:
        """Recover data from a checkpoint using the fetch function."""
        checkpoint = self.load_checkpoint(checkpoint_id)
        if not checkpoint:
            return None

        attempts = self._recovery_attempts.get(checkpoint_id, 0)
        if attempts >= self._max_attempts:
            return None

        try:
            result = fetch_data_fn(checkpoint)
            self._recovery_attempts[checkpoint_id] = 0
            return result
        except Exception as e:
            self._recovery_attempts[checkpoint_id] = attempts + 1
            if self._recovery_attempts[checkpoint_id] >= self._max_attempts:
                return None
            return None

    def validate_checksum(self, checkpoint: RecoveryCheckpoint, data: Any) -> bool:
        """Validate data against checkpoint checksum."""
        import hashlib, json
        data_hash = hashlib.sha256(
            json.dumps(data, sort_keys=True).encode()
        ).hexdigest()
        return data_hash == checkpoint.checksum

    def get_checkpoint_summary(self) -> Dict[str, Any]:
        """Get recovery checkpoint summary."""
        return {
            "total_checkpoints": len(self._checkpoints),
            "by_symbol": {},
        }

    def reset(self, checkpoint_id: str = None) -> None:
        """Reset recovery state."""
        if checkpoint_id:
            self._checkpoints.pop(checkpoint_id, None)
            self._recovery_attempts.pop(checkpoint_id, None)
        else:
            self._checkpoints.clear()
            self._recovery_attempts.clear()


# Add to_dict to RecoveryCheckpoint
RecoveryCheckpoint.to_dict = lambda self: {
    "checkpoint_id": self.checkpoint_id,
    "symbol": self.symbol,
    "event_type": self.event_type.value,
    "sequence_id": self.sequence_id,
    "timestamp_ms": self.timestamp_ms,
    "file_path": self.file_path,
    "checksum": self.checksum,
    "created_ms": self.created_ms,
}
