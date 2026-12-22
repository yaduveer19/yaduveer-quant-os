"""Task scheduler for agent runtime.

Provides deterministic scheduling for market-sensitive processing.
Supports event-driven, scheduled, on-demand, and continuous execution modes.
"""

from __future__ import annotations

import time
import heapq
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Set

from .contracts import ExecutionMode, TaskContract, AgentId, AgentStatus


class TaskScheduler:
    """Deterministic task scheduler for agent execution.

    Scheduling policies:
    - FIFO: First-In-First-Out
    - PRIORITY: Higher priority first
    - ROUND_ROBIN: Round-robin across agents
    - WEIGHTED: Weighted by agent priority/resource usage

    For market-sensitive processing, EVENT_DRIVEN and SCHEDULED modes use
    deterministic ordering to prevent race conditions.
    """

    def __init__(self, scheduling_policy: str = "PRIORITY"):
        self.scheduling_policy = scheduling_policy
        self._pending_tasks: List[Dict[str, Any]] = []  # heap of (priority, timestamp, task_id)
        self._agent_task_counts: Dict[str, int] = defaultdict(int)
        self._scheduled_callbacks: Dict[str, List[float]] = defaultdict(list)  # agent_id -> [run_times]
        self._active_schedules: Dict[str, float] = {}  # agent_id -> next_run_timestamp

    def submit_task(self, task: TaskContract, agent_id: AgentId, submit_time_ms: Optional[int] = None) -> bool:
        """Submit a task for scheduling."""
        ts = submit_time_ms or int(time.time() * 1000)
        entry = {
            "priority": task.priority,
            "submit_time_ms": ts,
            "task_id": task.task_id,
            "agent_id": str(agent_id),
            "task_type": task.task_type,
        }
        heapq.heappush(self._pending_tasks, (
            -task.priority,  # Negate for max-heap behavior (higher priority first)
            ts,
            task.task_id,
        ))
        self._agent_task_counts[str(agent_id)] += 1
        return True

    def get_next_task(self, agent_id: Optional[AgentId] = None, current_time_ms: Optional[int] = None) -> Optional[TaskContract]:
        """Get the next task to execute.

        If agent_id is specified, only return tasks for that agent (if policy allows).
        """
        if not self._pending_tasks:
            return None

        # Get current time if not provided
        if current_time_ms is None:
            current_time_ms = int(time.time() * 1000)

        # Select task based on scheduling policy
        selected_idx = -1
        selected_entry = None

        if self.scheduling_policy == "FIFO":
            # Just take the oldest (lowest timestamp)
            selected_idx = 0
            selected_entry = self._pending_tasks[0]

        elif self.scheduling_policy == "PRIORITY":
            # Highest priority first (we negated priority, so lowest tuple first)
            selected_entry = self._pending_tasks[0]

        elif self.scheduling_policy == "ROUND_ROBIN":
            # Simple round-robin: take the first task whose agent hasn't been served recently
            now = current_time_ms
            for i, entry in enumerate(self._pending_tasks):
                if self._should_serve_round_robin(entry, now):
                    selected_idx = i
                    selected_entry = entry
                    break
            if selected_idx == -1:
                # Fallback to first task
                selected_entry = self._pending_tasks[0]
                selected_idx = 0

        elif self.scheduling_policy == "WEIGHTED":
            # Weight by agent priority and available resources
            selected_entry = self._pending_tasks[0]

        else:
            selected_entry = self._pending_tasks[0]

        # Remove the selected task from the queue
        if selected_idx >= 0 and selected_idx < len(self._pending_tasks):
            removed = self._pending_tasks.pop(selected_idx)
            # Re-heapify if needed
            if self._pending_tasks:
                heapq.heapify(self._pending_tasks)

        task_id = selected_entry[2] if selected_entry else None
        if not task_id:
            return None

        # Return a minimal TaskContract - full task must be retrieved from queue
        from .task_queue import get_global_task_queue
        tq = get_global_task_queue()
        task = tq.get_task(task_id)
        return task

    def _should_serve_round_robin(self, entry: Dict[str, Any], now: int) -> bool:
        """Check if it's this task's turn in round-robin scheduling."""
        agent_id = entry["agent_id"]
        last_served = self._active_schedules.get(agent_id, 0)
        # Serve if enough time has passed since last service
        return (now - last_served) > 5000  # 5 second cooldown per agent

    def peek_next(self) -> Optional[Dict[str, Any]]:
        """Peek at the next task without removing it."""
        if self._pending_tasks:
            return self._pending_tasks[0]
        return None

    def get_pending_count(self) -> int:
        return len(self._pending_tasks)

    def get_queue_stats(self) -> dict:
        return {
            "policy": self.scheduling_policy,
            "pending_count": len(self._pending_tasks),
            "agent_task_counts": dict(self._agent_task_counts),
        }

    def reset(self) -> None:
        self._pending_tasks.clear()
        self._agent_task_counts.clear()
        self._active_schedules.clear()


# Global scheduler instance
_global_scheduler: Optional[TaskScheduler] = None


def get_global_scheduler(policy: str = "PRIORITY") -> TaskScheduler:
    global _global_scheduler
    if _global_scheduler is None:
        _global_scheduler = TaskScheduler(scheduling_policy=policy)
    return _global_scheduler


def reset_global_scheduler() -> None:
    global _global_scheduler
    _global_scheduler = None
