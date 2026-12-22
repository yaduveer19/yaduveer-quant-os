"""Research Reporter — Generates research reports."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core import now_ms

RESEARCH_REPORTER_VERSION = "research_reporter_v1"
REPORTS_DIR = Path("data/reports")

@dataclass
class ResearchReport:
    report_id: str
    report_type: str  # experiment_summary | strategy_performance | capital_scenario | risk_analysis
    title: str
    content: str
    metadata: dict = field(default_factory=dict)
    created_at_ms: int = field(default_factory=now_ms)

    def to_dict(self):
        return {"report_id": self.report_id, "report_type": self.report_type, "title": self.title,
                "content": self.content, "metadata": self.metadata, "created_at_ms": self.created_at_ms}

class ResearchReporter:
    def __init__(self, version=RESEARCH_REPORTER_VERSION):
        self.version = version
        self.reports: List[ResearchReport] = []
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    def generate_experiment_summary(self, experiments, title="Experiment Summary"):
        total = len(experiments)
        successful = sum(1 for e in experiments if e.get("ok"))
        rejected = sum(1 for e in experiments if e.get("status") == "rejected")
        promoted = sum(1 for e in experiments if e.get("status") in ("research_validated", "oos_validated", "paper_candidate"))
        content = f"# {title}\n\nOverview\n- Total experiments: {total}\n- Successful: {successful}\n- Rejected: {rejected}\n- Promoted: {promoted}\n\nResults\n"
        for exp in experiments:
            status = exp.get("status", "unknown")
            content += f"- {exp.get('experiment_id', 'N/A')}: {status}\n"
        report = ResearchReport(report_id=f"report-{len(self.reports)+1}",
                               report_type="experiment_summary", title=title, content=content,
                               metadata={"total": total, "successful": successful, "rejected": rejected, "promoted": promoted})
        self.reports.append(report)
        return report

    def get_all_reports(self):
        return self.reports

__all__ = ["ResearchReporter", "ResearchReport", "RESEARCH_REPORTER_VERSION"]