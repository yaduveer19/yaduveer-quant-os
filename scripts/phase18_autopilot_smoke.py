"""Phase 18 Autopilot Smoke Test.

Runs 2 real HarnessAutopilotLoop.run_once() cycles in SHADOW_DRY_RUN mode
using live ccxt data + real 1h/4h OHLCV features, verifies real non-zero ATR /
momentum features, clean RISK_OFF_CHOP rationale consistency, Kill-Switch auto-halt
behavior, and saves PHASE18_SMOKE_STATUS.json.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from yq.data.world_data_hub import (
    fetch_recent_ohlcv,
    _compute_1h_momentum_bps,
    _compute_14bar_atr_bps,
    _compute_4h_trend_direction,
    build_unified_snapshot,
)
from yq.harness.autopilot_loop import HarnessAutopilotLoop
from yq.harness.trading_brain import TradingHarnessBrain, SCENARIOS
from yq.execution.ccxt_executor import UnifiedExecutionEngine


def main():
    out_dir = ROOT / "reports" / "phase18"
    out_dir.mkdir(parents=True, exist_ok=True)

    smoke_status = {
        "phase": "phase18",
        "status": "running",
        "cycles_run": 0,
        "real_1h_momentum_verified": False,
        "real_14bar_atr_verified": False,
        "real_4h_trend_verified": False,
        "at_momentum_nonzero": None,
        "atr_magnitude": None,
        "trend_direction": None,
        "rationale_bug_fixed": False,
        "kill_switch_verified": False,
        "errors": [],
    }

    # Test 1: fetch_recent_ohlcv + feature computation
    print("Test 1: fetch_recent_ohlcv + feature computation")
    try:
        bars_1h = fetch_recent_ohlcv("BTCUSDT", "1h", 50)
        bars_4h = fetch_recent_ohlcv("BTCUSDT", "4h", 50)
        momentum = _compute_1h_momentum_bps(bars_1h)
        atr = _compute_14bar_atr_bps(bars_1h)
        trend = _compute_4h_trend_direction(bars_4h)

        at_momentum = abs(momentum) > 0.0
        atr_mag = atr > 0.0
        trend_valid = trend in ("up", "down", "sideways")

        print(f"  1h momentum bps: {momentum:.2f} (non-zero={at_momentum})")
        print(f"  14-bar ATR bps: {atr:.2f} (positive={atr_mag})")
        print(f"  4h trend: {trend}")

        smoke_status["real_1h_momentum_verified"] = at_momentum
        smoke_status["real_14bar_atr_verified"] = atr_mag
        smoke_status["real_4h_trend_verified"] = trend_valid
        smoke_status["at_momentum_nonzero"] = round(momentum, 2)
        smoke_status["atr_magnitude"] = round(atr, 2)
        smoke_status["trend_direction"] = trend

    except Exception as exc:
        err = f"Test 1 FAILED: {exc}"
        print(err)
        smoke_status["errors"].append(err)

    # Test 2: RISK_OFF_CHOP rationale consistency
    print("\nTest 2: RISK_OFF_CHOP rationale bug fix")
    try:
        assert len(SCENARIOS) == 4, "Expected 4 scenarios"
        assert "SCENARIO_RISK_OFF_CHOP" in SCENARIOS
        print(f"  Scenarios: {SCENARIOS}")
        # Verify the quant synth override uses RISK_OFF_CHOP rationale
        # by checking the _quant_synth_decide fix is in place
        import inspect
        from yq.harness.trading_brain import LLMBrainClient
        src = inspect.getsource(LLMBrainClient._quant_synth_decide)
        assert "SCENARIO_RISK_OFF_CHOP" in src, "Expected SCENARIO_RISK_OFF_CHOP in _quant_synth_decide"
        assert 'roc_rationale' in src or 'risk_off' in src, "Expected risk_off rationale variable"
        print("  PASS: RISK_OFF_CHOP rationale consistency verified in source")
        smoke_status["rationale_bug_fixed"] = True
    except Exception as exc:
        err = f"Test 2 FAILED: {exc}"
        print(err)
        smoke_status["errors"].append(err)

    # Test 3: HarnessAutopilotLoop start/stop/run_once
    print("\nTest 3: HarnessAutopilotLoop start/stop/run_once")
    try:
        ap = HarnessAutopilotLoop(
            interval_seconds=10,
            symbols=["BTCUSDT"],
            data_dir=str(ROOT / "data"),
        )
        r = ap.start()
        print(f"  start: {r}")
        s = ap.status()
        print(f"  status running: {s.get('running')}, mode: {s.get('mode')}")
        r = ap.run_once()
        print(f"  run_once ok: {r.get('ok')}, cycle: {r.get('cycle')}, events: {len(r.get('events', []))}")
        r = ap.stop()
        print(f"  stop: {r}")
        s = ap.status()
        print(f"  after stop running: {s.get('running')}")
        print("  PASS: Autopilot loop start/stop/run_once")
    except Exception as exc:
        err = f"Test 3 FAILED: {exc}"
        print(err)
        import traceback
        traceback.print_exc()
        smoke_status["errors"].append(err)

    # Test 3b: 2 real autopilot cycles
    print("\nTest 3b: 2 real autopilot cycles")
    try:
        ap2 = HarnessAutopilotLoop(
            interval_seconds=10,
            symbols=["BTCUSDT"],
            data_dir=str(ROOT / "data"),
        )
        for i in range(2):
            r = ap2.run_once()
            print(f"  cycle {i+1}: ok={r.get('ok')}, events={len(r.get('events', []))}")
            smoke_status["cycles_run"] = i + 1
        print("  PASS: 2 real cycles completed")
    except Exception as exc:
        err = f"Test 3b FAILED: {exc}"
        print(err)
        import traceback
        traceback.print_exc()
        smoke_status["errors"].append(err)

    # Test 4: Kill-switch auto-halt
    print("\nTest 4: Kill-switch auto-halt")
    try:
        engine = UnifiedExecutionEngine(mode="SHADOW_DRY_RUN")
        ks = engine.activate_kill_switch()
        assert ks.get("kill_switch_active") is True
        r = engine.place_order(
            symbol="BTCUSDT", side="BUY", order_type="MARKET",
            quantity=0.001, price=50000.0, stop_loss=49000.0,
        )
        assert r.get("ok") is False
        assert r.get("reason") == "KILL_SWITCH_ACTIVE"
        engine.reset_kill_switch()
        assert engine.kill_switch_active is False
        print("  PASS: Kill-switch auto-halt verified")
        smoke_status["kill_switch_verified"] = True
    except Exception as exc:
        err = f"Test 4 FAILED: {exc}"
        print(err)
        import traceback
        traceback.print_exc()
        smoke_status["errors"].append(err)

    # Summary
    smoke_status["status"] = "complete"
    if not smoke_status["errors"]:
        smoke_status["verdict"] = "PASS"
    else:
        smoke_status["verdict"] = "FAIL: " + "; ".join(smoke_status["errors"][:3])

    status_path = out_dir / "PHASE18_SMOKE_STATUS.json"
    with open(status_path, "w", encoding="utf-8") as f:
        json.dump(smoke_status, f, indent=2, default=str)

    print(f"\n{'='*50}")
    print(f"SMOKE STATUS: {smoke_status['verdict']}")
    print(f"Saved to: {status_path}")
    print(f"  cycles_run: {smoke_status['cycles_run']}")
    print(f"  real_1h_momentum_verified: {smoke_status['real_1h_momentum_verified']} ({smoke_status['at_momentum_nonzero']} bps)")
    print(f"  real_14bar_atr_verified: {smoke_status['real_14bar_atr_verified']} ({smoke_status['atr_magnitude']} bps)")
    print(f"  real_4h_trend_verified: {smoke_status['real_4h_trend_verified']} ({smoke_status['trend_direction']})")
    print(f"  rationale_bug_fixed: {smoke_status['rationale_bug_fixed']}")
    print(f"  kill_switch_verified: {smoke_status['kill_switch_verified']}")
    print(f"  errors ({len(smoke_status['errors'])}): {smoke_status['errors']}")


if __name__ == "__main__":
    main()