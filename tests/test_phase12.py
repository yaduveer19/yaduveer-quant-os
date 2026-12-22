"""Phase 12 — Triple Mission Quant Intelligence tests."""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from yq.mission_engine import TripleMissionManager
from yq.mission_engine.fx_conversion import FXConverter, FX_UNAVAILABLE
from yq.mission_engine.capital_mathematics import (
    validate_required_return,
    compute_required_daily_return,
    compute_required_per_trade_return,
    compute_starting_capital_usd,
    compute_fees_estimate,
    compute_slippage_estimate,
    test_zero_capital,
    test_negative_capital,
    test_zero_target,
    test_invalid_duration,
    test_invalid_trade_count,
    test_missing_fx_rate,
    test_extremely_large_target,
    test_floating_point_precision,
    test_fee_slippage_calculations,
)
from yq.mission_engine.optimizer import TripleMissionOptimizer
from yq.mission_engine.alpha_research import (
    AlphaResearchPipeline,
    NO_VALIDATED_POSITIVE_EDGE,
    INSUFFICIENT_VALIDATION_DATA,
)
from yq.quant_intelligence import UnifiedIntelligenceEngine


class TestMissionATargetCalculations:
    def test_mission_a_exists(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_a is not None
        assert mgr.mission_a.id == "MISSION_A"

    def test_mission_a_target(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_a.target_usd == 5_000.0

    def test_mission_a_starting_capital_inr(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_a.starting_capital_inr == 1_000.0

    def test_mission_a_starting_capital_usd(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert abs(mgr.mission_a.starting_capital_usd - 12.048192771084338) < 1e-6

    def test_mission_a_status_active(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_a.status == "ACTIVE"


class TestMissionBStagedMilestones:
    def test_mission_b_exists(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_b is not None
        assert mgr.mission_b.id == "MISSION_B"

    def test_mission_b_intermediate_milestone(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_b.intermediate_usd == 5_000.0

    def test_mission_b_final_target(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_b.final_target_usd == 10_000.0

    def test_mission_b_milestone_tracking(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        mgr.update_virtual_capital("MISSION_B", capital_inr=1000.0, capital_usd=5_000.0)
        assert mgr.mission_b.intermediate_reached_timestamp is not None
        assert mgr.mission_b.progress_to_intermediate_pct == 100.0

    def test_mission_b_final_target_tracking(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        mgr.update_virtual_capital("MISSION_B", capital_inr=1000.0, capital_usd=10_000.0)
        assert mgr.mission_b.final_target_achievement_timestamp is not None
        assert mgr.mission_b.progress_to_final_pct == 100.0

    def test_mission_b_progress_to_intermediate(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        mgr.update_virtual_capital("MISSION_B", capital_inr=1000.0, capital_usd=2_500.0)
        assert mgr.mission_b.progress_to_intermediate_pct == 50.0

    def test_mission_b_progress_to_final(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        mgr.update_virtual_capital("MISSION_B", capital_inr=1000.0, capital_usd=5_000.0)
        assert mgr.mission_b.progress_to_final_pct == 50.0


class TestMissionCTargetCalculations:
    def test_mission_c_exists(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_c is not None
        assert mgr.mission_c.id == "MISSION_C"

    def test_mission_c_target(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_c.target_usd == 1_000_000.0

    def test_mission_c_starting_capital_inr(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_c.starting_capital_inr == 1_000.0

    def test_mission_c_progress(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        mgr.update_virtual_capital("MISSION_C", capital_inr=1000.0, capital_usd=100_000.0)
        assert mgr.mission_c.progress_pct == 10.0


class TestSharedStartingCapitalAccounting:
    def test_shared_starting_inr(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.shared_starting_inr == 1_000.0

    def test_all_missions_same_starting_inr(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_a.starting_capital_inr == 1_000.0
        assert mgr.mission_b.starting_capital_inr == 1_000.0
        assert mgr.mission_c.starting_capital_inr == 1_000.0

    def test_all_missions_same_starting_usd(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_a.starting_capital_usd == mgr.mission_b.starting_capital_usd
        assert mgr.mission_b.starting_capital_usd == mgr.mission_c.starting_capital_usd

    def test_not_triple_counted(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.shared_starting_inr == 1_000.0


class TestSeparateVirtualLedgers:
    def test_all_three_missions_active(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        assert mgr.mission_a.status == "ACTIVE"
        assert mgr.mission_b.status == "ACTIVE"
        assert mgr.mission_c.status == "ACTIVE"

    def test_mission_status_report_has_all(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        report = mgr.get_status_report()
        assert "MISSION_A" in report["missions"]
        assert "MISSION_B" in report["missions"]
        assert "MISSION_C" in report["missions"]

    def test_pause_resume_mission(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        result = mgr.pause_mission("MISSION_A")
        assert result["ok"] is True
        assert mgr.mission_a.status == "PAUSED"
        result = mgr.resume_mission("MISSION_A")
        assert result["ok"] is True
        assert mgr.mission_a.status == "ACTIVE"

    def test_complete_mission(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        result = mgr.complete_mission("MISSION_B")
        assert result["ok"] is True
        assert mgr.mission_b.status == "COMPLETED"

    def test_expire_mission(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        result = mgr.expire_mission("MISSION_C")
        assert result["ok"] is True
        assert mgr.mission_c.status == "EXPIRED"

    def test_unknown_mission(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        result = mgr.pause_mission("MISSION_Z")
        assert result["ok"] is False

    def test_get_mission(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        m = mgr.get_mission("MISSION_A")
        assert m is not None
        assert m.id == "MISSION_A"
        m = mgr.get_mission("MISSION_Z")
        assert m is None

    def test_get_all_missions(self):
        mgr = TripleMissionManager(fx_rate=83.0)
        all_m = mgr.get_all_missions()
        assert len(all_m) == 3


class TestFXConversion:
    def test_fx_converter_set_rate(self):
        conv = FXConverter()
        rate = conv.set_rate(83.0, source="manual", provenance="user_provided")
        assert rate.rate == 83.0
        assert rate.source == "manual"

    def test_fx_convert_inr_to_usd(self):
        conv = FXConverter()
        conv.set_rate(83.0)
        result = conv.convert_inr_to_usd(1000.0)
        assert result["status"] == "OK"
        assert abs(result["amount_usd"] - 12.048192771084338) < 1e-6

    def test_fx_rate_unavailable_no_rate(self):
        conv = FXConverter()
        result = conv.convert_inr_to_usd(1000.0)
        assert result["status"] == FX_UNAVAILABLE
        assert result["amount_usd"] is None

    def test_fx_rate_provenance(self):
        conv = FXConverter()
        conv.set_rate(83.0, source="live_api", effective_ts_ms=1000000, provenance="exchange_feed")
        result = conv.convert_inr_to_usd(1000.0)
        assert result["source"] == "live_api"
        assert result["effective_ts_ms"] == 1000000

    def test_fx_invalid_rate(self):
        conv = FXConverter()
        conv.set_rate(0.0)
        result = conv.convert_inr_to_usd(1000.0)
        assert result["status"] == FX_UNAVAILABLE

    def test_fx_rate_to_dict(self):
        conv = FXConverter()
        conv.set_rate(83.0)
        d = conv.to_dict()
        assert "rate" in d
        assert d["rate"]["rate"] == 83.0


class TestDailyCompoundingMath:
    def test_required_daily_return_mission_a(self):
        r = compute_required_daily_return(12.048192771084338, 5_000.0, 10)
        expected = (5000.0 / 12.048192771084338) ** (1.0 / 10) - 1
        assert abs(r - expected) < 1e-9

    def test_required_daily_return_mission_c(self):
        r = compute_required_daily_return(12.048192771084338, 1_000_000.0, 10)
        expected = (1000000.0 / 12.048192771084338) ** (1.0 / 10) - 1
        assert abs(r - expected) < 1e-9

    def test_zero_capital(self):
        result = test_zero_capital()
        assert result["status"] == "ERROR"

    def test_negative_capital(self):
        result = test_negative_capital()
        assert result["status"] == "ERROR"

    def test_zero_target(self):
        result = test_zero_target()
        assert result["status"] == "ERROR"

    def test_invalid_duration(self):
        result = test_invalid_duration()
        assert result["status"] == "ERROR"

    def test_invalid_trade_count(self):
        result = test_invalid_trade_count()
        assert result["status"] == "ERROR"

    def test_missing_fx_rate(self):
        result = test_missing_fx_rate()
        assert result["status"] == "ERROR"

    def test_extremely_large_target(self):
        result = test_extremely_large_target()
        assert result["status"] == "OK"

    def test_floating_point_precision(self):
        result = test_floating_point_precision()
        assert result["status"] == "OK"

    def test_fee_slippage_calculations(self):
        result = test_fee_slippage_calculations()
        assert result["status"] == "OK"
        assert "estimated_fees_usd" in result
        assert "estimated_slippage_usd" in result


class TestPerTradeCompoundingMath:
    def test_required_per_trade_return(self):
        r = compute_required_per_trade_return(12.048192771084338, 5_000.0, 100)
        expected = (5000.0 / 12.048192771084338) ** (1.0 / 100) - 1
        assert abs(r - expected) < 1e-9

    def test_per_trade_zero_capital(self):
        r = compute_required_per_trade_return(0, 5_000.0, 100)
        assert r == 0.0

    def test_per_trade_zero_trades(self):
        r = compute_required_per_trade_return(12.048192771084338, 5_000.0, 0)
        assert r == 0.0

    def test_validate_required_return_ok(self):
        result = validate_required_return(
            starting_capital_inr=1000.0,
            target_capital_usd=5_000.0,
            n_days=10,
            n_trades=100,
            inr_per_usd=83.0,
        )
        assert result["status"] == "OK"
        assert "required_daily_return" in result
        assert "required_per_trade_return" in result
        assert "required_hourly_return" in result
        assert "estimated_fees_usd" in result
        assert "estimated_slippage_usd" in result
        assert "estimated_funding_usd" in result
        assert "estimated_market_impact_usd" in result
        assert "net_required_return_pct" in result

    def test_validate_required_return_zero_capital(self):
        result = validate_required_return(starting_capital_inr=0, target_capital_usd=5_000.0, n_days=10)
        assert result["status"] == "ERROR"

    def test_validate_required_return_zero_target(self):
        result = validate_required_return(starting_capital_inr=1000.0, target_capital_usd=0, n_days=10)
        assert result["status"] == "ERROR"

    def test_validate_required_return_invalid_duration(self):
        result = validate_required_return(starting_capital_inr=1000.0, target_capital_usd=5_000.0, n_days=0)
        assert result["status"] == "ERROR"

    def test_validate_required_return_invalid_trade_count(self):
        result = validate_required_return(starting_capital_inr=1000.0, target_capital_usd=5_000.0, n_trades=-5)
        assert result["status"] == "ERROR"

    def test_validate_required_return_missing_fx(self):
        result = validate_required_return(starting_capital_inr=1000.0, target_capital_usd=5_000.0, inr_per_usd=None)
        assert result["status"] in ("OK", "ERROR")

    def test_validate_required_return_large_target(self):
        result = validate_required_return(starting_capital_inr=1000.0, target_capital_usd=1_000_000_000, n_days=10)
        assert result["status"] == "OK"

    def test_validate_required_return_floating_point(self):
        result = validate_required_return(starting_capital_inr=1000.0, target_capital_usd=1_000_000.0, n_days=10)
        assert result["status"] == "OK"
        assert isinstance(result["required_daily_return"], float)

    def test_starting_capital_usd(self):
        usd = compute_starting_capital_usd(1000.0, 83.0)
        assert abs(usd - 12.048192771084338) < 1e-6

    def test_fees_estimate(self):
        fees = compute_fees_estimate(100, 10.0)
        assert fees > 0

    def test_slippage_estimate(self):
        slippage = compute_slippage_estimate(100, 4.0)
        assert slippage > 0
