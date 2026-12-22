"""Priority Engine for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple



@dataclass
class PriorityItem:
    """An item with a priority."""
    item_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    description: str = ""
    priority: int = 0
    impact: float = 0.0
    risk: float = 0.0
    cost: float = 0.0
    dependencies: List[str] = field(default_factory=list)


class PriorityBasis(Enum):
    """Basis for priority calculation."""
    IMPACT = "impact"
    RISK = "risk"
    COST = "cost"
    DEPENDENCY = "dependency"
    URGENCY = "urgency"


@dataclass
class PriorityConfiguration:
    """Configuration for priority calculation."""
    impact_weight: float = 0.4
    risk_weight: float = 0.2
    cost_weight: float = 0.2
    dependency_weight: float = 0.2
    max_queue_size: int = 1000


class PriorityEngine:
    """Manages priorities for tasks and items."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.priority_config = PriorityConfiguration()
        self.items: Dict[str, PriorityItem] = {}
        self.audit_trail: List[Dict[str, Any]] = []

    def add_item(self, description: str, priority: int = 0, impact: float = 0.0,
                 risk: float = 0.0, cost: float = 0.0, dependencies: List[str] = None) -> PriorityItem:
        """Add an item to the priority queue."""
        item = PriorityItem(
            description=description,
            priority=priority,
            impact=impact,
            risk=risk,
            cost=cost,
            dependencies=dependencies or [],
        )
        self.items[item.item_id] = item
        self._log_audit("add_item", {"item_id": item.item_id})
        return item

    def calculate_priority(self, item_id: str) -> float:
        """Calculate the priority score for an item."""
        item = self.items.get(item_id)
        if not item:
            return 0.0

        score = (
            self.priority_config.impact_weight * item.impact +
            self.priority_config.risk_weight * item.risk +
            self.priority_config.cost_weight * (1.0 - item.cost) +
            self.priority_config.dependency_weight * (1.0 if not item.dependencies else 0.5)
        )
        return score

    def get_top_items(self, n: int = 10) -> List[PriorityItem]:
        """Get the top N priority items."""
        sorted_items = sorted(self.items.values(), key=lambda x: -self.calculate_priority(x.item_id))
        return sorted_items[:n]

    def reorder_items(self) -> List[PriorityItem]:
        """Reorder all items by priority."""
        return sorted(self.items.values(), key=lambda x: -self.calculate_priority(x.item_id))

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