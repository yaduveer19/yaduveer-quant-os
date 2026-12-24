"""Phase 17 smoke test: World Data Hub + Harness Brain + Unified Execution.

Fetches a real live WorldDataHub snapshot (ccxt Binance/Bybit + Fear & Greed),
runs TradingHarnessBrain.evaluate(...), verifies LiveExecutionBlockedError when
YQ_ALLOW_LIVE_TRADING is unset, runs a SHADOW_DRY_RUN order + Kill-Switch cycle,
saves reports/phase17/PHASE17_SMOKE_STATUS.json.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from yq.data.world_data_hub import build_unified_snapshot
from yq.harness.trading_brain import TradingHarnessBrain
from yq.execution.ccxt_executor import UnifiedExecutionEngine, LiveExecutionBlockedError

# Ensure live trading is NOT authorized
os.environ.pop("YQ_ALLOW_LIVE_TRADING", None)
os.environ.pop("BINANCE_LIVE_API_KEY", None)
os.environ.pop("BINANCE_LIVE_API_SECRET", None)

report_dir = ROOT / "reports" / "phase17"
report_dir.mkdir(parents=True, exist_ok=True)

status = {
    "phase": "phase17",
    "live_authorized": "UNREACHABLE",
    "exchanges_reached": [],
    "macro_data_fetched": False,
    "harness_decision": None,
    "winning_scenario": None,
    "live_lock_verified": False,
    "shadow_dry_run_order": None,
    "kill_switch_verified": False,
    "errors": [],
    "ok": False,
}

# 1. Fetch live snapshot
try:
    snap = build_unified_snapshot()
    exchanges = set()
    for sym_data in snap.get("symbols", {}).values():
        for ex_name in ("binance", "bybit", "okx"):
            if isinstance(sym_data.get(ex_name), dict) and sym_data[ex_name].get("last") is not None:
                exchanges.add(ex_name)
    status["exchanges_reached"] = sorted(exchanges)
    g = snap.get("global", {})
    if g.get("fear_greed_index") is not None:
        status["macro_data_fetched"] = True
    status["fear_greed_index"] = g.get("fear_greed_index")
    status["btc_dominance"] = g.get("btc_dominance")
except Exception as e:
    status["errors"].append(f"snapshot: {e}")

# 2. Run harness brain
try:
    brain = TradingHarnessBrain(data_dir=str(ROOT / "data"))
    result = brain.evaluate(snap, symbol="BTCUSDT")
    status["harness_decision"] = result.get("llm_decision")
    status["winning_scenario"] = result.get("llm_decision", {}).get("scenario")
    status["scenario_scores"] = result.get("scenarios")
except Exception as e:
    status["errors"].append(f"harness: {e}")

# 3. Verify live lock
try:
    engine = UnifiedExecutionEngine(mode="LIVE_ARMED")
    status["live_lock_verified"] = False
    status["errors"].append("LIVE_ARMED did not raise LiveExecutionBlockedError")
except LiveExecutionBlockedError as e:
    status["live_lock_verified"] = True
except Exception as e:
    status["errors"].append(f"live_lock: {e}")

# 4. SHADOW_DRY_RUN order + kill-switch
try:
    engine = UnifiedExecutionEngine(mode="SHADOW_DRY_RUN", data_dir=str(ROOT / "data"))
    r = engine.place_order(symbol="BTCUSDT", side="BUY", order_type="MARKET", quantity=0.001, price=50000.0, stop_loss=49000.0)
    status["shadow_dry_run_order"] = r
    # kill switch
    ks = engine.activate_kill_switch()
    status["kill_switch_verified"] = ks.get("kill_switch_active", False)
    # subsequent order blocked
    r2 = engine.place_order(symbol="ETHUSDT", side="BUY", order_type="MARKET", quantity=0.001, price=3000.0, stop_loss=2900.0)
    if r2.get("ok") is not False or r2.get("reason") != "KILL_SWITCH_ACTIVE":
        status["errors"].append("kill-switch did not block subsequent order")
except Exception as e:
    status["errors"].append(f"shadow: {e}")

status["ok"] = len(status["errors"]) == 0
status["completed_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

out_path = report_dir / "PHASE17_SMOKE_STATUS.json"
out_path.write_text(json.dumps(status, indent=2, default=str), encoding="utf-8")
print(json.dumps(status, indent=2, default=str))
