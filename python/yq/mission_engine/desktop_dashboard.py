
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

LIVE_AUTHORIZED = "UNREACHABLE"

MISSION_STATES = ["ACTIVE", "PAUSED", "COMPLETED", "EXPIRED", "BLOCKED", "SIMULATION_ONLY", "NO_VALIDATED_POSITIVE_EDGE"]

MODES = ["RESEARCH", "BACKTEST", "PAPER", "PAUSED"]


@dataclass
class MissionOverview:
    mission_id: str
    status: str
    starting_capital_inr: float
    starting_capital_usd: float
    current_virtual_capital_usd: float
    target_capital_usd: float
    intermediate_milestone_usd: Optional[float] = None
    progress_percentage: float = 0.0
    elapsed_days: int = 0
    remaining_days: int = 10
    max_drawdown_pct: float = 0.0
    current_risk_level: str = "UNKNOWN"
    ruin_probability: Optional[float] = None
    target_probability: Optional[float] = None
    data_quality: str = "SIMULATION_ONLY"
    strategy_validation: str = "NO_VALIDATED_POSITIVE_EDGE"
    operating_mode: str = MODES[2]
    last_update_ms: float = field(default_factory=lambda: 0.0)
    timestamp_ms: float = field(default_factory=lambda: time.time() * 1000)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mission_id": self.mission_id,
            "status": self.status,
            "starting_capital_inr": self.starting_capital_inr,
            "starting_capital_usd": self.starting_capital_usd,
            "current_virtual_capital_usd": self.current_virtual_capital_usd,
            "target_capital_usd": self.target_capital_usd,
            "intermediate_milestone_usd": self.intermediate_milestone_usd,
            "progress_percentage": self.progress_percentage,
            "elapsed_days": self.elapsed_days,
            "remaining_days": self.remaining_days,
            "max_drawdown_pct": self.max_drawdown_pct,
            "current_risk_level": self.current_risk_level,
            "ruin_probability": self.ruin_probability,
            "target_probability": self.target_probability,
            "data_quality": self.data_quality,
            "strategy_validation": self.strategy_validation,
            "operating_mode": self.operating_mode,
            "live_authorized": LIVE_AUTHORIZED,
        }

@dataclass
class TripleMissionDashboard:
    mission_a: MissionOverview
    mission_b: MissionOverview
    mission_c: MissionOverview
    inr_usd_rate: float
    inr_usd_timestamp_ms: float
    generation_ms: float = field(default_factory=lambda: time.time() * 1000)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "missions": {
                "MISSION_A": self.mission_a.to_dict(),
                "MISSION_B": self.mission_b.to_dict(),
                "MISSION_C": self.mission_c.to_dict(),
            },
            "inr_usd_rate": self.inr_usd_rate,
            "inr_usd_timestamp_ms": self.inr_usd_timestamp_ms,
            "live_authorized": LIVE_AUTHORIZED,
            "generated_at": "",
        }

    @classmethod
    def from_managers(cls, mission_mgr, fx_converter, paper_trader, quant_engine):
        now = time.time() * 1000
        missions_data = {}
        for mid, mission_obj in [("MISSION_A", mission_mgr.mission_a),
                                 ("MISSION_B", mission_mgr.mission_b),
                                 ("MISSION_C", mission_mgr.mission_c)]:
            starting_inr = getattr(mission_obj, "starting_capital_inr", 1000.0)
            starting_usd = starting_inr / 83.0
            target_usd = 5000.0 if mid == "MISSION_A" else 10000.0 if mid == "MISSION_B" else 1000000.0
            current_usd = starting_usd
            prog = min(100.0, max(0.0, (current_usd / target_usd) * 100.0)) if target_usd > 0 else 0.0
            intermediate_usd = 5000.0 if mid == "MISSION_B" else None
            max_dd = 0.0
            missions_data[mid] = {
                "mission_id": mid,
                "starting_capital_inr": starting_inr,
                "starting_capital_usd": starting_usd,
                "current_virtual_capital_usd": current_usd,
                "target_capital_usd": target_usd,
                "intermediate_milestone_usd": intermediate_usd,
                "progress_percentage": prog,
                "max_drawdown_pct": max_dd,
            }
        # Inr/USD rate from FX converter
        if fx_converter:
            conv_result = fx_converter.convert_inr_to_usd(1000.0)
            rate = conv_result.get('rate', 83.0) if conv_result.get('status') == 'OK' else 83.0
        else:
            rate = 83.0
        return cls(
            mission_a=MissionOverview(
                mission_id="MISSION_A", status="ACTIVE",
                starting_capital_inr=missions_data["MISSION_A"]["starting_capital_inr"],
                starting_capital_usd=missions_data["MISSION_A"]["starting_capital_usd"],
                current_virtual_capital_usd=missions_data["MISSION_A"]["current_virtual_capital_usd"],
                target_capital_usd=missions_data["MISSION_A"]["target_capital_usd"],
            ),
            mission_b=MissionOverview(
                mission_id="MISSION_B", status="ACTIVE",
                starting_capital_inr=missions_data["MISSION_B"]["starting_capital_inr"],
                starting_capital_usd=missions_data["MISSION_B"]["starting_capital_usd"],
                current_virtual_capital_usd=missions_data["MISSION_B"]["current_virtual_capital_usd"],
                target_capital_usd=missions_data["MISSION_B"]["target_capital_usd"],
                intermediate_milestone_usd=missions_data["MISSION_B"]["intermediate_milestone_usd"],
            ),
            mission_c=MissionOverview(
                mission_id="MISSION_C", status="ACTIVE",
                starting_capital_inr=missions_data["MISSION_C"]["starting_capital_inr"],
                starting_capital_usd=missions_data["MISSION_C"]["starting_capital_usd"],
                current_virtual_capital_usd=missions_data["MISSION_C"]["current_virtual_capital_usd"],
                target_capital_usd=missions_data["MISSION_C"]["target_capital_usd"],
            ),
            inr_usd_rate=rate,
            inr_usd_timestamp_ms=now,
        )

    def get_warnings(self) -> List[str]:
        warnings = []
        for mid in ["MISSION_A", "MISSION_B", "MISSION_C"]:
            m = getattr(self, "mission_" + mid, None)
            if m and getattr(m, "progress_percentage", 0) > 80 and getattr(m, "status", "") == "ACTIVE":
                warnings.append(f"{mid}: Progress >80% but no validated positive edge")
        if self.inr_usd_rate <= 0:
            warnings.append("FX rate unavailable or invalid")
        return warnings

    @property
    def missions(self) -> Dict[str, MissionOverview]:
        return {"MISSION_A": self.mission_a, "MISSION_B": self.mission_b, "MISSION_C": self.mission_c}

def build_dashboard_json(mission_mgr, fx_converter, paper_trader, quant_engine):
    dashboard = TripleMissionDashboard.from_managers(mission_mgr, fx_converter, paper_trader, quant_engine)
    return json.dumps(dashboard.to_dict(), indent=2, default=str)

def generate_dashboard_html_block(dashboard_json):
    return '<div id="phase12-dashboard" data-dashboard="' + dashboard_json + '"></div>'

LIVE_AUTHORIZED = "UNREACHABLE"
