"""Phase 24 API & Desktop UI verification tests.

Tests all new additive Phase 24 FastAPI routes with TestClient:
- GET  /api/world/top15 (offline + mocked live probe, strict L1/L2_AGGREGATED, never L3)
- GET  /api/signals/v2/catalog (Rank #1-#4, honest fee hurdles, research_only)
- POST /api/challenge/analyze (exact closed-form math + invalid input handling)
- GET  /api/challenge/scenarios
- GET  /api/harness/tools & POST /api/harness/tools/run (allowlist + secret/traversal blocking)
- No raw secret values leaked from config/local_secrets.json
- SHADOW_DRY_RUN default and LIVE_ARMED 2-step guard remain intact
- Desktop UI contains Phase 24 panels (Challenge Math Lab, Top 15 L1/L2 Matrix, Clean-Room Tools)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
PYTHON_DIR = REPO_ROOT / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from yq import api as api_mod  # noqa: E402


@pytest.fixture()
def client():
    # Use TestClient without running the background live scan loop.
    return TestClient(api_mod.app)


def _load_secret_strings() -> list[str]:
    secrets_path = REPO_ROOT / "config" / "local_secrets.json"
    if not secrets_path.exists():
        return []
    raw = json.loads(secrets_path.read_text(encoding="utf-8"))
    out: list[str] = []

    def _walk(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, str) and len(v) >= 12 and any(
                    tok in k.lower() for tok in ("key", "secret", "token", "password")
                ):
                    out.append(v)
                else:
                    _walk(v)
        elif isinstance(obj, list):
            for item in obj:
                _walk(item)

    _walk(raw)
    return out


def _assert_no_secrets_leaked(text: str) -> None:
    for secret in _load_secret_strings():
        assert secret not in text, "Raw secret value leaked in API response!"


def test_world_top15_offline_honest_levels(client):
    resp = client.get("/api/world/top15")
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] == 15
    assert len(data["symbols"]) == 15
    assert data["l3_available"] is False
    assert data["live_fetched"] is False

    levels = data["venue_data_levels"]
    for venue in ("binance", "bybit", "hyperliquid", "delta_india", "coinbase", "deribit", "kraken_futures"):
        assert venue in levels
        assert levels[venue] in ("L1", "L2_AGGREGATED")
        assert "L3" not in levels[venue].upper()

    _assert_no_secrets_leaked(resp.text)


def test_world_top15_enabled_only_and_mocked_live(client):
    resp_en = client.get("/api/world/top15?enabled_only=true")
    assert resp_en.status_code == 200
    assert resp_en.json()["count"] == 6

    fake_snap = {
        "schema_version": "top15_v1",
        "source": "mock_test",
        "fallback": False,
        "l3_available": False,
        "count": 15,
        "default_symbols": ["BTCUSDT"],
        "venue_data_levels": {"binance": "L1", "coinbase": "L2_AGGREGATED", "deribit": "L2_AGGREGATED", "kraken_futures": "L2_AGGREGATED"},
        "venues": {"binance": {"available_count": 15, "total_symbols": 15}},
        "symbols": {"BTCUSDT": {"binance": {"available": True, "last": 90000.0}}},
        "global": {},
    }
    with patch("yq.data.world_data_hub.build_top15_reference_snapshot", return_value=fake_snap):
        resp_live = client.get("/api/world/top15?include_live=true")
    assert resp_live.status_code == 200
    body = resp_live.json()
    assert body["live_fetched"] is True
    assert body["l3_available"] is False
    assert body["symbols"]["BTCUSDT"]["binance"]["available"] is True
    _assert_no_secrets_leaked(resp_live.text)


def test_signals_v2_catalog(client):
    resp = client.get("/api/signals/v2/catalog")
    assert resp.status_code == 200
    data = resp.json()
    assert data["research_only"] is True
    assert data["live_authorized"] == "UNREACHABLE"
    signals = data["signals"]
    assert len(signals) == 4
    assert [s["rank"] for s in signals] == [1, 2, 3, 4]
    for s in signals:
        assert s["data_level"] in ("L1", "L2_AGGREGATED", "L1/L2_AGGREGATED")
        assert "L3" not in s["data_level"].upper()
        assert "min_fee_hurdle_bps" in s
        assert "maker_fee_hurdle_bps" in s
    _assert_no_secrets_leaked(resp.text)


def test_challenge_analyze_exact_math_and_validation(client):
    payload = {
        "starting_inr": 1000.0,
        "usd_inr": 90.0,
        "target_capital_usd": 1_000_000.0,
        "num_trades": 100,
        "num_days": 5.0,
        "leverage": 40.0,
        "maintenance_margin_rate": 0.0125,
        "win_rate": 0.75,
        "risk_fraction_per_trade": 1.0,
        "avg_win_pct": 0.45,
        "avg_loss_pct": 0.15,
        "taker_fee_bps": 4.5,
        "maker_fee_bps": 1.5,
        "slippage_bps": 1.0,
        "execution_mode": "taker_taker",
        "mc_runs": 500,
        "seed": 42,
    }
    resp = client.post("/api/challenge/analyze", json=payload)
    assert resp.status_code == 200
    d = resp.json()
    assert d["approx_adverse_move_to_liquidation_pct"] == pytest.approx(1.25, abs=1e-6)
    assert d["fee_drag_per_round_trip_pct_of_margin"] == pytest.approx(3.6, abs=1e-6)
    assert d["per_trade_net_compounded_growth_pct"] == pytest.approx(12.0837, abs=1e-2)
    assert "p_hit_target" in d["monte_carlo"]
    assert "p_ruin" in d["monte_carlo"]
    assert "verdict" in d
    _assert_no_secrets_leaked(resp.text)

    # Missing both starting_capital_usd and starting_inr -> 400
    r_missing = client.post("/api/challenge/analyze", json={"target_capital_usd": 1000.0})
    assert r_missing.status_code == 400

    # Invalid Pydantic bounds -> 422
    assert client.post("/api/challenge/analyze", json={"starting_capital_usd": -10}).status_code == 422
    assert client.post("/api/challenge/analyze", json={"starting_capital_usd": 100, "win_rate": 1.5}).status_code == 422
    assert client.post("/api/challenge/analyze", json={"starting_capital_usd": 100, "leverage": 0}).status_code == 422

    # Invalid execution_mode -> 400
    r_mode = client.post(
        "/api/challenge/analyze",
        json={"starting_capital_usd": 100, "execution_mode": "free_money"},
    )
    assert r_mode.status_code == 400


def test_challenge_scenarios_endpoint(client):
    resp = client.get("/api/challenge/scenarios?mc_runs=200")
    assert resp.status_code == 200
    d = resp.json()
    assert d["mc_runs"] == 200
    assert len(d["scenarios"]) >= 3
    _assert_no_secrets_leaked(resp.text)


def test_harness_tools_list_and_safe_run(client):
    resp = client.get("/api/harness/tools")
    assert resp.status_code == 200
    d = resp.json()
    assert d["ok"] is True
    assert d["read_only_only"] is True
    assert d["shell_execution_enabled"] is False
    names = {t["name"] for t in d["tools"]}
    assert {"list_repo_files", "read_repo_file_safe", "repo_health_summary", "propose_file_patch"}.issubset(names)

    r_health = client.post("/api/harness/tools/run", json={"name": "repo_health_summary", "args": {}})
    assert r_health.status_code == 200
    assert r_health.json()["ok"] is True
    _assert_no_secrets_leaked(r_health.text)

    r_list = client.post("/api/harness/tools/run", json={"name": "list_repo_files", "args": {"subdir": "config", "limit": 50}})
    assert r_list.status_code == 200
    files = r_list.json().get("files", [])
    assert not any("local_secrets.json" in f for f in files)
    assert not any(f.endswith(".env") or "/.env" in f for f in files)
    _assert_no_secrets_leaked(r_list.text)


@pytest.mark.parametrize(
    "tool_name,args",
    [
        ("read_repo_file_safe", {"rel_path": "config/local_secrets.json", "start_line": 1, "end_line": 50}),
        ("read_repo_file_safe", {"rel_path": ".env", "start_line": 1, "end_line": 50}),
        ("read_repo_file_safe", {"rel_path": "../secret.txt", "start_line": 1, "end_line": 20}),
        ("read_repo_file_safe", {"rel_path": ".git/config", "start_line": 1, "end_line": 20}),
        ("propose_file_patch", {"rel_path": "python/yq/api.py", "patch": "noop"}),
        ("shell_exec", {"cmd": "dir"}),
    ],
)
def test_harness_tools_run_blocks_secrets_traversal_and_writes(client, tool_name, args):
    resp = client.post("/api/harness/tools/run", json={"name": tool_name, "args": args})
    assert resp.status_code == 403
    body = resp.json()
    assert body["ok"] is False
    assert body["blocked"] is True
    _assert_no_secrets_leaked(resp.text)


def test_shadow_dry_run_and_live_armed_guard_intact(client):
    r_get = client.get("/api/settings/exchange")
    assert r_get.status_code == 200
    _assert_no_secrets_leaked(r_get.text)

    # Attempt LIVE_ARMED without confirmation phrase -> must still be rejected with 400
    r_live = client.post("/api/settings/exchange", json={"mode": "LIVE_ARMED"})
    assert r_live.status_code == 400


def test_desktop_ui_contains_phase24_panels():
    html = (REPO_ROOT / "desktop" / "index.html").read_text(encoding="utf-8")
    js = (REPO_ROOT / "desktop" / "app.js").read_text(encoding="utf-8")

    # Challenge Math Lab inside Arena
    assert 'id="challenge-lab-card"' in html
    assert 'id="ch-preset-1k"' in html
    assert 'id="ch-preset-5k"' in html
    assert 'id="ch-preset-50k"' in html
    assert 'id="ch-analyze-btn"' in html
    assert "/api/challenge/analyze" in js

    # Top 15 Multi-Venue L1/L2 Matrix & Signal Engine v2 Catalog
    assert 'id="world-top15-card"' in html
    assert "L1 / L2_AGGREGATED ONLY · NO L3" in html
    assert 'id="signals-v2-card"' in html
    assert "/api/world/top15" in js
    assert "/api/signals/v2/catalog" in js

    # Clean-Room Agent Tools card
    assert 'id="harness-tools-card"' in html
    assert 'id="htool-select"' in html
    assert 'id="htool-run"' in html
    assert "/api/harness/tools" in js
    assert "/api/harness/tools/run" in js
