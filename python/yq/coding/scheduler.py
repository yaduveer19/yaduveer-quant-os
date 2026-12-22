"""Coding Task Scheduler — deterministic scheduling for coding tasks."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional

from .contracts import CodingTaskStatus, CodingTaskContract, CodingAgentRole


class CodingTaskScheduler:
    """Deterministic scheduling for coding tasks.

    Supports: PRIORITY, FIFO, ROUND_ROBIN policies.
    No unbounded task creation; capacity enforced.
    """

    def __init__(self, policy: str = "PRIORITY", max_queue_size: int = 1000):
        self._policy = policy
        self._max_queue_size = max_queue_size
        self._queue: List[CodingTaskContract] = []
        self._agent_queues: Dict[CodingAgentRole, List[CodingTaskContract]] = (
            defaultdict(list)
        )
        self._task_index: Dict[str, int] = {}  # task_id -> position in queue

    def can_accept(self) -> bool:
        """Check if task can be accepted (queue not full)."""
        return len(self._queue) < self._max_queue_size

    def put(self, task: CodingTaskContract) -> bool:
        """Add task to queue. Returns True if accepted."""
        if not self.can_accept():
            return False
        self._queue.append(task)
        self._task_index[task.task_id] = len(self._queue) - 1
        return True

    def get_next(self) -> Optional[CodingTaskContract]:
        """Get next task according to scheduling policy."""
        if not self._queue:
            return None

        if self._policy == "FIFO":
            task = self._queue.pop(0)
        elif self._policy == "ROUND_ROBIN":
            # Simple round-robin: take first, move to end if multiple
            if len(self._queue) > 1:
                task = self._queue.pop(0)
                self._queue.append(task)
            else:
                task = self._queue.pop(0)
        else:  # PRIORITY (default)
            # Sort by priority (lower number = higher priority), then by insertion order
            self._queue.sort(key=lambda t: (t.priority, t._get_created_ms() if hasattr(t, '_get_created_ms') else 0))
            task = self._queue.pop(0)

        self._task_index.pop(task.task_id, None)
        return task

    def _get_created_ms(self) -> int:
        """Helper to get creation time - stub for integration."""
        return 0

    def is_full(self) -> bool:
        """Check if queue is at capacity."""
        return len(self._queue) >= self._max_queue_size

    def size(self) -> int:
        """Current queue size."""
        return len(self._queue)

    def peek(self) -> Optional[CodingTaskContract]:
        """Look at next task without removing."""
        if not self._queue:
            return None
        return self._queue[0]

    def reserve_for_role(self, role: CodingAgentRole) -> List[CodingTaskContract]:
        """Get tasks reserved for a specific agent role."""
        return self._agent_queues.get(role, [])

    def release_role_tasks(self, role: CodingAgentRole, count: int = -1) -> List[CodingTaskContract]:
        """Release tasks for a role, removing from their queue."""
        tasks = self._agent_queues.get(role, [])
        if count > 0:
            tasks = tasks[:count]
        self._agent_queues[role] = tasks[count:] if count > 0 else []
        return tasks

    def stats(self) -> Dict[str, Any]:
        """Get scheduler statistics."""
        return {
            "policy": self._policy,
            "queue_size": len(self._queue),
            "max_queue_size": self._max_queue_size,
            "is_full": self.is_full(),
            "total_tasks": len(self._task_index),
        }
