"""Bounded task queue for agent task management.

Prevents unbounded message queues and runaway task creation.
Uses FIFO with configurable capacity and timeout handling.
"""

from __future__ import annotations

import time
import uuid
from collections import deque
from typing import Any, Dict, List, Optional

from .contracts import TaskContract


class BoundedTaskQueue:
    """Bounded task queue that prevents unbounded task creation.

    Key features:
    - Fixed capacity with backpressure
    - Timeout handling
    - Duplicate task detection
    - FIFO ordering
    """

    def __init__(self, capacity: int = 1000):
        self.capacity = max(capacity, 1)
        self._queue: "deque[TaskContract]" = deque(maxlen=self.capacity)
        self._task_index: dict[str, TaskContract] = {}  # task_id -> task for dedup
        self._audit_log: list[dict] = []

    @property
    def size(self) -> int:
        return len(self._queue)

    @property
    def is_full(self) -> bool:
        return len(self._queue) >= self.capacity

    def put(self, task: TaskContract) -> bool:
        """Add a task to the queue. Returns True if accepted, False if full."""
        if self.is_full:
            # Apply backpressure: record and drop oldest task
            self._audit_log.append({
                "action": "QUEUE_FULL",
                "queue_size": len(self._queue),
                "capacity": self.capacity,
                "task_id": task.task_id,
                "timestamp_ms": int(time.time() * 1000),
            })
            # Drop oldest task to make room (FIFO)
            dropped = self._queue.popleft() if self._queue else None
            self._task_index.pop(dropped.task_id, None) if dropped else None
            self._queue.append(task)
            self._task_index[task.task_id] = task
            return False  # backpressure applied
        self._queue.append(task)
        self._task_index[task.task_id] = task
        return True

    def get(self) -> Optional[TaskContract]:
        """Get and remove the oldest task (FIFO). Returns None if empty."""
        if not self._queue:
            return None
        task = self._queue.popleft()
        self._task_index.pop(task.task_id, None)
        return task

    def get_task(self, task_id: str) -> Optional[TaskContract]:
        """Get a task by ID without removing it."""
        return self._task_index.get(task_id)

    def remove(self, task_id: str) -> bool:
        """Remove a task from the queue by ID."""
        task = self._task_index.pop(task_id, None)
        if task is None:
            return False
        # Remove from deque
        new_queue = []
        found = False
        for t in self._queue:
            if t.task_id == task_id and not found:
                found = True
                continue  # skip this task
            new_queue.append(t)
        self._queue = new_queue if not found else deque(new_queue)
        # Recount since deque may have been converted
        if not isinstance(self._queue, deque):
            self._queue = deque(self._queue)
        return True

    def contains(self, task_id: str) -> bool:
        """Check if a task ID exists in the queue."""
        return task_id in self._task_index

    def duplicate_check(self, task: TaskContract) -> bool:
        """Check if a task with same correlation_id or similar payload already exists."""
        for t in self._task_index.values():
            # Check correlation_id
            if task.correlation_id and task.correlation_id == t.correlation_id:
                return True
            # Check payload fingerprint
            if frozenset(task.payload.items()) == frozenset(t.payload.items()):
                return True
        return False

    def get_stats(self) -> dict:
        return {
            "capacity": self.capacity,
            "size": len(self._queue),
            "is_full": self.is_full,
            "queued_tasks": len(self._task_index),
        }

    def get_audit_log(self, limit: int = 50) -> List[dict]:
        return list(self._audit_log[-limit:])


# Singleton global task queue
_global_queue: Optional[BoundedTaskQueue] = None


def get_global_task_queue(capacity: int = 1000) -> BoundedTaskQueue:
    """Get the global bounded task queue (singleton)."""
    global _global_queue
    if _global_queue is None:
        _global_queue = BoundedTaskQueue(capacity=capacity)
    return _global_queue


def reset_global_task_queue() -> None:
    global _global_queue
    _global_queue = None
