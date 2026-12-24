#!/usr/bin/env python
"""Phase 16 — Binance Futures Testnet smoke check (read-only public + shadow dry-run).

Hits:
  - GET https://testnet.binancefuture.com/fapi/v1/time
  - GET https://testnet.binancefuture.com/fapi/v1/ticker/price?symbol=BTCUSDT
Verifies LiveExecutionBlockedError on fapi.binance.com.
Runs a SHADOW_DRY_RUN order + kill-switch cycle.
Writes reports/phase16/TESTNET_SMOKE_STATUS.json.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from yq.execution.binance_testnet import (
    BinanceFuturesTestnetClient,
    LiveExecutionBlockedError,
    TESTNET_BASE_URL,
)

REPORT_DIR = ROOT / "reports" / "phase16"
REPORT_DIR.mkdir(parents=True, exist_ok=True)


def main() -> int:
    status: dict = {
        "phase": "phase16",
        "live_authorized": "UNREACHABLE",
        "testnet_base_url": TESTNET_BASE_URL,
        "mainnet_blocked_verified": False,
        "server_time": None,
        "btc_price": None,
        "shadow_dry_run_order": None,
        "kill_switch": None,
        "audit_log_written": False,
        "errors": [],
    }

    # 1. Mainnet block verification
    try:
        BinanceFuturesTestnetClient(base_url="https://fapi.binance.com")
        status["errors"].append("mainnet URL was NOT blocked")
    except LiveExecutionBlockedError:
        status["mainnet_blocked_verified"] = True
    except Exception as exc:
        status["errors"].append(f"unexpected exception on mainnet check: {exc}")

    # 2. Public connectivity
    client = BinanceFuturesTestnetClient()
    try:
        st = client.get_server_time()
        status["server_time"] = st
    except Exception as exc:
        status["errors"].append(f"server_time: {exc}")

    try:
        r = client._http.get(f"{TESTNET_BASE_URL}/fapi/v1/ticker/price", params={"symbol": "BTCUSDT"})
        if r.status_code == 200:
            status["btc_price"] = r.json()
        else:
            status["errors"].append(f"ticker price status {r.status_code}")
    except Exception as exc:
        status["errors"].append(f"ticker price: {exc}")

    # 3. SHADOW_DRY_RUN order + kill-switch cycle
    try:
        order = client.place_order(symbol="BTCUSDT", side="BUY", order_type="MARKET", quantity=0.001, price=50000.0)
        status["shadow_dry_run_order"] = order
        # kill switch
        ks = client.flatten_all_positions()
        status["kill_switch"] = ks
        # audit log check
        audit = client.recent_audit(limit=5)
        status["audit_log_written"] = len(audit) > 0
        status["audit_entries"] = len(audit)
    except Exception as exc:
        status["errors"].append(f"shadow cycle: {exc}")

    status["mode"] = client.mode
    status["completed_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    status["ok"] = len(status["errors"]) == 0

    out = REPORT_DIR / "TESTNET_SMOKE_STATUS.json"
    out.write_text(json.dumps(status, indent=2, default=str), encoding="utf-8")
    print(json.dumps(status, indent=2, default=str))
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
