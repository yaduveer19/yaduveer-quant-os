"""Strategy Promotion Framework for Phase 6.

Formal strategy lifecycle:
  EXPERIMENTAL -> RESEARCH_VALIDATED -> OUT_OF_SAMPLE_VALIDATED
  -> PAPER_CANDIDATE -> TESTNET_CANDIDATE -> LIVE_READINESS_REVIEW

Promotion requires documented evidence and human approval.
No strategy may be promoted solely by its historical win rate.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..core import DATA_DIR, now_ms

PROMOTION_VERSION = "promotion_v1"

REGISTRY_DIR = DATA_DIR / "research" / "strategies"

LIFECYCLE_STAGES = [
    "EXPERIMENTAL",
    "RESEARCH_VALIDATED",
    "OUT_OF_SAMPLE_VALIDATED",
    "PAPER_CANDIDATE",
    "TESTNET_CANDIDATE",
    "LIVE_READINESS_REVIEW",
]

# Minimum thresholds for each stage transition
PROMOTION_GATES = {
    "EXPERIMENTAL->RESEARCH_VALIDATED": {
        "min_trades": 30,
        "min_oos_trades": 0,
        "min_expectancy": 0.0,
        "min_sharpe": 0.5,
        "min_win_rate": 0.40,
        "max_drawdown_pct": 30.0,
        "min_confidence": 0.50,
        "require_net_positive": True,
    },
    "RESEARCH_VALIDATED->OUT_OF_SAMPLE_VALIDATED": {
        "min_trades": 60,
        "min_oos_trades": 20,
        "min_expectancy": 0.0,
        "min_sharpe": 0.8,
        "min_win_rate": 0.45,
        "max_drawdown_pct": 25.0,
        "min_confidence": 0.60,
        "require_net_positive": True,
        "require_oos_positive": True,
    },
    "OUT_OF_SAMPLE_VALIDATED->PAPER_CANDIDATE": {
        "min_trades": 100,
        "min_oos_trades": 50,
        "min_expectancy": 0.0,
        "min_sharpe": 1.0,
        "min_win_rate": 0.48,
        "max_drawdown_pct": 20.0,
        "min_confidence": 0.65,
        "require_net_positive": True,
        "require_oos_positive": True,
        "require_calibration": True,
    },
    "PAPER_CANDIDATE->TESTNET_CANDIDATE": {
        "min_trades": 200,
        "min_oos_trades": 100,
        "min_expectancy": 0.0,
        "min_sharpe": 1.2,
        "min_win_rate": 0.50,
        "max_drawdown_pct": 15.0,
        "min_confidence": 0.70,
        "require_net_positive": True,
        "require_oos_positive": True,
        "require_calibration": True,
        "require_abstention_test": True,
    },
    "TESTNET_CANDIDATE->LIVE_READINESS_REVIEW": {
        "min_trades": 500,
        "min_oos_trades": 250,
        "min_expectancy": 0.0,
        "min_sharpe": 1.5,
        "min_win_rate": 0.52,
        "max_drawdown_pct": 12.0,
        "min_confidence": 0.75,
        "require_net_positive": True,
        "require_oos_positive": True,
        "require_calibration": True,
        "require_abstention_test": True,
        "require_human_approval": True,
    },
}


def evaluate_promotion(
    strategy_id: str,
    current_stage: str,
    evidence: dict,
) -> dict:
    """Evaluate whether a strategy can be promoted to the next stage.

    Args:
        strategy_id: Unique strategy identifier.
        current_stage: Current lifecycle stage.
        evidence: Dict containing metrics like trades, expectancy, sharpe, etc.

    Returns:
        Dict with decision, blockers, next_stage, and updated record.
    """
    if current_stage not in LIFECYCLE_STAGES:
        return {
            "ok": False,
            "decision": "REJECT",
            "reason": f"INVALID_STAGE: {current_stage}",
            "blockers": [f"UNKNOWN_STAGE_{current_stage}"],
        }

    idx = LIFECYCLE_STAGES.index(current_stage)
    if idx >= len(LIFECYCLE_STAGES) - 1:
        return {
            "ok": True,
            "decision": "NO_FURTHER_PROMOTION",
            "reason": "ALREADY_AT_FINAL_STAGE",
            "blockers": [],
            "current_stage": current_stage,
        }

    next_stage = LIFECYCLE_STAGES[idx + 1]
    gate_key = f"{current_stage}->{next_stage}"
    gate = PROMOTION_GATES.get(gate_key, {})

    blockers: List[str] = []

    # Extract evidence
    trades = int(evidence.get("trades", 0) or 0)
    oos_trades = int(evidence.get("oos_trades", 0) or 0)
    expectancy = float(evidence.get("expectancy", 0.0) or 0.0)
    sharpe = float(evidence.get("sharpe", 0.0) or 0.0)
    win_rate = float(evidence.get("win_rate", 0.0) or 0.0)
    max_dd = float(evidence.get("max_drawdown_pct", 100.0) or 100.0)
    confidence = float(evidence.get("confidence", 0.0) or 0.0)
    net_positive = bool(evidence.get("net_positive", False))
    oos_positive = bool(evidence.get("oos_positive", False))
    calibrated = bool(evidence.get("calibrated", False))
    abstention_test = bool(evidence.get("abstention_test", False))
    human_approval = bool(evidence.get("human_approval", False))

    # Check each gate
    if trades < gate.get("min_trades", 0):
        blockers.append(f"INSUFFICIENT_TRADES: {trades} < {gate.get('min_trades', 0)}")
    if oos_trades < gate.get("min_oos_trades", 0):
        blockers.append(f"INSUFFICIENT_OOS_TRADES: {oos_trades} < {gate.get('min_oos_trades', 0)}")
    if expectancy < gate.get("min_expectancy", 0.0):
        blockers.append(f"EXPECTANCY_TOO_LOW: {expectancy:.4f} < {gate.get('min_expectancy', 0.0)}")
    if sharpe < gate.get("min_sharpe", 0.0):
        blockers.append(f"SHARPE_TOO_LOW: {sharpe:.2f} < {gate.get('min_sharpe', 0.0)}")
    if win_rate < gate.get("min_win_rate", 0.0):
        blockers.append(f"WIN_RATE_TOO_LOW: {win_rate:.3f} < {gate.get('min_win_rate', 0.0)}")
    if max_dd > gate.get("max_drawdown_pct", 100.0):
        blockers.append(f"DRAWDOWN_TOO_HIGH: {max_dd:.1f}% > {gate.get('max_drawdown_pct', 100.0)}%")
    if confidence < gate.get("min_confidence", 0.0):
        blockers.append(f"CONFIDENCE_TOO_LOW: {confidence:.3f} < {gate.get('min_confidence', 0.0)}")
    if gate.get("require_net_positive") and not net_positive:
        blockers.append("NET_PERFORMANCE_NOT_POSITIVE")
    if gate.get("require_oos_positive") and not oos_positive:
        blockers.append("OOS_PERFORMANCE_NOT_POSITIVE")
    if gate.get("require_calibration") and not calibrated:
        blockers.append("CALIBRATION_NOT_VERIFIED")
    if gate.get("require_abstention_test") and not abstention_test:
        blockers.append("ABSTENTION_TEST_NOT_PASSED")
    if gate.get("require_human_approval") and not human_approval:
        blockers.append("HUMAN_APPROVAL_REQUIRED")

    # Additional safety checks
    if evidence.get("high_win_rate_only", False):
        blockers.append("WIN_RATE_ALONE_INSUFFICIENT")
    if evidence.get("single_period", False):
        blockers.append("SINGLE_PERIOD_INSUFFICIENT")

    decision = "PROMOTE" if len(blockers) == 0 else "HOLD"

    return {
        "ok": True,
        "decision": decision,
        "strategy_id": strategy_id,
        "current_stage": current_stage,
        "next_stage": next_stage if decision == "PROMOTE" else current_stage,
        "blockers": blockers,
        "gate_applied": gate_key,
        "promotion_version": PROMOTION_VERSION,
        "evaluated_at_ms": now_ms(),
        "evidence_summary": {
            "trades": trades,
            "oos_trades": oos_trades,
            "expectancy": expectancy,
            "sharpe": sharpe,
            "win_rate": win_rate,
            "max_drawdown_pct": max_dd,
            "confidence": confidence,
        },
    }


def create_strategy_record(
    strategy_id: str,
    stage: str = "EXPERIMENTAL",
    evidence: Optional[dict] = None,
    notes: str = "",
) -> dict:
    """Create a strategy lifecycle record for persistence."""
    return {
        "strategy_id": strategy_id,
        "stage": stage,
        "created_at_ms": now_ms(),
        "updated_at_ms": now_ms(),
        "evidence": evidence or {},
        "notes": notes,
        "promotion_version": PROMOTION_VERSION,
        "execution_authority": "NONE (research only)",
    }


def save_strategy_record(record: dict, registry_dir: Optional[Path] = None) -> dict:
    """Persist a strategy record to the registry directory."""
    root = Path(registry_dir or REGISTRY_DIR)
    root.mkdir(parents=True, exist_ok=True)
    sid = record.get("strategy_id", "unknown")
    path = root / f"strategy-{sid}.json"
    import json
    path.write_text(json.dumps(record, indent=2, sort_keys=True, default=str), encoding="utf-8")
    return {"ok": True, "path": str(path)}


def load_strategy_record(strategy_id: str, registry_dir: Optional[Path] = None) -> Optional[dict]:
    """Load a strategy record from the registry."""
    root = Path(registry_dir or REGISTRY_DIR)
    path = root / f"strategy-{strategy_id}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def list_strategy_records(registry_dir: Optional[Path] = None) -> List[dict]:
    """List all strategy records in the registry."""
    root = Path(registry_dir or REGISTRY_DIR)
    if not root.exists():
        return []
    records = []
    for fp in sorted(root.glob("strategy-*.json")):
        try:
            records.append(json.loads(fp.read_text(encoding="utf-8")))
        except Exception:
            continue
    return records


__all__ = [
    "evaluate_promotion",
    "create_strategy_record",
    "save_strategy_record",
    "load_strategy_record",
    "list_strategy_records",
    "LIFECYCLE_STAGES",
    "PROMOTION_GATES",
]
