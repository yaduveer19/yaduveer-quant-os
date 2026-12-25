"""Phase 24 tests — Sentiment Guard, Clean-Room Tools, and Autopilot Loop upgrades.

All tests are offline-safe and do not touch secrets or weaken safety guards.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import pytest

from yq.harness.sentiment_guard import (
    ACTION_EMERGENCY_EXIT,
    ACTION_HOLD,
    ACTION_TIGHTEN_SL,
    SENTIMENT_REVERSAL_EXIT,
    SEVERITY_CRITICAL,
    SEVERITY_INFO,
    SEVERITY_WARN,
    compute_dynamic_atr_sl_tp,
    evaluate_position_health,
    tighten_stop_monotonic,
)
from yq.harness.clean_room_tools import (
    list_available_tools,
    list_repo_files,
    read_repo_file_safe,
    redact_secrets,
    repo_health_summary,
    run_tool,
)
from yq.harness.autopilot_loop import (
    CANONICAL_6,
    HarnessAutopilotLoop,
    load_autopilot_universe,
)
from yq.execution.ccxt_executor import LiveExecutionBlockedError, UnifiedExecutionEngine


def _make_snapshot(
    symbol: str = "BTCUSDT",
    last: float = 100000.0,
    fgi: float = 55.0,
    spread_bps: float = 2.0,
    funding_rate: float = 0.0001,
    bybit_last: float | None = None,
    ofi_zscore: float = 0.2,
    microprice_skew_bps: float = 0.3,
    queue_imbalance: float = 0.1,
) -> dict:
    return {
        "symbols": {
            symbol: {
                "binance": {
                    "last": last,
                    "bid_ask_spread_bps": spread_bps,
                    "funding_rate": funding_rate,
                },
                "bybit": {
                    "last": bybit_last if bybit_last is not None else last,
                    "bid_ask_spread_bps": spread_bps,
                    "funding_rate": funding_rate,
                },
                "microstructure": {
                    "available": True,
                    "ofi_zscore": ofi_zscore,
                    "microprice_skew_bps": microprice_skew_bps,
                    "queue_imbalance": queue_imbalance,
                },
            }
        },
        "global": {
            "fear_greed_index": fgi,
        },
    }


class TestSentimentGuard:
    def test_healthy_position_holds(self):
        pos = {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "entry_price": 100000.0,
            "stop_loss": 99000.0,
            "entry_fgi": 55.0,
            "entry_funding_rate": 0.0001,
        }
        snap = _make_snapshot()
        v = evaluate_position_health(pos, snap)
        assert v.action == ACTION_HOLD
        assert v.severity == SEVERITY_INFO
        assert v.reasons == []
        assert v.suggested_sl == 99000.0
        assert isinstance(v.timestamp_ms, int)

    def test_sentiment_flip_triggers_emergency_exit_long(self):
        pos = {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "entry_price": 100000.0,
            "stop_loss": 99000.0,
            "entry_fgi": 65.0,
        }
        snap = _make_snapshot(fgi=35.0)  # 30-point abrupt drop
        v = evaluate_position_health(pos, snap)
        assert v.action == ACTION_EMERGENCY_EXIT
        assert v.severity == SEVERITY_CRITICAL
        assert any("SENTIMENT_ABRUPT_DROP" in r for r in v.reasons)

    def test_sentiment_extreme_greed_exits_short(self):
        pos = {
            "symbol": "BTCUSDT",
            "side": "SELL",
            "entry_price": 100000.0,
            "stop_loss": 101000.0,
            "entry_fgi": 55.0,
        }
        snap = _make_snapshot(fgi=85.0)
        v = evaluate_position_health(pos, snap)
        assert v.action == ACTION_EMERGENCY_EXIT
        assert any("SENTIMENT_EXTREME_GREED" in r for r in v.reasons)

    def test_funding_flip_triggers_emergency_exit(self):
        pos = {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "entry_price": 100000.0,
            "stop_loss": 99000.0,
            "entry_funding_rate": -0.0002,
        }
        snap = _make_snapshot(funding_rate=0.0012)
        v = evaluate_position_health(pos, snap)
        assert v.action == ACTION_EMERGENCY_EXIT
        assert any("FUNDING_FLIP_AGAINST_LONG" in r for r in v.reasons)

    def test_funding_flip_triggers_emergency_exit_short(self):
        pos = {
            "symbol": "BTCUSDT",
            "side": "SELL",
            "entry_price": 100000.0,
            "stop_loss": 101000.0,
            "entry_funding_rate": 0.0003,
        }
        snap = _make_snapshot(funding_rate=-0.0012)
        v = evaluate_position_health(pos, snap)
        assert v.action == ACTION_EMERGENCY_EXIT
        assert any("FUNDING_FLIP_AGAINST_SHORT" in r for r in v.reasons)

    def test_wide_spread_and_divergence_and_ofi_reversal(self):
        pos = {"symbol": "BTCUSDT", "side": "BUY", "entry_price": 100000.0, "stop_loss": 99000.0}
        snap_sp = _make_snapshot(spread_bps=25.0)
        assert evaluate_position_health(pos, snap_sp).action == ACTION_EMERGENCY_EXIT

        snap_div = _make_snapshot(last=100000.0, bybit_last=100800.0)  # ~80 bps divergence
        v_div = evaluate_position_health(pos, snap_div)
        assert v_div.action == ACTION_EMERGENCY_EXIT
        assert any("VENUE_DIVERGENCE_SPIKE" in r for r in v_div.reasons)

        snap_ofi = _make_snapshot(ofi_zscore=-2.5, microprice_skew_bps=-3.0, queue_imbalance=-0.7)
        v_ofi = evaluate_position_health(pos, snap_ofi)
        assert v_ofi.action == ACTION_EMERGENCY_EXIT
        assert any("OFI_REVERSAL_EXIT" in r for r in v_ofi.reasons)
        assert any("MICROPRICE_REVERSAL_EXIT" in r for r in v_ofi.reasons)
        assert any("QUEUE_IMBALANCE_REVERSAL_EXIT" in r for r in v_ofi.reasons)

    def test_critic_veto_and_opposite_brain_flip_exit(self):
        pos = {"symbol": "BTCUSDT", "side": "BUY", "entry_price": 100000.0, "stop_loss": 99000.0}
        snap = _make_snapshot()
        decision_veto = {
            "llm_decision": {"action": "LONG", "confidence": 0.80},
            "critic": {"approved": False, "verdict": "VETO", "reasons": ["WEAK_RR:1.20<2.00"]},
        }
        v1 = evaluate_position_health(pos, snap, decision=decision_veto)
        assert v1.action == ACTION_EMERGENCY_EXIT
        assert any("CRITIC_VETO" in r for r in v1.reasons)

        decision_flip = {
            "llm_decision": {"action": "SHORT", "confidence": 0.82},
            "critic": {"approved": True, "verdict": "APPROVED", "reasons": []},
        }
        v2 = evaluate_position_health(pos, snap, decision=decision_flip)
        assert v2.action == ACTION_EMERGENCY_EXIT
        assert any("BRAIN_OPPOSITE_FLIP" in r for r in v2.reasons)

    def test_monotonic_sl_tightening_never_loosens(self):
        # LONG: suggested SL must be >= existing SL
        pos_long = {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "entry_price": 100000.0,
            "stop_loss": 99000.0,
        }
        snap_warn = _make_snapshot(spread_bps=16.0)
        v_long = evaluate_position_health(pos_long, snap_warn)
        assert v_long.action == ACTION_TIGHTEN_SL
        assert v_long.severity == SEVERITY_WARN
        assert v_long.suggested_sl is not None
        assert v_long.suggested_sl > pos_long["stop_loss"]

        # Even if mark is already below existing stop, never loosen below existing SL
        assert tighten_stop_monotonic("BUY", 98500.0, 99000.0) == 99000.0

        # SHORT: suggested SL must be <= existing SL
        pos_short = {
            "symbol": "BTCUSDT",
            "side": "SELL",
            "entry_price": 100000.0,
            "stop_loss": 101000.0,
        }
        v_short = evaluate_position_health(pos_short, snap_warn)
        assert v_short.action == ACTION_TIGHTEN_SL
        assert v_short.suggested_sl is not None
        assert v_short.suggested_sl < pos_short["stop_loss"]

        # Even if mark is already above existing stop, never loosen above existing SL
        assert tighten_stop_monotonic("SELL", 101500.0, 101000.0) == 101000.0

    def test_dynamic_atr_sl_tp_always_positive(self):
        sl, tp = compute_dynamic_atr_sl_tp(0.0, 0.0, atr_bps=80.0, sl_atr_mult=1.5, min_rr=2.0)
        assert sl == 120.0
        assert tp >= sl * 2.0


class TestCleanRoomTools:
    def test_blocks_path_traversal_and_secret_files(self):
        for bad_path in (
            "../secret.txt",
            "python/../../config/local_secrets.json",
            "config/local_secrets.json",
            ".env",
            ".env.local",
            ".git/config",
            "config/local.json",
            "/etc/passwd",
            "C:\\Windows\\System32\\drivers\\etc\\hosts",
            "certs/server.pem",
        ):
            res = read_repo_file_safe(bad_path)
            assert res["ok"] is False, f"Expected block for {bad_path}"
            assert res["blocked"] is True

        for bad_dir in ("..", ".git", "config/..", "/tmp"):
            res = list_repo_files(bad_dir)
            assert res["ok"] is False, f"Expected dir block for {bad_dir}"
            assert res["blocked"] is True

    def test_list_repo_files_excludes_secrets_and_git(self):
        res = list_repo_files("config", limit=100)
        assert res["ok"] is True
        joined = "\n".join(res["files"]).lower()
        assert "local_secrets.json" not in joined
        assert ".env" not in joined
        assert ".git/" not in joined

    def test_read_repo_file_safe_works_and_redacts_secrets(self):
        res = read_repo_file_safe("python/yq/harness/sentiment_guard.py", 1, 20)
        assert res["ok"] is True
        assert res["read_only"] is True
        assert "Sentiment-Reversal" in res["content"]

        fake_sk = "sk-proj-" + "a1B2c3D4e5F6g7H8i9J0"
        fake_url = "https://user:supersecretpass@example.com/repo.git"
        redacted, count = redact_secrets(f'token="{fake_sk}" url="{fake_url}"')
        assert fake_sk not in redacted
        assert "supersecretpass" not in redacted
        assert count >= 2

    def test_repo_health_summary_has_no_remote_credentials(self):
        summary = repo_health_summary()
        assert summary["ok"] is True
        assert summary["read_only"] is True
        assert summary["governance"]["shell_execution_enabled"] is False
        serialized = json.dumps(summary)
        assert "https://" not in serialized
        assert "local_secrets" not in serialized

    def test_tool_registry_allowlist_and_approval_required(self):
        tools = list_available_tools()
        names = {t["name"] for t in tools}
        assert {"list_repo_files", "read_repo_file_safe", "repo_health_summary", "propose_file_patch"} <= names

        # Mutating proposal requires approval and is blocked
        mut = run_tool("propose_file_patch", {"rel_path": "README.md", "summary": "edit"})
        assert mut["ok"] is False
        assert mut["approval_required"] is True

        # Unknown / shell-like tools are strictly rejected
        bad = run_tool("run_shell", {"cmd": "whoami"})
        assert bad["ok"] is False
        assert bad["blocked"] is True

        # Read-only allowed tool dispatches cleanly
        ok = run_tool("list_repo_files", {"subdir": "python/yq/harness", "limit": 20})
        assert ok["ok"] is True
        assert ok["read_only"] is True
        assert ok["approval_required"] is False


class TestAutopilotGuardIntegration:
    def test_load_autopilot_universe_reads_top15_or_fallback(self, tmp_path):
        default_syms = load_autopilot_universe(include_disabled=False)
        assert len(default_syms) >= 6
        all_syms = load_autopilot_universe(include_disabled=True)
        assert len(all_syms) >= len(default_syms)

        # Missing file falls back safely to CANONICAL_6
        fallback = load_autopilot_universe(config_path=tmp_path / "missing.json")
        assert fallback == CANONICAL_6

    def test_autopilot_emergency_exit_and_sl_tighten(self, tmp_path):
        engine = UnifiedExecutionEngine(mode="SHADOW_DRY_RUN", data_dir=str(tmp_path))
        brain = MagicMock()
        brain.evaluate.return_value = {
            "llm_decision": {"action": "FLAT", "confidence": 0.1, "scenario": "SCENARIO_RISK_OFF_CHOP"},
            "critic": {"approved": True, "verdict": "APPROVED", "reasons": []},
        }
        ap = HarnessAutopilotLoop(
            interval_seconds=5,
            symbols=["BTCUSDT"],
            data_dir=str(tmp_path),
            engine=engine,
            brain=brain,
        )
        assert ap.engine.mode == "SHADOW_DRY_RUN"

        # Seed an open LONG position (simulate existing position in engine too)
        ap._positions["BTCUSDT"] = {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "action": "LONG",
            "quantity": 0.001,
            "entry_price": 100000.0,
            "stop_loss": 99000.0,
            "take_profit": 103000.0,
            "entry_fgi": 65.0,
            "entry_funding_rate": -0.0001,
        }
        engine._positions["BTCUSDT"] = 0.001

        # 1. Warning spread tightens SL monotonically (never loosens)
        warn_snap = _make_snapshot(last=100000.0, fgi=60.0, spread_bps=16.0, funding_rate=0.0001)
        events_warn = []
        ap._manage_exits(warn_snap, {}, events_warn)
        assert "BTCUSDT" in ap._positions
        assert ap._positions["BTCUSDT"]["stop_loss"] > 99000.0
        assert any(e.get("type") == "guard_tighten_sl" for e in events_warn)

        # 2. Sentiment reversal triggers clean SENTIMENT_REVERSAL_EXIT (mock ccxt ticker for offline speed)
        exit_snap = _make_snapshot(last=100000.0, fgi=30.0, spread_bps=2.0, funding_rate=0.0001)
        events_exit = []
        fake_ex = MagicMock()
        fake_ex.fetch_ticker.return_value = {"bid": 99990.0, "ask": 100010.0, "last": 100000.0}
        with patch("yq.execution.ccxt_executor.ccxt.binance", return_value=fake_ex):
            ap._manage_exits(exit_snap, {}, events_exit)
        assert "BTCUSDT" not in ap._positions
        assert any(
            e.get("type") == "exit" and e.get("reason") == SENTIMENT_REVERSAL_EXIT
            for e in events_exit
        )

    def test_autopilot_critic_veto_in_cycle_closes_position(self, tmp_path):
        engine = UnifiedExecutionEngine(mode="SHADOW_DRY_RUN", data_dir=str(tmp_path))
        brain = MagicMock()
        brain.evaluate.return_value = {
            "llm_decision": {"action": "LONG", "confidence": 0.75, "scenario": "SCENARIO_TREND_BREAKOUT"},
            "critic": {"approved": False, "verdict": "VETO", "reasons": ["FUNDING_TRAP:0.00200"]},
        }
        ap = HarnessAutopilotLoop(
            interval_seconds=5,
            symbols=["BTCUSDT"],
            data_dir=str(tmp_path),
            engine=engine,
            brain=brain,
        )
        ap._positions["BTCUSDT"] = {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "action": "LONG",
            "quantity": 0.001,
            "entry_price": 100000.0,
            "stop_loss": 99000.0,
            "take_profit": 103000.0,
            "entry_fgi": 55.0,
            "entry_funding_rate": 0.0001,
        }
        engine._positions["BTCUSDT"] = 0.001

        snap = _make_snapshot(last=100000.0, fgi=55.0, spread_bps=2.0, funding_rate=0.0001)
        fake_ex = MagicMock()
        fake_ex.fetch_ticker.return_value = {"bid": 99990.0, "ask": 100010.0, "last": 100000.0}
        with patch("yq.harness.autopilot_loop.build_unified_snapshot", return_value=snap), \
             patch("yq.harness.autopilot_loop.fetch_recent_ohlcv", return_value=[]), \
             patch("yq.execution.ccxt_executor.ccxt.binance", return_value=fake_ex):
            res = ap.run_once()

        assert res["ok"] is True
        assert "BTCUSDT" not in ap._positions
        assert any(
            e.get("type") == "exit" and e.get("reason") == SENTIMENT_REVERSAL_EXIT
            for e in res["events"]
        )

    def test_live_armed_still_blocked(self, tmp_path):
        with pytest.raises(LiveExecutionBlockedError):
            UnifiedExecutionEngine(mode="LIVE_ARMED", data_dir=str(tmp_path))
