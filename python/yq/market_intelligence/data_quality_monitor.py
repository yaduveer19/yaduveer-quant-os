"""Data quality monitor for Phase 11 market intelligence.

Monitors data quality across all market data streams. Detects staleness,
missing events, duplicates, sequence gaps, and schema violations.
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import DataQualityStatus, DataType


@dataclass
class QualityCheckResult:
    """Result of a quality check."""
    check_name: str
    passed: bool
    value: Any = None
    threshold: Any = None
    message: str = ""
    timestamp_ms: int = field(default_factory=lambda: int(time.time() * 1000))


class DataQualityMonitor:
    """Monitors data quality for market data streams."""

    def __init__(self, staleness_threshold_ms: int = 5000,
                 max_gap_count: int = 10,
                 max_duplicate_count: int = 5):
        self.staleness_threshold_ms = staleness_threshold_ms
        self.max_gap_count = max_gap_count
        self.max_duplicate_count = max_duplicate_count
        self._last_event_ts: Dict[str, int] = {}
        self._event_counts: Dict[str, int] = {}
        self._gap_counts: Dict[str, int] = {}
        self._duplicate_counts: Dict[str, int] = {}
        self._seen_ids: Dict[str, set] = {}
        self._quality_history: Dict[str, deque] = {}
        self._max_history = 100

    def record_event(self, symbol: str, event_type: DataType,
                     timestamp_ms: int, event_id: Optional[str] = None) -> List[QualityCheckResult]:
        """Record an event and run quality checks."""
        key = f"{symbol}:{event_type.value}"
        results = []

        # Staleness check
        now = int(time.time() * 1000)
        if key in self._last_event_ts:
            gap = timestamp_ms - self._last_event_ts[key]
            if gap > self.staleness_threshold_ms:
                results.append(QualityCheckResult(
                    check_name="staleness",
                    passed=False,
                    value=gap,
                    threshold=self.staleness_threshold_ms,
                    message=f"Stale data: {gap}ms since last event",
                ))
            else:
                results.append(QualityCheckResult(
                    check_name="staleness",
                    passed=True,
                    value=gap,
                    threshold=self.staleness_threshold_ms,
                ))
        else:
            results.append(QualityCheckResult(
                check_name="staleness",
                passed=True,
                message="First event",
            ))

        # Duplicate check
        if event_id is not None:
            seen = self._seen_ids.setdefault(key, set())
            if event_id in seen:
                self._duplicate_counts[key] = self._duplicate_counts.get(key, 0) + 1
                results.append(QualityCheckResult(
                    check_name="duplicate",
                    passed=False,
                    value=self._duplicate_counts[key],
                    threshold=self.max_duplicate_count,
                    message=f"Duplicate event: {event_id}",
                ))
            else:
                seen.add(event_id)
                results.append(QualityCheckResult(
                    check_name="duplicate",
                    passed=True,
                ))

        # Gap detection (timestamp-based)
        if key in self._last_event_ts:
            time_gap = timestamp_ms - self._last_event_ts[key]
            if time_gap > self.staleness_threshold_ms * 2:
                self._gap_counts[key] = self._gap_counts.get(key, 0) + 1
                results.append(QualityCheckResult(
                    check_name="gap",
                    passed=False,
                    value=time_gap,
                    threshold=self.staleness_threshold_ms * 2,
                    message=f"Time gap detected: {time_gap}ms",
                ))
            else:
                results.append(QualityCheckResult(
                    check_name="gap",
                    passed=True,
                    value=time_gap,
                ))

        self._last_event_ts[key] = timestamp_ms
        self._event_counts[key] = self._event_counts.get(key, 0) + 1

        # Store in history
        history = self._quality_history.setdefault(key, deque(maxlen=self._max_history))
        history.append({
            "timestamp_ms": timestamp_ms,
            "results": [r.to_dict() if hasattr(r, 'to_dict') else {"check": r.check_name, "passed": r.passed} for r in results],
        })

        return results

    def get_quality_status(self, symbol: str, event_type: DataType) -> DataQualityStatus:
        """Get overall quality status for a stream."""
        key = f"{symbol}:{event_type.value}"
        gap_count = self._gap_counts.get(key, 0)
        dup_count = self._duplicate_counts.get(key, 0)

        if gap_count > self.max_gap_count:
            return DataQualityStatus.DEGRADED
        if dup_count > self.max_duplicate_count:
            return DataQualityStatus.DEGRADED

        last_ts = self._last_event_ts.get(key)
        if last_ts is not None:
            staleness = int(time.time() * 1000) - last_ts
            if staleness > self.staleness_threshold_ms * 3:
                return DataQualityStatus.STALE
            if staleness > self.staleness_threshold_ms:
                return DataQualityStatus.DEGRADED

        if key not in self._last_event_ts:
            return DataQualityStatus.MISSING

        return DataQualityStatus.HEALTHY

    def get_summary(self, symbol: str = None) -> Dict[str, Any]:
        """Get quality summary."""
        if symbol:
            keys = [k for k in self._last_event_ts if k.startswith(f"{symbol}:")]
        else:
            keys = list(self._last_event_ts.keys())

        summary = {}
        for key in keys:
            parts = key.split(":", 1)
            sym = parts[0]
            et = parts[1] if len(parts) > 1 else ""
            summary[key] = {
                "event_count": self._event_counts.get(key, 0),
                "gap_count": self._gap_counts.get(key, 0),
                "duplicate_count": self._duplicate_counts.get(key, 0),
                "last_event_ts": self._last_event_ts.get(key),
                "quality_status": self.get_quality_status(sym, DataType(et)).value if et else "UNKNOWN",
            }
        return summary

    def reset(self, symbol: str = None, event_type: DataType = None) -> None:
        """Reset monitoring state."""
        if symbol and event_type:
            key = f"{symbol}:{event_type.value}"
            self._last_event_ts.pop(key, None)
            self._event_counts.pop(key, None)
            self._gap_counts.pop(key, None)
            self._duplicate_counts.pop(key, None)
            self._seen_ids.pop(key, None)
            self._quality_history.pop(key, None)
        elif symbol:
            keys = [k for k in list(self._last_event_ts.keys()) if k.startswith(f"{symbol}:")]
            for key in keys:
                self._last_event_ts.pop(key, None)
                self._event_counts.pop(key, None)
                self._gap_counts.pop(key, None)
                self._duplicate_counts.pop(key, None)
                self._seen_ids.pop(key, None)
                self._quality_history.pop(key, None)
        else:
            self._last_event_ts.clear()
            self._event_counts.clear()
            self._gap_counts.clear()
            self._duplicate_counts.clear()
            self._seen_ids.clear()
            self._quality_history.clear()


# Add to_dict to QualityCheckResult
QualityCheckResult.to_dict = lambda self: {
    "check_name": self.check_name,
    "passed": self.passed,
    "value": self.value,
    "threshold": self.threshold,
    "message": self.message,
    "timestamp_ms": self.timestamp_ms,
}
