"""Learning Memory for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple



class MemoryEntryType(Enum):
    """Types of memory entries."""
    OBSERVED_FACT = "observed_fact"
    HYPOTHESIS = "hypothesis"
    INFERENCE = "inference"
    FAILED_EXPERIMENT = "failed_experiment"
    VERIFIED_RESULT = "verified_result"


class MemoryStatus(Enum):
    """Status of a memory entry."""
    ACTIVE = "active"
    ARCHIVED = "archived"
    SUPERSEDED = "superseded"


@dataclass
class MemoryEntry:
    """A memory entry."""
    entry_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    entry_type: MemoryEntryType = MemoryEntryType.OBSERVED_FACT
    content: str = ""
    source: str = ""
    tags: List[str] = field(default_factory=list)
    status: MemoryStatus = MemoryStatus.ACTIVE
    confidence: float = 1.0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    references: List[str] = field(default_factory=list)


class LearningMemory:
    """Manages persistent operational memory.

    The system must distinguish:
    - OBSERVED FACT
    - HYPOTHESIS
    - INFERENCE
    - FAILED EXPERIMENT
    - VERIFIED RESULT

    Do not allow a failed hypothesis to become a verified fact.
    """

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.entries: Dict[str, MemoryEntry] = {}
        self.audit_trail: List[Dict[str, Any]] = []

    def store(self, entry_type: MemoryEntryType, content: str, source: str = "",
              tags: List[str] = None, confidence: float = 1.0, references: List[str] = None) -> MemoryEntry:
        """Store a new memory entry."""
        # Prevent failed hypothesis from becoming verified result
        if entry_type == MemoryEntryType.VERIFIED_RESULT:
            # Check if there's a failed experiment with similar content
            for existing in self.entries.values():
                if (existing.entry_type == MemoryEntryType.FAILED_EXPERIMENT and
                        existing.content == content and existing.status == MemoryStatus.ACTIVE):
                    raise ValueError("Cannot mark a failed experiment as verified result")

        entry = MemoryEntry(
            entry_type=entry_type,
            content=content,
            source=source,
            tags=tags or [],
            confidence=confidence,
            references=references or [],
        )
        self.entries[entry.entry_id] = entry
        self._log_audit("store", {"entry_id": entry.entry_id, "type": entry_type.value})
        return entry

    def search(self, query: str) -> List[MemoryEntry]:
        """Search memory entries."""
        results = []
        for entry in self.entries.values():
            if query.lower() in entry.content.lower() or query.lower() in entry.source.lower():
                results.append(entry)
        return results

    def get_by_type(self, entry_type: MemoryEntryType) -> List[MemoryEntry]:
        """Get all entries of a specific type."""
        return [e for e in self.entries.values() if e.entry_type == entry_type]

    def get_by_status(self, status: MemoryStatus) -> List[MemoryEntry]:
        """Get all entries with a specific status."""
        return [e for e in self.entries.values() if e.status == status]

    def update_status(self, entry_id: str, new_status: MemoryStatus) -> bool:
        """Update the status of a memory entry."""
        entry = self.entries.get(entry_id)
        if not entry:
            return False
        # Prevent failed experiment from becoming verified
        if entry.entry_type == MemoryEntryType.FAILED_EXPERIMENT and new_status == MemoryStatus.ACTIVE:
            if entry.status == MemoryStatus.ACTIVE:
                return False  # Cannot reactivate a failed experiment
        entry.status = new_status
        entry.updated_at = time.time()
        self._log_audit("update_status", {"entry_id": entry_id, "status": new_status.value})
        return True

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