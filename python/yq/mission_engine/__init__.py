from __future__ import annotations
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Literal

LIVE_AUTHORIZED = 'UNREACHABLE'
MissionStatus = Literal['ACTIVE','PAUSED','COMPLETED','EXPIRED','BLOCKED','SIMULATION_ONLY','NO_VALIDATED_POSITIVE_EDGE']

def now_ms() -> float:
    return time.time() * 1000.0

@dataclass
class MissionA:
    id: str = 'MISSION_A'
    status: MissionStatus = 'ACTIVE'
    starting_capital_inr: float = 1000.0
    starting_capital_usd: float = 12.048193
    target_usd: float = 5000.0
    progress_pct: float = 0.0
    elapsed_days: float = 0.0
    remaining_days: float = 10.0
    max_drawdown_pct: float = 0.0
    current_risk_level: str = 'NONE'
    ruin_probability: Optional[float] = None
    target_probability: Optional[float] = None
    mission_start_ts: float = field(default_factory=now_ms)
    last_update_ts: float = field(default_factory=now_ms)
    def to_dict(self) -> Dict[str, Any]:
        return {'id':self.id,'status':self.status,'starting_capital_inr':self.starting_capital_inr,'starting_capital_usd':self.starting_capital_usd,'target_capital_usd':self.target_usd,'progress_pct':self.progress_pct,'elapsed_days':self.elapsed_days,'remaining_days':self.remaining_days,'max_drawdown_pct':self.max_drawdown_pct,'current_risk_level':self.current_risk_level,'ruin_probability':self.ruin_probability,'target_probability':self.target_probability,'data_quality':'SIMULATION_ONLY','strategy_validation':'NO_VALIDATED_POSITIVE_EDGE'}

@dataclass
class MissionB:
    id: str = 'MISSION_B'
    status: MissionStatus = 'ACTIVE'
    starting_capital_inr: float = 1000.0
    starting_capital_usd: float = 12.048193
    intermediate_usd: float = 5000.0
    final_target_usd: float = 10000.0
    progress_to_intermediate_pct: float = 0.0
    progress_to_final_pct: float = 0.0
    intermediate_reached_timestamp: Optional[str] = None
    final_target_achievement_timestamp: Optional[str] = None
    elapsed_days: float = 0.0
    remaining_days: float = 10.0
    max_drawdown_pct: float = 0.0
    current_risk_level: str = 'NONE'
    ruin_probability: Optional[float] = None
    target_probability: Optional[float] = None
    mission_start_ts: float = field(default_factory=now_ms)
    last_update_ts: float = field(default_factory=now_ms)
    def to_dict(self) -> Dict[str, Any]:
        return {'id':self.id,'status':self.status,'starting_capital_inr':self.starting_capital_inr,'starting_capital_usd':self.starting_capital_usd,'intermediate_milestone_usd':self.intermediate_usd,'final_target_usd':self.final_target_usd,'progress_to_intermediate_pct':self.progress_to_intermediate_pct,'progress_to_final_pct':self.progress_to_final_pct,'elapsed_days':self.elapsed_days,'remaining_days':self.remaining_days,'max_drawdown_pct':self.max_drawdown_pct,'current_risk_level':self.current_risk_level,'ruin_probability':self.ruin_probability,'target_probability':self.target_probability,'data_quality':'SIMULATION_ONLY','strategy_validation':'NO_VALIDATED_POSITIVE_EDGE'}

@dataclass
class MissionC:
    id: str = 'MISSION_C'
    status: MissionStatus = 'ACTIVE'
    starting_capital_inr: float = 1000.0
    starting_capital_usd: float = 12.048193
    target_usd: float = 1000000.0
    progress_pct: float = 0.0
    elapsed_days: float = 0.0
    remaining_days: float = 10.0
    max_drawdown_pct: float = 0.0
    current_risk_level: str = 'NONE'
    ruin_probability: Optional[float] = None
    target_probability: Optional[float] = None
    mission_start_ts: float = field(default_factory=now_ms)
    last_update_ts: float = field(default_factory=now_ms)
    def to_dict(self) -> Dict[str, Any]:
        return {'id':self.id,'status':self.status,'starting_capital_inr':self.starting_capital_inr,'starting_capital_usd':self.starting_capital_usd,'target_capital_usd':self.target_usd,'progress_pct':self.progress_pct,'elapsed_days':self.elapsed_days,'remaining_days':self.remaining_days,'max_drawdown_pct':self.max_drawdown_pct,'current_risk_level':self.current_risk_level,'ruin_probability':self.ruin_probability,'target_probability':self.target_probability,'data_quality':'SIMULATION_ONLY','strategy_validation':'NO_VALIDATED_POSITIVE_EDGE'}

class TripleMissionManager:
    def __init__(self, fx_rate: float = 83.0) -> None:
        self.shared_starting_inr: float = 1000.0
        self.fx_rate: float = fx_rate
        self.mission_a: MissionA = MissionA()
        self.mission_b: MissionB = MissionB()
        self.mission_c: MissionC = MissionC()
        usd = self.shared_starting_inr / fx_rate
        self.mission_a.starting_capital_usd = usd
        self.mission_b.starting_capital_usd = usd
        self.mission_c.starting_capital_usd = usd
    def get_mission(self, mission_id: str):
        if mission_id == self.mission_a.id: return self.mission_a
        if mission_id == self.mission_b.id: return self.mission_b
        if mission_id == self.mission_c.id: return self.mission_c
        return None
    def get_all_missions(self):
        return {'MISSION_A':self.mission_a,'MISSION_B':self.mission_b,'MISSION_C':self.mission_c}
    def pause_mission(self, mission_id: str):
        m = self.get_mission(mission_id)
        if m is None: return {'ok':False,'error':'Unknown mission: '+mission_id}
        m.status = 'PAUSED'
        m.last_update_ts = now_ms()
        return {'ok':True,'mission':m.id,'status':'PAUSED'}
    def resume_mission(self, mission_id: str):
        m = self.get_mission(mission_id)
        if m is None: return {'ok':False,'error':'Unknown mission: '+mission_id}
        m.status = 'ACTIVE'
        m.last_update_ts = now_ms()
        return {'ok':True,'mission':m.id,'status':'ACTIVE'}
    def complete_mission(self, mission_id: str):
        m = self.get_mission(mission_id)
        if m is None: return {'ok':False,'error':'Unknown mission: '+mission_id}
        m.status = 'COMPLETED'
        m.last_update_ts = now_ms()
        return {'ok':True,'mission':m.id,'status':'COMPLETED'}
    def expire_mission(self, mission_id: str):
        m = self.get_mission(mission_id)
        if m is None: return {'ok':False,'error':'Unknown mission: '+mission_id}
        m.status = 'EXPIRED'
        m.last_update_ts = now_ms()
        return {'ok':True,'mission':m.id,'status':'EXPIRED'}
    def update_virtual_capital(self, mission_id, capital_inr, capital_usd=None):
        m = self.get_mission(mission_id)
        if m is None: return {'ok':False,'error':'Unknown mission: '+mission_id}
        m.last_update_ts = now_ms()
        if capital_usd is not None:
            if mission_id == 'MISSION_A':
                m.progress_pct = min(100.0, max(0.0, (capital_usd / m.target_usd) * 100.0))
            elif mission_id == 'MISSION_B':
                m.progress_to_intermediate_pct = min(100.0, max(0.0, (capital_usd / m.intermediate_usd) * 100.0))
                m.progress_to_final_pct = min(100.0, max(0.0, (capital_usd / m.final_target_usd) * 100.0))
                if m.intermediate_reached_timestamp is None and capital_usd >= m.intermediate_usd:
                    m.intermediate_reached_timestamp = str(now_ms())
                if m.final_target_achievement_timestamp is None and capital_usd >= m.final_target_usd:
                    m.final_target_achievement_timestamp = str(now_ms())
            elif mission_id == 'MISSION_C':
                m.progress_pct = min(100.0, max(0.0, (capital_usd / m.target_usd) * 100.0))
        if mission_id == 'MISSION_B':
            progress = m.progress_to_final_pct
        else:
            progress = m.progress_pct
        return {'ok': True, 'mission': m.id, 'progress_pct': progress}
    def get_status_report(self):
        return {'missions':{'MISSION_A':self.mission_a.to_dict(),'MISSION_B':self.mission_b.to_dict(),'MISSION_C':self.mission_c.to_dict()},'shared_starting_inr':self.shared_starting_inr,'live_authorized':LIVE_AUTHORIZED}
