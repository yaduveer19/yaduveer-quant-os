"""Phase 21 release smoke verification.

Boots the real FastAPI app with TestClient (no background scan loop), verifies
all Desktop OS routes return HTTP 200, verifies the 2-step LIVE_ARMED guard and
the Kill-Switch safe-halt revert. Uses a TEMP secrets file, never the user's
config/local_secrets.json.

Run from the repo root:  python scripts/phase21_release_smoke.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

# Safety: never touch the user's real secrets or runtime data during smoke.
_TMP = Path(tempfile.mkdtemp(prefix="yq-phase21-smoke-"))
os.environ["YQ_DATA_DIR"] = str(_TMP / "data")
os.environ.pop("YQ_ALLOW_LIVE_TRADING", None)
os.environ.pop("YQ_EXECUTION_MODE", None)

from fastapi.testclient import TestClient  # noqa: E402

import yq.api as api_mod  # noqa: E402
from yq.api import app  # noqa: E402
from yq.execution import exchange_settings as es  # noqa: E402
from yq.harness import llm_providers  # noqa: E402

OUT_DIR = ROOT / "reports" / "phase21"
OUT_PATH = OUT_DIR / "PHASE21_RELEASE_SMOKE.json"

ROUTES = [
    "/",
    "/api/system/governance",
    "/api/world/snapshot",
    "/api/research/leaderboards",
    "/api/research/validation_365d",
    "/api/settings/llm",
    "/api/settings/exchange",
    "/api/autopilot/status",
    "/api/execution/unified/status",
]


def _rss_mb() -> float | None:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / (1024 * 1024), 2)
    except Exception:
        return None


def main() -> int:
    started = time.perf_counter()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    secret_path = _TMP / "local_secrets.json"
    es.DEFAULT_SECRETS_PATH = secret_path
    llm_providers.DEFAULT_SECRETS_PATH = secret_path
    api_mod._unified_engine = None
    from yq.harness import autopilot_loop
    autopilot_loop._autopilot_singleton = None

    status: dict = {
        "phase": "phase21",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "smoke_mode": "TestClient (real FastAPI app, temp secrets file)",
        "safety": {"default_mode": "SHADOW_DRY_RUN", "live_trading_locked": True},
    }

    client = TestClient(app)
    routes_result = {}
    ok_count = 0
    for path in ROUTES:
        try:
            r = client.get(path)
            code = r.status_code
            routes_result[path] = {"status_code": code, "ok": code == 200}
            if code == 200:
                ok_count += 1
        except Exception as exc:
            routes_result[path] = {"status_code": None, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
    status["routes"] = {
        "total": len(ROUTES),
        "http_200_count": ok_count,
        "all_200": ok_count == len(ROUTES),
        "details": routes_result,
    }

    # 2-step LIVE_ARMED guard: save live keys, then try to arm without phrase.
    save_keys = client.post("/api/settings/exchange", json={
        "binance_live_api_key": "smoke-live-key-abcd1234",
        "binance_live_api_secret": "smoke-live-secret-wxyz5678",
    })
    missing_phrase = client.post("/api/settings/exchange", json={"mode": "LIVE_ARMED"})
    wrong_phrase = client.post("/api/settings/exchange", json={"mode": "LIVE_ARMED", "confirm_phrase": "arm"})
    armed = client.post("/api/settings/exchange", json={"mode": "LIVE_ARMED", "confirm_phrase": "ARM LIVE TRADING"})
    get_armed = client.get("/api/settings/exchange").json()
    status["two_step_live_guard"] = {
        "keys_save_status": save_keys.status_code,
        "missing_phrase_status": missing_phrase.status_code,
        "missing_phrase_rejected_400": missing_phrase.status_code == 400,
        "wrong_phrase_status": wrong_phrase.status_code,
        "wrong_phrase_rejected_400": wrong_phrase.status_code == 400,
        "armed_with_phrase_status": armed.status_code,
        "armed_with_phrase_ok": armed.status_code == 200 and armed.json().get("mode") == "LIVE_ARMED",
        "mode_before_kill_switch": get_armed.get("mode"),
        "raw_key_leaked_in_responses": any(
            "smoke-live-key-abcd1234" in json.dumps(x) or "smoke-live-secret-wxyz5678" in json.dumps(x)
            for x in (save_keys.json(), armed.json(), get_armed)
        ),
    }

    # Kill-Switch forces mode back to SHADOW_DRY_RUN and blocks orders.
    engine = api_mod.get_unified_engine()
    engine.reload_settings()
    mode_after_arm_load = engine.mode
    ks = engine.activate_kill_switch()
    after_ks = client.get("/api/settings/exchange").json()
    order = engine.place_order(symbol="BTCUSDT", side="BUY", quantity=0.001, price=50000.0, stop_loss=49000.0)
    status["kill_switch"] = {
        "engine_mode_after_arm_reload": mode_after_arm_load,
        "kill_switch_result": ks,
        "engine_mode_after_kill_switch": engine.mode,
        "stored_mode_after_kill_switch": after_ks.get("mode"),
        "kill_switch_active_reported": after_ks.get("kill_switch_active"),
        "mode_reverted_to_shadow": engine.mode == "SHADOW_DRY_RUN" and after_ks.get("mode") == "SHADOW_DRY_RUN",
        "order_blocked_reason": order.get("reason"),
        "order_blocked": order.get("ok") is False and order.get("reason") == "KILL_SWITCH_ACTIVE",
    }
    engine.reset_kill_switch()

    status["no_commit_secrets"] = {
        "secrets_file_is_temp": str(secret_path).startswith(tempfile.gettempdir()),
        "repo_local_secrets_exists": (ROOT / "config" / "local_secrets.json").exists(),
    }
    status["peak_rss_mb"] = _rss_mb()
    status["elapsed_seconds"] = round(time.perf_counter() - started, 2)

    status["all_checks_passed"] = bool(
        status["routes"]["all_200"]
        and status["two_step_live_guard"]["missing_phrase_rejected_400"]
        and status["two_step_live_guard"]["wrong_phrase_rejected_400"]
        and status["two_step_live_guard"]["armed_with_phrase_ok"]
        and not status["two_step_live_guard"]["raw_key_leaked_in_responses"]
        and status["kill_switch"]["mode_reverted_to_shadow"]
        and status["kill_switch"]["order_blocked"]
        and status["no_commit_secrets"]["secrets_file_is_temp"]
    )

    OUT_PATH.write_text(json.dumps(status, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(status, indent=2, sort_keys=True))
    return 0 if status["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
