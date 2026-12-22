"""YADUVEER QUANT OS Autopilot Supervisor Package.

Coordinates market data collection, data validation, research scheduling,
experiment execution, strategy lifecycle, paper trading, risk monitoring,
failure recovery, persistent memory, and reporting.
"""
from __future__ import annotations

from enum import Enum


class OperatingMode(str, Enum):
    """Operating modes for the autopilot."""
    OBSERVE = "OBSERVE"
    COLLECT_DATA = "COLLECT_DATA"
    RESEARCH = "RESEARCH"
    BACKTEST = "BACKTEST"
    VALIDATE = "VALIDATE"
    PAPER_TRADE = "PAPER_TRADE"
    SUSPENDED = "SUSPENDED"
    SAFE_SHUTDOWN = "SAFE_SHUTDOWN"


from .autopilot_supervisor import AutopilotSupervisor, AutopilotConfig, AutopilotState, AuditRecord

__all__ = ["OperatingMode", "AutopilotSupervisor", "AutopilotConfig", "AutopilotState", "AuditRecord"]
