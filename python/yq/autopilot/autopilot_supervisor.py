"""Autopilot supervisor for Phase 11.

Coordinates market data collection, data validation, research scheduling,
experiment execution, strategy lifecycle, paper trading, risk monitoring,
failure recovery, persistent memory, and reporting.
"""
from __future__ import annotations

import json
import time
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set

from . import OperatingMode


class AutopilotState(str, Enum):
    """State of the autopilot."""
    UNINITIALIZED = "UNINITIALIZED"
    INITIALIZING = "INITIALIZING"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    SUSPENDED = "SUSPENDED"
    SHUTTING_DOWN = "SHUTTING_DOWN"
    STOPPED = "STOPPED"
    ERROR = "ERROR"


@dataclass
class AutopilotConfig:
    """Configuration for the autopilot supervisor."""
    target_capital: float = 1000000.0
    horizon_days: int = 10
    starting_capital: float = 10000.0
    max_drawdown_pct: float = 0.20
    risk_of_ruin_tolerance: float = 0.01
    checkpoint_dir: str = ".jetro/autopilot_state"
    audit_log_dir: str = ".jetro/audit_log"
    max_concurrent_tasks: int = 4
    heartbeat_interval_ms: int = 5000
    resource_check_interval_ms: int = 10000
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "target_capital": self.target_capital,
            "horizon_days": self.horizon_days,
            "starting_capital": self.starting_capital,
            "max_drawdown_pct": self.max_drawdown_pct,
            "risk_of_ruin_tolerance": self.risk_of_ruin_tolerance,
            "checkpoint_dir": self.checkpoint_dir,
            "audit_log_dir": self.audit_log_dir,
            "max_concurrent_tasks": self.max_concurrent_tasks,
            "heartbeat_interval_ms": self.heartbeat_interval_ms,
            "resource_check_interval_ms": self.resource_check_interval_ms,
        }


@dataclass
class AuditRecord:
    """An audit record for important decisions."""
    record_id: str
    timestamp_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    mode: OperatingMode = OperatingMode.OBSERVE
    action: str = ""
    details: Dict[str, Any] = field(default_factory=dict)
    component: str = ""
    result: str = "OK"
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "record_id": self.record_id,
            "timestamp_ms": self.timestamp_ms,
            "mode": self.mode.value,
            "action": self.action,
            "details": self.details,
            "component": self.component,
            "result": self.result,
            "error": self.error,
        }


class AutopilotSupervisor:
    """Supervises the entire autopilot system."""

    def __init__(self, config: AutopilotConfig = None):
        self.config = config or AutopilotConfig()
        self._state = AutopilotState.UNINITIALIZED
        self._current_mode = OperatingMode.OBSERVE
        self._mode_history: List[OperatingMode] = [OperatingMode.OBSERVE]
        self._audit_records: List[AuditRecord] = []
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._components: Dict[str, Any] = {}
        self._task_queue: List[Dict[str, Any]] = []
        self._last_heartbeat_ms = 0
        self._error_count = 0
        self._max_errors = 10

    def register_component(self, name: str, component: Any) -> None:
        """Register a component with the supervisor."""
        with self._lock:
            self._components[name] = component
        self._audit("register_component", {"component": name}, component=name)

    def get_component(self, name: str) -> Optional[Any]:
        return self._components.get(name)

    def initialize(self) -> bool:
        """Initialize the autopilot."""
        self._state = AutopilotState.INITIALIZING
        self._audit("initialize", {"config": self.config.to_dict()}, component="supervisor")
        
        try:
            # Load persistent state if exists
            self._load_state()
            self._state = AutopilotState.STOPPED
            self._audit("initialize_complete", {"state": self._state.value}, component="supervisor")
            return True
        except Exception as e:
            self._state = AutopilotState.ERROR
            self._audit("initialize_failed", {"error": str(e)}, component="supervisor", result="FAILED")
            return False

    def start(self) -> bool:
        """Start the autopilot."""
        if self._state not in (AutopilotState.STOPPED, AutopilotState.PAUSED):
            return False
        
        self._state = AutopilotState.RUNNING
        self._running = True
        self._audit("start", {"mode": self._current_mode.value}, component="supervisor")
        
        def loop():
            while self._running:
                try:
                    self._heartbeat()
                    self._process_tasks()
                    self._check_health()
                    time.sleep(self.config.heartbeat_interval_ms / 1000.0)
                except Exception as e:
                    self._error_count += 1
                    self._audit("error", {"error": str(e)}, component="supervisor", result="FAILED")
                    if self._error_count >= self._max_errors:
                        self.suspend("Too many errors")
                        break
        
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()
        return True

    def pause(self) -> bool:
        """Pause the autopilot."""
        if self._state != AutopilotState.RUNNING:
            return False
        self._state = AutopilotState.PAUSED
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        self._audit("pause", {"mode": self._current_mode.value}, component="supervisor")
        return True

    def resume(self) -> bool:
        """Resume the autopilot."""
        if self._state != AutopilotState.PAUSED:
            return False
        return self.start()

    def suspend(self, reason: str = "") -> bool:
        """Suspend the autopilot."""
        self._current_mode = OperatingMode.SUSPENDED
        self._state = AutopilotState.SUSPENDED
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        self._audit("suspend", {"reason": reason, "mode": OperatingMode.SUSPENDED.value}, component="supervisor")
        return True

    def safe_shutdown(self) -> bool:
        """Perform safe shutdown."""
        self._current_mode = OperatingMode.SAFE_SHUTDOWN
        self._state = AutopilotState.SHUTTING_DOWN
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=10)
        
        # Save state
        self._save_state()
        self._state = AutopilotState.STOPPED
        self._audit("safe_shutdown", {"mode": OperatingMode.SAFE_SHUTDOWN.value}, component="supervisor")
        return True

    def set_mode(self, mode: OperatingMode, reason: str = "") -> bool:
        """Set the operating mode."""
        if mode == OperatingMode.SAFE_SHUTDOWN:
            return self.safe_shutdown()
        if mode == OperatingMode.SUSPENDED:
            return self.suspend(reason)
        
        with self._lock:
            self._current_mode = mode
            self._mode_history.append(mode)
        self._audit("set_mode", {"mode": mode.value, "reason": reason}, component="supervisor")
        return True

    def get_mode(self) -> OperatingMode:
        return self._current_mode

    def get_state(self) -> AutopilotState:
        return self._state

    def add_task(self, task: Dict[str, Any]) -> None:
        """Add a task to the queue."""
        with self._lock:
            self._task_queue.append(task)

    def _process_tasks(self) -> None:
        """Process queued tasks."""
        with self._lock:
            if not self._task_queue:
                return
            task = self._task_queue.pop(0)
        
        try:
            task_type = task.get("type", "")
            if task_type == "collect_data":
                self._handle_collect_data(task)
            elif task_type == "research":
                self._handle_research(task)
            elif task_type == "backtest":
                self._handle_backtest(task)
            elif task_type == "validate":
                self._handle_validate(task)
            elif task_type == "paper_trade":
                self._handle_paper_trade(task)
            else:
                self._audit("unknown_task", {"task": task}, component="supervisor", result="FAILED")
        except Exception as e:
            self._audit("task_error", {"task": task, "error": str(e)}, component="supervisor", result="FAILED")

    def _handle_collect_data(self, task: Dict[str, Any]) -> None:
        """Handle data collection task."""
        self._audit("collect_data", task, component="market_data")

    def _handle_research(self, task: Dict[str, Any]) -> None:
        """Handle research task."""
        self._audit("research", task, component="alpha_factory")

    def _handle_backtest(self, task: Dict[str, Any]) -> None:
        """Handle backtest task."""
        self._audit("backtest", task, component="backtest")

    def _handle_validate(self, task: Dict[str, Any]) -> None:
        """Handle validation task."""
        self._audit("validate", task, component="validation")

    def _handle_paper_trade(self, task: Dict[str, Any]) -> None:
        """Handle paper trading task."""
        self._audit("paper_trade", task, component="paper_autopilot")

    def _heartbeat(self) -> None:
        """Send heartbeat."""
        self._last_heartbeat_ms = int(time.time() * 1000)
        # Check component health
        for name, comp in self._components.items():
            if hasattr(comp, "get_status"):
                try:
                    status = comp.get_status()
                except Exception:
                    pass

    def _check_health(self) -> None:
        """Check system health."""
        # Check data quality
        market_data = self.get_component("market_data")
        if market_data and hasattr(market_data, "run_health_check"):
            try:
                health = market_data.run_health_check()
                if health.get("critical", 0) > 0:
                    self._audit("health_check", {"critical": health.get("critical", 0), "status": "critical"}, component="market_data")
            except Exception:
                pass

    def _audit(self, action: str, details: Dict[str, Any] = None,
               component: str = "supervisor", result: str = "OK",
               error: str = "") -> None:
        """Record an audit entry."""
        record = AuditRecord(
            record_id=f"audit_{int(time.time() * 1000)}_{len(self._audit_records)}",
            timestamp_ms=int(time.time() * 1000),
            mode=self._current_mode,
            action=action,
            details=details or {},
            component=component,
            result=result,
            error=error,
        )
        with self._lock:
            self._audit_records.append(record)
        # Persist to disk
        self._persist_audit_record(record)

    def _persist_audit_record(self, record: AuditRecord) -> None:
        """Persist audit record to disk."""
        import os
        try:
            os.makedirs(self.config.audit_log_dir, exist_ok=True)
            path = os.path.join(self.config.audit_log_dir, "audit_log.jsonl")
            with open(path, "a") as f:
                f.write(json.dumps(record.to_dict()) + "\n")
        except Exception:
            pass

    def _save_state(self) -> None:
        """Save persistent state."""
        import os
        try:
            os.makedirs(self.config.checkpoint_dir, exist_ok=True)
            state = {
                "state": self._state.value,
                "mode": self._current_mode.value,
                "mode_history": [m.value for m in self._mode_history],
                "error_count": self._error_count,
                "timestamp": int(time.time() * 1000),
            }
            path = os.path.join(self.config.checkpoint_dir, "autopilot_state.json")
            with open(path, "w") as f:
                json.dump(state, f, indent=2)
        except Exception:
            pass

    def _load_state(self) -> None:
        """Load persistent state."""
        import os
        path = os.path.join(self.config.checkpoint_dir, "autopilot_state.json")
        if os.path.exists(path):
            try:
                with open(path, "r") as f:
                    state = json.load(f)
                self._state = AutopilotState(state.get("state", "STOPPED"))
                self._current_mode = OperatingMode(state.get("mode", "OBSERVE"))
                self._error_count = state.get("error_count", 0)
            except Exception:
                pass

    def get_audit_records(self, limit: int = 100) -> List[AuditRecord]:
        """Get recent audit records."""
        with self._lock:
            return self._audit_records[-limit:]

    def get_status(self) -> Dict[str, Any]:
        """Get supervisor status."""
        return {
            "state": self._state.value,
            "mode": self._current_mode.value,
            "mode_history": [m.value for m in self._mode_history],
            "component_count": len(self._components),
            "task_queue_size": len(self._task_queue),
            "error_count": self._error_count,
            "last_heartbeat_ms": self._last_heartbeat_ms,
            "running": self._running,
            "audit_record_count": len(self._audit_records),
        }

    def reset(self) -> None:
        """Reset supervisor state."""
        self._state = AutopilotState.UNINITIALIZED
        self._current_mode = OperatingMode.OBSERVE
        self._mode_history = [OperatingMode.OBSERVE]
        self._audit_records.clear()
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        self._thread = None
        self._components.clear()
        self._task_queue.clear()
        self._error_count = 0
        self._last_heartbeat_ms = 0
