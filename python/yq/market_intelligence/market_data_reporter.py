"""Market data reporter for Phase 11 market intelligence.

Generates reports on data collection progress, quality, coverage,
and system health. Produces daily research summaries.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import DataType, ExchangeName


@dataclass
class CollectionReport:
    """Report on data collection."""
    report_id: str
    generated_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    symbols: List[str] = field(default_factory=list)
    exchanges: List[str] = field(default_factory=list)
    data_types: List[str] = field(default_factory=list)
    total_events: int = 0
    total_rows: int = 0
    total_partitions: int = 0
    coverage_pct: float = 0.0
    quality_score: float = 0.0
    gaps_detected: int = 0
    errors: int = 0
    duration_ms: int = 0
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "report_id": self.report_id,
            "generated_ms": self.generated_ms,
            "symbols": self.symbols,
            "exchanges": self.exchanges,
            "data_types": self.data_types,
            "total_events": self.total_events,
            "total_rows": self.total_rows,
            "total_partitions": self.total_partitions,
            "coverage_pct": self.coverage_pct,
            "quality_score": self.quality_score,
            "gaps_detected": self.gaps_detected,
            "errors": self.errors,
            "duration_ms": self.duration_ms,
            "details": self.details,
        }


class MarketDataReporter:
    """Generates market data reports."""

    def __init__(self, supervisor=None):
        self.supervisor = supervisor

    def generate_collection_report(self, report_id: str = None,
                                   symbols: List[str] = None,
                                   data_types: List[DataType] = None) -> CollectionReport:
        """Generate a collection report."""
        report_id = report_id or f"report_{int(time.time())}"
        
        symbols = symbols or []
        data_types = data_types or []
        
        total_events = 0
        total_rows = 0
        total_partitions = 0
        gaps_detected = 0
        errors = 0
        
        if self.supervisor:
            storage_summary = self.supervisor.get_storage_summary()
            total_rows = storage_summary.get("total_rows", 0)
            total_partitions = storage_summary.get("total_partitions", 0)
            
            health_summary = self.supervisor.run_health_check()
            errors = health_summary.get("critical", 0) + health_summary.get("degraded", 0)
            
            catalog_summary = self.supervisor.get_catalog_summary()
            total_events = catalog_summary.get("total_rows", 0)
        
        return CollectionReport(
            report_id=report_id,
            symbols=symbols,
            data_types=[dt.value for dt in data_types] if data_types else [],
            total_events=total_events,
            total_rows=total_rows,
            total_partitions=total_partitions,
            coverage_pct=0.0,
            quality_score=0.0,
            gaps_detected=gaps_detected,
            errors=errors,
            duration_ms=0,
        )

    def generate_quality_report(self, symbol: str = None) -> Dict[str, Any]:
        """Generate a data quality report."""
        if not self.supervisor:
            return {"error": "No supervisor attached"}
        
        summary = self.supervisor.data_quality_monitor.get_summary(symbol)
        return {
            "symbol": symbol or "all",
            "streams": summary,
            "timestamp": int(time.time() * 1000),
        }

    def generate_health_report(self) -> Dict[str, Any]:
        """Generate a health report."""
        if not self.supervisor:
            return {"error": "No supervisor attached"}
        
        return {
            "health_summary": self.supervisor.run_health_check(),
            "timestamp": int(time.time() * 1000),
        }

    def generate_coverage_report(self, symbol: str, data_type: DataType) -> Dict[str, Any]:
        """Generate a coverage report for a symbol/data_type."""
        if not self.supervisor:
            return {"error": "No supervisor attached"}
        
        coverage = self.supervisor.market_data_catalog.get_coverage(symbol, data_type)
        return {
            "symbol": symbol,
            "data_type": data_type.value,
            "coverage": coverage,
            "timestamp": int(time.time() * 1000),
        }

    def generate_daily_summary(self, date: str = None) -> Dict[str, Any]:
        """Generate a daily research summary."""
        date = date or time.strftime("%Y-%m-%d")
        return {
            "date": date,
            "summary": "Daily market data collection summary",
            "timestamp": int(time.time() * 1000),
        }

    def format_report_text(self, report: CollectionReport) -> str:
        """Format a report as text."""
        lines = [
            f"=== Market Data Collection Report ===",
            f"Report ID: {report.report_id}",
            f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(report.generated_ms / 1000))}",
            f"",
            f"Symbols: {', '.join(report.symbols)}",
            f"Data Types: {', '.join(report.data_types)}",
            f"Total Events: {report.total_events}",
            f"Total Rows: {report.total_rows}",
            f"Total Partitions: {report.total_partitions}",
            f"Coverage: {report.coverage_pct:.2f}%",
            f"Quality Score: {report.quality_score:.2f}",
            f"Gaps Detected: {report.gaps_detected}",
            f"Errors: {report.errors}",
            f"Duration: {report.duration_ms}ms",
        ]
        return "\n".join(lines)
