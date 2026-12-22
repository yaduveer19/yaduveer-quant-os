"""Data gap detector for Phase 11 market intelligence.

Detects gaps in time series market data by analyzing timestamp sequences.
Supports trade data, BBO, order book, and other event types.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import DataType


@dataclass
class Gap:
    """A detected data gap."""
    symbol: str
    event_type: DataType
    start_ts: int
    end_ts: int
    duration_ms: int
    expected_events: int = 0
    actual_events: int = 0
    gap_type: str = "time_gap"  # time_gap, sequence_gap, missing_data

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "event_type": self.event_type.value,
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "duration_ms": self.duration_ms,
            "expected_events": self.expected_events,
            "actual_events": self.actual_events,
            "gap_type": self.gap_type,
        }


class DataGapDetector:
    """Detects gaps in market data time series."""

    def __init__(self, max_gap_ms: int = 1000, expected_interval_ms: int = 100):
        self.max_gap_ms = max_gap_ms
        self.expected_interval_ms = expected_interval_ms

    def detect_time_gaps(self, timestamps: List[int], symbol: str,
                         event_type: DataType) -> List[Gap]:
        """Detect time gaps in a list of timestamps."""
        gaps = []
        if len(timestamps) < 2:
            return gaps

        sorted_ts = sorted(timestamps)
        for i in range(1, len(sorted_ts)):
            gap = sorted_ts[i] - sorted_ts[i - 1]
            if gap > self.max_gap_ms:
                expected = gap // self.expected_interval_ms
                gaps.append(Gap(
                    symbol=symbol,
                    event_type=event_type,
                    start_ts=sorted_ts[i - 1],
                    end_ts=sorted_ts[i],
                    duration_ms=gap,
                    expected_events=max(1, expected),
                    actual_events=0,
                    gap_type="time_gap",
                ))
        return gaps

    def detect_sequence_gaps(self, sequence_ids: List[int], symbol: str,
                            event_type: DataType,
                            timestamps: Optional[List[int]] = None) -> List[Gap]:
        """Detect sequence ID gaps."""
        gaps = []
        if len(sequence_ids) < 2:
            return gaps

        sorted_pairs = sorted(zip(sequence_ids, timestamps or [0] * len(sequence_ids)))
        for i in range(1, len(sorted_pairs)):
            seq_gap = sorted_pairs[i][0] - sorted_pairs[i - 1][0]
            if seq_gap > 1:
                ts_start = sorted_pairs[i - 1][1] if timestamps else 0
                ts_end = sorted_pairs[i][1] if timestamps else 0
                gaps.append(Gap(
                    symbol=symbol,
                    event_type=event_type,
                    start_ts=ts_start,
                    end_ts=ts_end,
                    duration_ms=ts_end - ts_start if ts_end > ts_start else 0,
                    expected_events=seq_gap - 1,
                    actual_events=0,
                    gap_type="sequence_gap",
                ))
        return gaps

    def detect_missing_intervals(self, start_ts: int, end_ts: int,
                                 timestamps: List[int], symbol: str,
                                 event_type: DataType,
                                 interval_ms: int = None) -> List[Gap]:
        """Detect missing intervals in an expected time range."""
        interval = interval_ms or self.expected_interval_ms
        gaps = []
        if not timestamps:
            gaps.append(Gap(
                symbol=symbol,
                event_type=event_type,
                start_ts=start_ts,
                end_ts=end_ts,
                duration_ms=end_ts - start_ts,
                expected_events=(end_ts - start_ts) // interval,
                actual_events=0,
                gap_type="missing_data",
            ))
            return gaps

        sorted_ts = sorted(timestamps)
        # Check start gap
        if sorted_ts[0] - start_ts > interval:
            gaps.append(Gap(
                symbol=symbol,
                event_type=event_type,
                start_ts=start_ts,
                end_ts=sorted_ts[0],
                duration_ms=sorted_ts[0] - start_ts,
                expected_events=(sorted_ts[0] - start_ts) // interval,
                actual_events=0,
                gap_type="missing_data",
            ))

        # Check middle gaps
        for i in range(1, len(sorted_ts)):
            gap = sorted_ts[i] - sorted_ts[i - 1]
            if gap > interval * 2:
                gaps.append(Gap(
                    symbol=symbol,
                    event_type=event_type,
                    start_ts=sorted_ts[i - 1],
                    end_ts=sorted_ts[i],
                    duration_ms=gap,
                    expected_events=gap // interval,
                    actual_events=0,
                    gap_type="missing_data",
                ))

        # Check end gap
        if end_ts - sorted_ts[-1] > interval:
            gaps.append(Gap(
                symbol=symbol,
                event_type=event_type,
                start_ts=sorted_ts[-1],
                end_ts=end_ts,
                duration_ms=end_ts - sorted_ts[-1],
                expected_events=(end_ts - sorted_ts[-1]) // interval,
                actual_events=0,
                gap_type="missing_data",
            ))

        return gaps

    def get_coverage_report(self, start_ts: int, end_ts: int,
                            timestamps: List[int]) -> Dict[str, Any]:
        """Get data coverage report for a time range."""
        total_duration = end_ts - start_ts
        if total_duration <= 0:
            return {"coverage_pct": 0.0, "total_duration_ms": 0, "covered_ms": 0, "gap_count": 0}

        if not timestamps:
            return {"coverage_pct": 0.0, "total_duration_ms": total_duration, "covered_ms": 0, "gap_count": 1}

        sorted_ts = sorted(timestamps)
        covered = 0
        for i in range(1, len(sorted_ts)):
            gap = sorted_ts[i] - sorted_ts[i - 1]
            if gap <= self.max_gap_ms:
                covered += gap

        # Add small coverage for each point
        point_coverage = len(sorted_ts) * self.expected_interval_ms
        covered = min(covered + point_coverage, total_duration)

        coverage_pct = (covered / total_duration) * 100.0
        gaps = self.detect_time_gaps(timestamps, "", DataType.TRADE)

        return {
            "coverage_pct": round(coverage_pct, 2),
            "total_duration_ms": total_duration,
            "covered_ms": covered,
            "gap_count": len(gaps),
            "event_count": len(timestamps),
            "first_event_ts": sorted_ts[0],
            "last_event_ts": sorted_ts[-1],
        }
