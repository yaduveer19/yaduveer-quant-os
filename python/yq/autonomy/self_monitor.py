"""Self Monitor for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple



class AlertSeverity(Enum):
    """Severity of an alert."""
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


@dataclass
class Alert:
    """A system alert."""
    alert_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    severity: AlertSeverity = AlertSeverity.INFO
    message: str = ""
    source: str = ""
    timestamp: float = field(default_factory=time.time)
    resolved: bool = False


@dataclass
class MetricPoint:
    """A metric data point."""
    metric_name: str = ""
    value: float = 0.0
    timestamp: float = field(default_factory=time.time)
    tags: Dict[str, str] = field(default_factory=dict)


class SelfMonitor:
    """Monitors system health and generates alerts."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.alerts: List[Alert] = []
        self.metrics: List[MetricPoint] = []
        self.audit_trail: List[Dict[str, Any]] = []

    def record_metric(self, metric_name: str, value: float, tags: Dict[str, str] = None) -> MetricPoint:
        """Record a metric data point."""
        metric = MetricPoint(metric_name=metric_name, value=value, tags=tags or {})
        self.metrics.append(metric)
        if len(self.metrics) > 1000:
            self.metrics = self.metrics[-500:]
        return metric

    def create_alert(self, severity: AlertSeverity, message: str, source: str = "") -> Alert:
        """Create a new alert."""
        alert = Alert(severity=severity, message=message, source=source)
        self.alerts.append(alert)
        self._log_audit("create_alert", {"alert_id": alert.alert_id, "severity": severity.value})
        return alert

    def get_active_alerts(self) -> List[Alert]:
        """Get all unresolved alerts."""
        return [a for a in self.alerts if not a.resolved]

    def resolve_alert(self, alert_id: str) -> bool:
        """Resolve an alert."""
        for alert in self.alerts:
            if alert.alert_id == alert_id:
                alert.resolved = True
                self._log_audit("resolve_alert", {"alert_id": alert_id})
                return True
        return False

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