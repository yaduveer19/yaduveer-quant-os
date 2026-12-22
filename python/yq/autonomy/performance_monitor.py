"""Performance Monitor for YADUVEER QUANT OS."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple



class MetricCategory(Enum):
    """Categories of metrics."""
    CPU = "cpu"
    MEMORY = "memory"
    DISK = "disk"
    LATENCY = "latency"
    THROUGHPUT = "throughput"
    ERROR_RATE = "error_rate"


@dataclass
class PerformanceBenchmark:
    """A performance benchmark."""
    benchmark_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    name: str = ""
    category: MetricCategory = MetricCategory.CPU
    value: float = 0.0
    unit: str = ""
    threshold: float = 0.0
    timestamp: float = field(default_factory=time.time)


@dataclass
class RegressionResult:
    """Result of a regression check."""
    result_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    metric_name: str = ""
    current_value: float = 0.0
    baseline_value: float = 0.0
    regression_detected: bool = False
    severity: str = "low"
    timestamp: float = field(default_factory=time.time)


class PerformanceMonitor:
    """Monitors system performance and detects regressions."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.benchmarks: Dict[str, PerformanceBenchmark] = {}
        self.baseline: Dict[str, float] = {}
        self.regression_results: List[RegressionResult] = []
        self.audit_trail: List[Dict[str, Any]] = []

    def record_benchmark(self, name: str, category: MetricCategory,
                         value: float, unit: str = "", threshold: float = 0.0) -> PerformanceBenchmark:
        """Record a performance benchmark."""
        benchmark = PerformanceBenchmark(
            name=name,
            category=category,
            value=value,
            unit=unit,
            threshold=threshold,
        )
        self.benchmarks[name] = benchmark
        self._log_audit("record_benchmark", {"name": name, "value": value})
        return benchmark

    def set_baseline(self, metric_name: str, value: float) -> None:
        """Set a baseline value for a metric."""
        self.baseline[metric_name] = value
        self._log_audit("set_baseline", {"metric_name": metric_name, "value": value})

    def check_regression(self, metric_name: str, current_value: float) -> RegressionResult:
        """Check if a metric has regressed compared to baseline."""
        baseline = self.baseline.get(metric_name, 0.0)
        regression = current_value > baseline * 1.1 if baseline > 0 else False

        result = RegressionResult(
            metric_name=metric_name,
            current_value=current_value,
            baseline_value=baseline,
            regression_detected=regression,
            severity="high" if regression else "low",
        )
        self.regression_results.append(result)
        self._log_audit("check_regression", {"metric_name": metric_name, "regression": regression})
        return result

    def get_regressions(self) -> List[RegressionResult]:
        """Get all detected regressions."""
        return [r for r in self.regression_results if r.regression_detected]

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