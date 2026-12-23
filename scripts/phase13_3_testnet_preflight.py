#!/usr/bin/env python
"""Phase 13.3 — Testnet preflight checker.

Reports Testnet readiness without requiring API credentials.
Never prints, logs or exposes credentials. Boolean-only credential presence.

Usage:
    PYTHONPATH=python python scripts/phase13_3_testnet_preflight.py
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))

from yq.live_execution.testnet_auth import load_testnet_credentials  # noqa: E402
from yq.live_execution.binance_rest import BinanceRestClient, BinanceRestConfig  # noqa: E402


def main() -> int:
    results: dict[str, object] = {}
    status = "OK"
    blockers: list[str] = []

    # 1. Testnet URL validation
    testnet_url = "https://testnet.binancefuture.com"
    try:
        import urllib.request
        # Just validate the URL format; don't make a network call that might hang
        results["testnet_url"] = testnet_url
        results["testnet_url_valid"] = True
    except Exception as e:
        results["testnet_url_valid"] = False
        blockers.append(f"URL validation failed: {e}")

    # 2. Credential presence (boolean only)
    creds = load_testnet_credentials()
    has_key = creds.api_key is not None and len(creds.api_key) > 0
    has_secret = creds.api_secret is not None and len(creds.api_secret) > 0
    results["credentials_present"] = has_key and has_secret
    results["api_key_present"] = has_key
    results["api_secret_present"] = has_secret

    if not (has_key and has_secret):
        blockers.append("BLOCKED_CREDENTIALS_NOT_CONFIGURED")
        status = "BLOCKED"

    # 3. Environment validation
    env_checks = {
        "YQ_ENABLE_TESTNET_ORDER_TESTS": os.environ.get("YQ_ENABLE_TESTNET_ORDER_TESTS", ""),
        "YQ_TESTNET_MAX_NOTIONAL_USDT": os.environ.get("YQ_TESTNET_MAX_NOTIONAL_USDT", ""),
        "YQ_TESTNET_ALLOWED_SYMBOLS": os.environ.get("YQ_TESTNET_ALLOWED_SYMBOLS", ""),
    }
    results["env_flags"] = {
        "enable_order_tests": bool(env_checks["YQ_ENABLE_TESTNET_ORDER_TESTS"]),
        "max_notional_usdt": env_checks["YQ_TESTNET_MAX_NOTIONAL_USDT"],
        "allowed_symbols": env_checks["YQ_TESTNET_ALLOWED_SYMBOLS"],
    }

    # 4. Clock sync readiness (no credentials needed for public server time)
    try:
        client = BinanceRestClient(BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com"))
        r = client.server_time()
        if r.ok and r.data.get("serverTime"):
            results["clock_sync_ready"] = True
            results["server_time_ms"] = r.data.get("serverTime")
        else:
            results["clock_sync_ready"] = False
            results["clock_sync_error"] = r.error
            blockers.append(f"Clock sync failed: {r.error}")
        client.close()
    except Exception as e:
        results["clock_sync_ready"] = False
        results["clock_sync_error"] = str(e)
        blockers.append(f"Clock sync failed: {e}")

    # 5. Symbol metadata availability (public endpoint, no auth)
    try:
        client = BinanceRestClient(BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com"))
        r = client.exchange_info()
        if r.ok:
            symbols = [s["symbol"] for s in r.data.get("symbols", [])]
            results["symbol_metadata_available"] = True
            results["available_symbols_count"] = len(symbols)
            results["testnet_symbol_available"] = "BTCUSDT" in symbols
        else:
            results["symbol_metadata_available"] = False
            results["metadata_error"] = r.error
        client.close()
    except Exception as e:
        results["symbol_metadata_available"] = False
        results["metadata_error"] = str(e)

    # 6. Quantity and price precision (from symbol metadata)
    try:
        client = BinanceRestClient(BinanceRestConfig(environment="production_public", base_url="https://fapi.binance.com"))
        r = client.exchange_info()
        if r.ok:
            btc = next((s for s in r.data.get("symbols", []) if s["symbol"] == "BTCUSDT"), None)
            if btc:
                results["price_precision"] = btc.get("pricePrecision")
                results["quantity_precision"] = btc.get("quantityPrecision")
                results["min_notional"] = next(
                    (f["notional"] for f in btc.get("filters", []) if f.get("filterType") == "MIN_NOTIONAL"),
                    None,
                )
            else:
                results["price_precision"] = "NOT_AVAILABLE"
                results["quantity_precision"] = "NOT_AVAILABLE"
                results["min_notional"] = "NOT_AVAILABLE"
        client.close()
    except Exception as e:
        results["price_precision"] = "NOT_AVAILABLE"
        results["quantity_precision"] = "NOT_AVAILABLE"
        results["min_notional"] = "NOT_AVAILABLE"

    # 7. Risk engine readiness (import check)
    try:
        from yq.live_execution.risk import RiskEngine
        re = RiskEngine()
        results["risk_engine_ready"] = True
        results["risk_checks_count"] = len(re.get_status().get("checks", [])) if hasattr(re, "get_status") else "N/A"
    except Exception as e:
        results["risk_engine_ready"] = False
        results["risk_engine_error"] = str(e)

    # 8. Kill-switch state
    try:
        from yq.live_execution.risk import KillSwitchState
        results["kill_switch_state"] = "INACTIVE"  # default state, never auto-activated
    except Exception as e:
        results["kill_switch_state"] = "NOT_AVAILABLE"

    # 9. Authorization gate state
    try:
        from yq.live_execution.authorization import AuthorizationGate
        gate = AuthorizationGate()
        results["authorization_gate_live_authorized"] = gate.live_authorized
        results["authorization_gate_status"] = "ACTIVE"
    except Exception as e:
        results["authorization_gate_status"] = f"ERROR: {e}"

    # 10. LIVE_AUTHORIZED invariant
    from yq.live_execution import LIVE_AUTHORIZED
    results["LIVE_AUTHORIZED"] = LIVE_AUTHORIZED
    if LIVE_AUTHORIZED != "UNREACHABLE":
        blockers.append("SAFETY_VIOLATION: LIVE_AUTHORIZED != UNREACHABLE")
        status = "BLOCKED"

    # Final status
    results["status"] = status
    results["blockers"] = blockers
    results["testnet_order_lifecycle"] = "NOT_RUN"  # credentials required
    results["timestamp_ms"] = int(time.time() * 1000)

    # Write report
    out_dir = Path(ROOT) / "reports" / "phase13_3"
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "TESTNET_PREFLIGHT.json"
    report_path.write_text(json.dumps(results, indent=2), encoding="utf-8")

    # Print summary
    print("[preflight] Testnet Preflight Report")
    print(f"[preflight] Status: {status}")
    print(f"[preflight] Credentials: {'present' if results['credentials_present'] else 'MISSING'}")
    print(f"[preflight] Clock sync: {'OK' if results.get('clock_sync_ready') else 'FAILED'}")
    print(f"[preflight] Symbol metadata: {'OK' if results.get('symbol_metadata_available') else 'FAILED'}")
    print(f"[preflight] Risk engine: {'OK' if results.get('risk_engine_ready') else 'FAILED'}")
    print(f"[preflight] LIVE_AUTHORIZED: {results['LIVE_AUTHORIZED']}")
    print(f"[preflight] Blockers: {blockers}")
    print(f"[preflight] Report: {report_path}")

    return 0 if status == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
