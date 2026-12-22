"""Market data scheduler for Phase 11 market intelligence.

Provides configurable scheduling for continuous market data collection,
frequent data-quality checks, periodic feature computation, scheduled
research experiments, periodic strategy validation, continuous paper-trading
monitoring, and daily research summaries.
"""
from __future__ import annotations

import time
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional
from enum import Enum

from . import DataType


class ScheduleType(str, Enum):
    """Types of scheduled tasks."""
    CONTINUOUS = "CONTINUOUS"
    INTERVAL = "INTERVAL"
    CRON = "CRON"
    ONCE = "ONCE"


class TaskStatus(str, Enum):
    """Status of a scheduled task."""
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PAUSED = "PAUSED"
    CANCELLED = "CANCELLED"


@dataclass
class ScheduledTask:
    """A scheduled task."""
    task_id: str
    name: str
    schedule_type: ScheduleType
    interval_ms: int = 0
    cron_expression: str = ""
    callback: Optional[Callable] = None
    status: TaskStatus = TaskStatus.PENDING
    last_run_ms: int = 0
    next_run_ms: int = 0
    run_count: int = 0
    error_count: int = 0
    max_runs: int = 0  # 0 = unlimited
    enabled: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "name": self.name,
            "schedule_type": self.schedule_type.value,
            "interval_ms": self.interval_ms,
            "cron_expression": self.cron_expression,
            "status": self.status.value,
            "last_run_ms": self.last_run_ms,
            "next_run_ms": self.next_run_ms,
            "run_count": self.run_count,
            "error_count": self.error_count,
            "max_runs": self.max_runs,
            "enabled": self.enabled,
            "metadata": self.metadata,
        }

    def should_run(self) -> bool:
        """Check if the task should run now."""
        if not self.enabled or self.status in (TaskStatus.PAUSED, TaskStatus.CANCELLED):
            return False
        if self.max_runs > 0 and self.run_count >= self.max_runs:
            return False
        now = int(time.time() * 1000)
        if self.schedule_type == ScheduleType.CONTINUOUS:
            return True
        if self.schedule_type == ScheduleType.INTERVAL:
            if self.next_run_ms == 0:
                self.next_run_ms = now + self.interval_ms
                return True
            return now >= self.next_run_ms
        if self.schedule_type == ScheduleType.ONCE:
            return self.run_count == 0
        return False

    def mark_run(self, success: bool = True) -> None:
        """Mark a task run."""
        now = int(time.time() * 1000)
        self.last_run_ms = now
        self.run_count += 1
        if success:
            self.status = TaskStatus.COMPLETED
        else:
            self.status = TaskStatus.FAILED
            self.error_count += 1
        
        if self.schedule_type == ScheduleType.INTERVAL:
            self.next_run_ms = now + self.interval_ms


class MarketDataScheduler:
    """Schedules and manages market data tasks."""

    def __init__(self, max_concurrent: int = 4):
        self.max_concurrent = max_concurrent
        self._tasks: Dict[str, ScheduledTask] = {}
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def add_task(self, task: ScheduledTask) -> None:
        """Add a scheduled task."""
        with self._lock:
            self._tasks[task.task_id] = task

    def remove_task(self, task_id: str) -> bool:
        """Remove a task."""
        with self._lock:
            if task_id in self._tasks:
                del self._tasks[task_id]
                return True
            return False

    def get_task(self, task_id: str) -> Optional[ScheduledTask]:
        return self._tasks.get(task_id)

    def get_all_tasks(self) -> List[ScheduledTask]:
        return list(self._tasks.values())

    def get_pending_tasks(self) -> List[ScheduledTask]:
        return [t for t in self._tasks.values() if t.should_run()]

    def run_pending(self) -> Dict[str, Any]:
        """Run all pending tasks."""
        results = {"run": 0, "failed": 0, "skipped": 0}
        pending = self.get_pending_tasks()
        
        for task in pending:
            if task.callback is None:
                results["skipped"] += 1
                continue
            try:
                task.status = TaskStatus.RUNNING
                task.callback()
                task.mark_run(success=True)
                results["run"] += 1
            except Exception as e:
                task.mark_run(success=False)
                results["failed"] += 1
                task.metadata["last_error"] = str(e)
        
        return results

    def start(self, interval_ms: int = 1000) -> None:
        """Start the scheduler loop."""
        if self._running:
            return
        self._running = True
        
        def loop():
            while self._running:
                self.run_pending()
                time.sleep(interval_ms / 1000.0)
        
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the scheduler loop."""
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)

    def pause_task(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task:
            task.status = TaskStatus.PAUSED
            task.enabled = False
            return True
        return False

    def resume_task(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task:
            task.status = TaskStatus.PENDING
            task.enabled = True
            return True
        return False

    def cancel_task(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task:
            task.status = TaskStatus.CANCELLED
            task.enabled = False
            return True
        return False

    def get_summary(self) -> Dict[str, Any]:
        total = len(self._tasks)
        running = sum(1 for t in self._tasks.values() if t.status == TaskStatus.RUNNING)
        completed = sum(1 for t in self._tasks.values() if t.status == TaskStatus.COMPLETED)
        failed = sum(1 for t in self._tasks.values() if t.status == TaskStatus.FAILED)
        pending = sum(1 for t in self._tasks.values() if t.status == TaskStatus.PENDING)
        return {
            "total_tasks": total,
            "running": running,
            "completed": completed,
            "failed": failed,
            "pending": pending,
            "scheduler_running": self._running,
        }

    def reset(self) -> None:
        self._tasks.clear()
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2)
        self._thread = None
