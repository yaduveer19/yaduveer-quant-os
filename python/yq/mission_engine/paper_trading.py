"""Phase 12H — Multi-Mission Paper Trading Integration.

Wraps existing PaperPortfolio with multi-mission virtual ledgers,
operating modes, audit history, pause/resume, and restart recovery.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

from ..core import now_ms
from ..paper_autopilot.paper_portfolio import PaperPortfolio, OrderSide, OrderType, OrderStatus, PaperOrder

LIVE_AUTHORIZED = "UNREACHABLE"

MODE_RESEARCH = "RESEARCH"
MODE_BACKTEST = "BACKTEST"
MODE_PAPER = "PAPER"
MODE_PAUSED = "PAUSED"
VALID_MODES = [MODE_RESEARCH, MODE_BACKTEST, MODE_PAPER, MODE_PAUSED]
DEFAULT_MODE = MODE_PAPER


@dataclass
class MissionLedger:
    mission_id: str
    initial_capital_usd: float
    mode: str = DEFAULT_MODE
    portfolio: Optional[PaperPortfolio] = None
    audit_history: List[Dict[str, Any]] = field(default_factory=list)
    state_transitions: List[Dict[str, Any]] = field(default_factory=list)
    strategy_selections: List[Dict[str, Any]] = field(default_factory=list)
    risk_decisions: List[Dict[str, Any]] = field(default_factory=list)
    created_ms: float = field(default_factory=lambda: time.time() * 1000)
    last_update_ms: float = field(default_factory=lambda: time.time() * 1000)

    def __post_init__(self):
        if self.portfolio is None:
            self.portfolio = PaperPortfolio(initial_capital=self.initial_capital_usd)

    def record_state_transition(self, from_mode: str, to_mode: str, reason: str = ""):
        entry = {
            "mission_id": self.mission_id,
            "from_mode": from_mode,
            "to_mode": to_mode,
            "reason": reason,
            "timestamp_ms": time.time() * 1000,
        }
        self.state_transitions.append(entry)
        self.audit_history.append({"type": "STATE_TRANSITION", "data": entry})

    def record_strategy_selection(self, strategy_id: str, details: Dict[str, Any] = None):
        entry = {
            "mission_id": self.mission_id,
            "strategy_id": strategy_id,
            "details": details or {},
            "timestamp_ms": time.time() * 1000,
        }
        self.strategy_selections.append(entry)
        self.audit_history.append({"type": "STRATEGY_SELECTION", "data": entry})

    def record_risk_decision(self, decision: str, details: Dict[str, Any] = None):
        entry = {
            "mission_id": self.mission_id,
            "decision": decision,
            "details": details or {},
            "timestamp_ms": time.time() * 1000,
        }
        self.risk_decisions.append(entry)
        self.audit_history.append({"type": "RISK_DECISION", "data": entry})

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mission_id": self.mission_id,
            "initial_capital_usd": self.initial_capital_usd,
            "mode": self.mode,
            "portfolio_summary": self.portfolio.get_summary() if self.portfolio else None,
            "audit_history_count": len(self.audit_history),
            "state_transitions_count": len(self.state_transitions),
            "strategy_selections_count": len(self.strategy_selections),
            "risk_decisions_count": len(self.risk_decisions),
            "created_ms": self.created_ms,
            "last_update_ms": self.last_update_ms,
            "live_authorized": LIVE_AUTHORIZED,
        }

    def save_state(self, path: str) -> bool:
        try:
            state = {
                "mission_id": self.mission_id,
                "initial_capital_usd": self.initial_capital_usd,
                "mode": self.mode,
                "portfolio_summary": self.portfolio.get_summary() if self.portfolio else None,
                "audit_history": self.audit_history,
                "state_transitions": self.state_transitions,
                "strategy_selections": self.strategy_selections,
                "risk_decisions": self.risk_decisions,
                "created_ms": self.created_ms,
                "last_update_ms": time.time() * 1000,
            }
            with open(path, "w") as f:
                json.dump(state, f, indent=2, default=str)
            return True
        except Exception:
            return False

    @classmethod
    def load_state(cls, path: str) -> Optional["MissionLedger"]:
        try:
            with open(path) as f:
                state = json.load(f)
            ledger = cls(
                mission_id=state["mission_id"],
                initial_capital_usd=state["initial_capital_usd"],
                mode=state["mode"],
            )
            ledger.audit_history = state.get("audit_history", [])
            ledger.state_transitions = state.get("state_transitions", [])
            ledger.strategy_selections = state.get("strategy_selections", [])
            ledger.risk_decisions = state.get("risk_decisions", [])
            ledger.created_ms = state.get("created_ms", time.time() * 1000)
            ledger.last_update_ms = state.get("last_update_ms", time.time() * 1000)
            return ledger
        except Exception:
            return None


class MultiMissionPaperTrader:
    """Manages paper trading for all three missions independently."""

    def __init__(self, mission_capitals: Dict[str, float] = None):
        self.ledgers: Dict[str, MissionLedger] = {}
        if mission_capitals:
            for mid, cap in mission_capitals.items():
                self.add_mission(mid, cap)

    def add_mission(self, mission_id: str, initial_capital_usd: float) -> MissionLedger:
        ledger = MissionLedger(mission_id=mission_id, initial_capital_usd=initial_capital_usd)
        self.ledgers[mission_id] = ledger
        ledger.record_state_transition("", DEFAULT_MODE, "Mission initialized")
        return ledger

    def get_ledger(self, mission_id: str) -> Optional[MissionLedger]:
        return self.ledgers.get(mission_id)

    def set_mode(self, mission_id: str, mode: str, reason: str = "") -> Dict[str, Any]:
        if mode not in VALID_MODES:
            return {"ok": False, "error": f"Invalid mode: {mode}"}
        ledger = self.get_ledger(mission_id)
        if ledger is None:
            return {"ok": False, "error": f"Mission not found: {mission_id}"}
        old_mode = ledger.mode
        ledger.mode = mode
        ledger.record_state_transition(old_mode, mode, reason)
        ledger.last_update_ms = time.time() * 1000
        return {"ok": True, "mission_id": mission_id, "from_mode": old_mode, "to_mode": mode}

    def pause(self, mission_id: str, reason: str = "") -> Dict[str, Any]:
        return self.set_mode(mission_id, MODE_PAUSED, reason or "Paused by user")

    def resume(self, mission_id: str, mode: str = MODE_PAPER, reason: str = "") -> Dict[str, Any]:
        return self.set_mode(mission_id, mode, reason or "Resumed by user")

    def submit_order(self, mission_id: str, symbol: str, side: str,
                     quantity: float, order_type: str = "MARKET",
                     price: float = 0.0) -> Dict[str, Any]:
        ledger = self.get_ledger(mission_id)
        if ledger is None:
            return {"ok": False, "error": f"Mission not found: {mission_id}"}
        if ledger.mode != MODE_PAPER:
            return {"ok": False, "error": f"Mission {mission_id} not in PAPER mode (current: {ledger.mode})"}
        order_side = OrderSide.BUY if side.upper() == "BUY" else OrderSide.SELL
        ot = OrderType.MARKET if order_type.upper() == "MARKET" else OrderType.LIMIT
        order = ledger.portfolio.submit_order(symbol, order_side, quantity, ot, price)
        ledger.record_risk_decision("ORDER_SUBMITTED", {"order_id": order.order_id, "symbol": symbol, "side": side, "quantity": quantity})
        ledger.last_update_ms = time.time() * 1000
        return {"ok": True, "order": order.to_dict()}

    def update_prices(self, mission_id: str, prices: Dict[str, float]) -> Dict[str, Any]:
        ledger = self.get_ledger(mission_id)
        if ledger is None:
            return {"ok": False, "error": f"Mission not found: {mission_id}"}
        ledger.portfolio.update_prices(prices)
        ledger.last_update_ms = time.time() * 1000
        return {"ok": True, "mission_id": mission_id, "summary": ledger.portfolio.get_summary()}

    def get_status(self, mission_id: str) -> Dict[str, Any]:
        ledger = self.get_ledger(mission_id)
        if ledger is None:
            return {"ok": False, "error": f"Mission not found: {mission_id}"}
        return {"ok": True, "ledger": ledger.to_dict()}

    def get_all_status(self) -> Dict[str, Any]:
        return {
            "missions": {mid: ledger.to_dict() for mid, ledger in self.ledgers.items()},
            "live_authorized": LIVE_AUTHORIZED,
        }

    def save_all(self, base_path: str) -> Dict[str, Any]:
        results = {}
        for mid, ledger in self.ledgers.items():
            path = os.path.join(base_path, f"{mid}_ledger.json")
            results[mid] = ledger.save_state(path)
        return {"ok": all(results.values()), "results": results}

    def load_all(self, base_path: str) -> Dict[str, Any]:
        results = {}
        for mid in list(self.ledgers.keys()):
            path = os.path.join(base_path, f"{mid}_ledger.json")
            if os.path.exists(path):
                ledger = MissionLedger.load_state(path)
                if ledger:
                    self.ledgers[mid] = ledger
                    results[mid] = True
                else:
                    results[mid] = False
            else:
                results[mid] = False
        return {"ok": any(results.values()), "results": results}
