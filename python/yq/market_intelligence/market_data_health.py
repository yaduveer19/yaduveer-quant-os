"""Market data health for Phase 11 market intelligence.

Provides real-time health monitoring of market data streams including
connection status, data freshness, quality scores, and alerting.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from enum import Enum

from . import DataQualityStatus, DataType


class HealthAlertLevel(str, Enum):
    """Health alert levels."""
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


@dataclass
class HealthAlert:
    """A health alert."""
    alert_id: str
    level: HealthAlertLevel
    message: str
    timestamp_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    resolved_ms: Optional[int] = None
    source: str = ""
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "alert_id": self.alert_id,
            "level": self.level.value,
            "message": self.message,
            "timestamp_ms": self.timestamp_ms,
            "resolved_ms": self.resolved_ms,
            "source": self.source,
            "details": self.details,
        }


@dataclass
class StreamHealth:
    """Health status for a market data stream."""
    symbol: str
    event_type: DataType
    status: DataQualityStatus = DataQualityStatus.HEALTHY
    last_event_ts: int = 0
    last_event_age_ms: int = 0
    event_rate_per_sec: float = 0.0
    error_count: int = 0
    reconnect_count: int = 0
    success_count: int = 0
    alerts: List[HealthAlert] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_healthy(self) -> bool:
        return self.status == DataQualityStatus.HEALTHY

    @property
    def is_degraded(self) -> bool:
        return self.status == DataQualityStatus.DEGRADED

    @property
    def is_critical(self) -> bool:
        return self.status == DataQualityStatus.DISCONNECTED

    def record_event(self, event_ts_ms: int) -> List[HealthAlert]:
        """Record a received event and update health."""
        alerts = []
        now = int(time.time() * 1000)
        age = now - event_ts_ms
        self.last_event_ts = event_ts_ms
        self.last_event_age_ms = age
        self.success_count += 1

        if age > 10000:
            alerts.append(HealthAlert(
                alert_id=f"stale_event_{self.symbol}_{self.event_type.value}",
                level=HealthAlertLevel.WARNING,
                message=f"Stale event: {age}ms old",
                source=f"{self.symbol}:{self.event_type.value}",
                details={"age_ms": age},
            ))

        if age > 30000:
            alerts.append(HealthAlert(
                alert_id=f"critical_stale_{self.symbol}_{self.event_type.value}",
                level=HealthAlertLevel.CRITICAL,
                message=f"Critical stale event: {age}ms old",
                source=f"{self.symbol}:{self.event_type.value}",
                details={"age_ms": age},
            ))

        return alerts

    def record_error(self) -> List[HealthAlert]:
        """Record an error."""
        self.error_count += 1
        alerts.append(HealthAlert(
            alert_id=f"error_{self.symbol}_{self.event_type.value}_{self.error_count}",
            level=HealthAlertLevel.WARNING,
            message=f"Data error on {self.symbol}:{self.event_type.value}",
            source=f"{self.symbol}:{self.event_type.value}",
        ))
        return alerts

    def record_reconnect(self) -> List[HealthAlert]:
        """Record a reconnection."""
        self.reconnect_count += 1
        self.status = DataQualityStatus.HEALTHY
        return []

    def update_status(self, status: DataQualityStatus) -> List[HealthAlert]:
        """Update status."""
        old_status = self.status
        self.status = status
        alerts = []
        if status == DataQualityStatus.STALE and old_status != DataQualityStatus.STALE:
            alerts.append(HealthAlert(
                alert_id=f"status_stale_{self.symbol}_{self.event_type.value}",
                level=HealthAlertLevel.WARNING,
                message=f"Data status changed to stale",
                source=f"{self.symbol}:{self.event_type.value}",
            ))
        elif status == DataQualityStatus.HEALTHY and old_status == DataQualityStatus.STALE:
            alerts.append(HealthAlert(
                alert_id=f"status_healthy_{self.symbol}_{self.event_type.value}",
                level=HealthAlertLevel.INFO,
                message=f"Data status recovered to healthy",
                source=f"{self.symbol}:{self.event_type.value}",
            ))
        elif status == DataQualityStatus.DEGRADED and old_status != DataQualityStatus.DEGRADED:
            alerts.append(HealthAlert(
                alert_id=f"status_degraded_{self.symbol}_{self.event_type.value}",
                level=HealthAlertLevel.WARNING,
                message=f"Data status changed to degraded",
                source=f"{self.symbol}:{self.event_type.value}",
            ))
        self.alerts.append(alerts[0] if alerts else HealthAlert(alert_id="", level="INFO", message=""))
        return alerts

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "event_type": self.event_type.value,
            "status": self.status.value,
            "last_event_ts": self.last_event_ts,
            "last_event_age_ms": self.last_event_age_ms,
            "event_rate_per_sec": self.event_rate_per_sec,
            "error_count": self.error_count,
            "reconnect_count": self.reconnect_count,
            "success_count": self.success_count,
            "alerts": [a.to_dict() for a in self.alerts],
            "metadata": self.metadata,
        }


class MarketDataHealth:
    """Monitors overall market data health."""

    def __init__(self, stale_threshold_ms: int = 10000, critical_age_ms: int = 30000):
        self.stale_threshold_ms = stale_threshold_ms
        self.critical_age_ms = critical_age_ms
        self._streams: Dict[str, StreamHealth] = {}
        self._alert_callbacks: List[Callable[[HealthAlert], None]] = []

    def get_or_create_stream(self, symbol: str, event_type: DataType) -> StreamHealth:
        key = f"{symbol}:{event_type.value}"
        if key not in self._streams:
            self._streams[key] = StreamHealth(symbol=symbol, event_type=event_type)
        return self._streams[key]

    def add_alert_callback(self, callback: Callable[[HealthAlert], None]) -> None:
        self._alert_callbacks.append(callback)

    def process_event(self, normalized_event: Any) -> List[HealthAlert]:
        """Process a normalized event and update health."""
        if isinstance(normalized_event, dict):
            key = f"{normalized_event.get('symbol', '')}:{normalized_event.get('event_type', '')}"
        else:
            key = "unknown"

        stream = self.get_or_create_stream(
            normalized_event.symbol if hasattr(normalized_event, 'symbol') else key.split(":")[0],
            DataType[normalized_event.event_type.value] if hasattr(normalized_event, 'event_type') else DataType.EXCHANGE_STATUS
        )

        alerts = stream.record_event(normalized_event.timestamp_ms if hasattr(normalized_event, 'timestamp_ms') else int(time.time() * 1000))

        for callback in self._alert_callbacks:
            try:
                callback(alerts[0] if alerts else HealthAlert(alert_id="", level="INFO", message=""))
            except Exception:
                pass

        return alerts

    def alert(self, level: HealthAlertLevel, message: str, source: str,
              details: Dict[str, Any] = None) -> HealthAlert:
        """Create a manual alert."""
        alert = HealthAlert(
            alert_id=f"manual_{int(time.time() * 1000)}",
            level=level,
            message=message,
            source=source,
            details=details or {},
        )
        self._broadcast_alert(alert)
        return alert

    def _broadcast_alert(self, alert: HealthAlert) -> None:
        for callback in self._alert_callbacks:
            try:
                callback(alert)
            except Exception:
                pass

    def get_stream_status(self, symbol: str, event_type: DataType) -> Dict[str, Any]:
        """Get stream status."""
        key = f"{symbol}:{event_type.value}"
        stream = self._streams.get(key)
        if stream:
            return stream.to_dict()
        return {"symbol": symbol, "event_type": event_type.value, "status": "UNKNOWN"}

    def get_all_streams(self) -> Dict[str, Dict[str, Any]]:
        """Get all stream statuses."""
        return {k: v.to_dict() for k, v in self._streams.items()}

    def get_summary(self) -> Dict[str, Any]:
        """Get overall summary."""
        total = len(self._streams)
        healthy = sum(1 for s in self._streams.values() if s.is_healthy)
        degraded = sum(1 for s in self._streams.values() if s.is_degraded)
        critical = sum(1 for s in self._streams.values() if s.is_critical)
        return {
            "total_streams": total,
            "healthy": healthy,
            "degraded": degraded,
            "critical": critical,
            "streams_by_status": {
                "HEALTHY": healthy,
                "DEGRADED": degraded,
                "DISCONNECTED": critical,
            },
        }

    def reset(self, symbol: str = None, event_type: DataType = None) -> None:
        """Reset health state."""
        if symbol and event_type:
            key = f"{symbol}:{event_type.value}"
            self._streams.pop(key, None)
        else:
            self._streams.clear()
