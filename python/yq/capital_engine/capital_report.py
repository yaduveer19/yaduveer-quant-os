"""Capital Report — Generates capital optimization reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

CAPITAL_REPORT_VERSION = "capital_report_v1"

@dataclass
class CapitalReport:
    report_id: str
    title: str
    content: str
    metadata: dict = field(default_factory=dict)
    created_at_ms: int = field(default_factory=now_ms)

    def to_dict(self):
        return {"report_id": self.report_id, "title": self.title, "content": self.content,
                "metadata": self.metadata, "created_at_ms": self.created_at_ms}

class CapitalReportGenerator:
    def __init__(self, version=CAPITAL_REPORT_VERSION):
        self.version = version
        self.reports: List[CapitalReport] = []

    def generate_scenario_report(self, scenarios, title="Capital Scenario Report"):
        content = f"# {title}\n\n"
        for scenario in scenarios:
            content += f"## {scenario.get('name', 'Unknown')}\n"
            content += f"- Starting Capital: ${scenario.get('starting_capital', 0):,.2f}\n"
            content += f"- Target Capital: ${scenario.get('target_capital', 0):,.2f}\n"
            content += f"- Required Growth: {scenario.get('required_growth', 0):.4%}\n"
            content += f"- Probability of Success: {scenario.get('probability', 0):.2%}\n"
            content += f"- Risk of Ruin: {scenario.get('risk_of_ruin', 0):.4f}\n\n"
        report = CapitalReport(report_id=f"cap-report-{len(self.reports)+1}", title=title,
                             content=content, metadata={"num_scenarios": len(scenarios)})
        self.reports.append(report)
        return report

    def generate_monte_carlo_report(self, mc_result, title="Monte Carlo Growth Report"):
        content = f"# {title}\n\n"
        content += f"- Simulations: {mc_result.get('n_simulations', 0)}\n"
        content += f"- Periods: {mc_result.get('n_periods', 0)}\n"
        content += f"- Mean Final: ${mc_result.get('mean_final', 0):,.2f}\n"
        content += f"- Median Final: ${mc_result.get('median_final', 0):,.2f}\n"
        content += f"- 5th Percentile: ${mc_result.get('p05_final', 0):,.2f}\n"
        content += f"- 95th Percentile: ${mc_result.get('p95_final', 0):,.2f}\n"
        content += f"- Probability of Target: {mc_result.get('p_target', 0):.2%}\n"
        content += f"- Probability of Ruin: {mc_result.get('p_ruin', 0):.4f}\n"
        content += f"- Mean Max Drawdown: {mc_result.get('mean_max_drawdown', 0):.2%}\n"
        report = CapitalReport(report_id=f"cap-report-{len(self.reports)+1}", title=title,
                             content=content, metadata=mc_result)
        self.reports.append(report)
        return report

    def generate_capital_math_report(self, starting_capital, target_capital, n_periods,
                                    title="Capital Mathematics Report"):
        multiple = target_capital / starting_capital
        required_return = multiple ** (1.0 / n_periods) - 1.0
        content = f"# {title}\n\n## Objective\n"
        content += f"- Starting Capital: ${starting_capital:,.2f}\n"
        content += f"- Target Capital: ${target_capital:,.2f}\n"
        content += f"- Multiple: {multiple:.2f}x\n"
        content += f"- Periods: {n_periods}\n"
        content += f"- Required Return per Period: {required_return:.4%}\n"
        content += f"- Required Daily Growth: {required_return:.4%}\n"
        content += f"- Required Weekly Growth: {(1+required_return)**5 - 1:.4%}\n"
        content += f"- Required Monthly Growth: {(1+required_return)**21 - 1:.4%}\n"
        report = CapitalReport(report_id=f"cap-report-{len(self.reports)+1}", title=title,
                             content=content, metadata={"starting_capital": starting_capital,
                             "target_capital": target_capital, "n_periods": n_periods,
                             "required_return": required_return})
        self.reports.append(report)
        return report

    def get_all_reports(self):
        return self.reports

__all__ = ["CapitalReportGenerator", "CapitalReport", "CAPITAL_REPORT_VERSION"]