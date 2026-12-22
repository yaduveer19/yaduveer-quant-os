"""Coding Task Queue — bounded queue with backpressure for coding tasks."""

from __future__ import annotations

from collections import deque
from typing import Any, Deque, Dict, Optional

from .contracts import CodingTaskContract, CodingTaskStatus


class CodingTaskQueue:
    """Bounded task queue with backpressure for coding agents.

    When full, oldest task is dropped and QUEUE_FULL event logged.
    """

    def __init__(self, capacity: int = 1000):
        self._capacity = capacity
        self._queue: Deque[CodingTaskContract] = deque(maxlen=capacity)
        self._dropped_count = 0
        self._event_log: List[Dict[str, Any]] = []

    def put(self, task: CodingTaskContract) -> bool:
        """Put task in queue. Returns True if accepted.
        If full, oldest task dropped, event logged."""
        if len(self._queue) >= self._capacity:
            # Drop oldest (leftmost in deque)
            dropped = self._queue.popleft()
            self._dropped_count += 1
            self._event_log.append({
                "event": "QUEUE_FULL",
                "task_id_dropped": dropped.task_id,
                "timestamp_ms": int(__import__("time").time() * 1000),
            })
        self._queue.append(task)
        return True

    def get(self) -> Optional[CodingTaskContract]:
        """Get next task (FIFO). Returns None if empty."""
        if not self._queue:
            return None
        return self._queue.popleft()

    def peek(self) -> Optional[CodingTaskContract]:
        """Look at next task without removing."""
        if not self._queue:
            return None
        return self._queue[0]

    def size(self) -> int:
        """Current queue size."""
        return len(self._queue)

    def is_full(self) -> bool:
        """Check if queue is at capacity."""
        return len(self._queue) >= self._capacity

    def is_empty(self) -> bool:
        """Check if queue is empty."""
        return len(self._queue) == 0

    def clear(self) -> None:
        """Clear all tasks."""
        self._queue.clear()
        self._dropped_count = 0
        self._event_log.clear()

    def stats(self) -> Dict[str, Any]:
        """Get queue statistics."""
        return {
            "capacity": self._capacity,
            "size": self.size(),
            "is_full": self.is_full(),
            "dropped_count": self._dropped_count,
            "events": len(self._event_log),
        }
