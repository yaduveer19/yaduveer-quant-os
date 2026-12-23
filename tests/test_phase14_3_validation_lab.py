"""Phase 14.3 - validation lab tests."""
from __future__ import annotations
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from yq.research.orderflow_backtest import (
    simulate_orderflow_signals, drawdown_analysis, block_bootstrap_ci,
    permutation_test_mean, evaluate_statistical_validation,
    make_walk_forward_folds, classify_strategy_status,
    simulate_portfolio_signals, OrderFlowExecutionConfig,
    baseline_signal_fn, run_baseline_backtest,
    DEFAULT_COST_GRID, DEFAULT_PROMOTION_GATES,
    STRATEGY_IDS, PROMOTION_STATUSES,
    VALIDATION_ENGINE_VERSION, BACKTEST_ENGINE_VERSION,
    PROMOTION_FRAMEWORK_VERSION, WALK_FORWARD_VERSION,
)

def test_execution_config_defaults():
    cfg = OrderFlowExecutionConfig()
    assert cfg.starting_equity == 1000.0
    assert cfg.taker_fee_bps == 5.0
    assert cfg.maker_fee_bps == 2.0
    assert cfg.max_leverage == 2.0
    assert cfg.label == "HISTORICAL - NOT LIVE"

def test_promotion_statuses():
    from yq.research.orderflow_backtest import PROMOTION_STATUSES
    assert "INSUFFICIENT_DATA" in PROMOTION_STATUSES
    assert "PAPER_ELIGIBLE" in PROMOTION_STATUSES
    assert len(PROMOTION_STATUSES) == 7

def test_strategy_ids_count():
    from yq.research.orderflow_backtest import STRATEGY_IDS
    assert len(STRATEGY_IDS) == 12

def test_default_cost_grid():
    assert len(DEFAULT_COST_GRID) == 4
    labels = [c["label"] for c in DEFAULT_COST_GRID]
    assert "low" in labels
    assert "base" in labels
    assert "high" in labels
    assert "stress" in labels

def test_default_promotion_gates():
    assert DEFAULT_PROMOTION_GATES["min_trades"] == 100
    assert DEFAULT_PROMOTION_GATES["min_dsr"] == 0.95
    assert DEFAULT_PROMOTION_GATES["max_pbo"] == 0.50

def test_simulate_empty_bars():
    result = simulate_orderflow_signals([], [], None)
    assert result["ok"] is True
    assert len(result["trades"]) == 0

def test_classify_insufficient_data():
    evidence = {
        "trades": 5, "independent_observations": 5, "folds": 0,
        "oos_trades": 0, "net_expectancy_usd": 0.0, "profit_factor_net": 1.0,
        "max_drawdown_pct": 0.0, "cost_sensitivity_positive": False,
        "oos_positive": False, "data_quality_ok": False,
        "dsr": 0.0, "pbo": 1.0, "oos_degradation_pct": 100.0,
        "min_required_feature_coverage": 0.99, "required_feature_coverage": 0.0,
        "sufficient_data": False,
    }
    result = classify_strategy_status(evidence)
    assert result["status"] == "INSUFFICIENT_DATA"

def test_classify_paper_eligible():
    evidence = {
        "trades": 500, "independent_observations": 500, "folds": 5,
        "oos_trades": 400, "net_expectancy_usd": 0.1, "profit_factor_net": 1.5,
        "max_drawdown_pct": 5.0, "cost_sensitivity_positive": True,
        "oos_positive": True, "data_quality_ok": True, "net_positive": True,
        "dsr": 0.99, "pbo": 0.1, "oos_degradation_pct": 10.0,
        "min_required_feature_coverage": 0.99, "required_feature_coverage": 1.0,
        "sufficient_data": True,
    }
    result = classify_strategy_status(evidence)
    assert result["status"] == "PAPER_ELIGIBLE"

def test_block_bootstrap_insufficient():
    result = block_bootstrap_ci([1.0, 2.0, 3.0])
    assert result["ok"] is False
    assert result["reason"] == "INSUFFICIENT_SAMPLES"

def test_permutation_insufficient():
    result = permutation_test_mean([1.0, 2.0])
    assert result["ok"] is False

def test_stat_validation_insufficient():
    result = evaluate_statistical_validation([], [])
    assert result["status"] == "INSUFFICIENT_DATA"
    assert result["trades"] == 0

def test_walk_forward_insufficient():
    result = make_walk_forward_folds(10, None, n_folds=3, min_train_obs=20)
    assert result["ok"] is False

def test_walk_forward_valid():
    result = make_walk_forward_folds(60, list(range(60)), n_folds=4, min_train_obs=20, purge=1, embargo=1)
    assert result["ok"] is True
    assert result["n_folds"] == 4

def test_drawdown_empty():
    result = drawdown_analysis([], starting_equity=1000.0)
    assert result["ok"] is True
    assert result["max_drawdown_pct"] == 0.0

def test_evidence_json_exists():
    evidence_path = Path(__file__).resolve().parents[1] / "reports" / "phase14_3" / "evidence.json"
    assert evidence_path.exists()
    with open(evidence_path) as f:
        data = json.load(f)
    assert data["honest_answer"]["answer"] == "INSUFFICIENT_DATA"
    assert len(data["strategy_ids"]) == 12

def test_status_json_exists():
    status_path = Path(__file__).resolve().parents[1] / "reports" / "phase14_3" / "PHASE14_3_STATUS.json"
    assert status_path.exists()
    with open(status_path) as f:
        data = json.load(f)
    assert data["status"] == "INSUFFICIENT_DATA"

def test_portfolio_empty():
    result = simulate_portfolio_signals({}, {}, OrderFlowExecutionConfig())
    assert result["ok"] is False

def test_baseline_signal_fn():
    fn = baseline_signal_fn("momentum")
    assert fn is not None

def test_cost_sensitivity_import():
    from yq.research.orderflow_backtest import orderflow_cost_sensitivity
    assert callable(orderflow_cost_sensitivity)

def test_baseline_cost_sensitivity_import():
    from yq.research.orderflow_backtest import baseline_cost_sensitivity
    assert callable(baseline_cost_sensitivity)

def test_baseline_walk_forward_import():
    from yq.research.orderflow_backtest import baseline_walk_forward
    assert callable(baseline_walk_forward)

def test_validation_version():
    from yq.research.orderflow_backtest import VALIDATION_ENGINE_VERSION
    assert VALIDATION_ENGINE_VERSION == "of_validation_v1"

def test_backtest_version():
    from yq.research.orderflow_backtest import BACKTEST_ENGINE_VERSION
    assert BACKTEST_ENGINE_VERSION == "orderflow_event_bt_v1"

def test_promotion_version():
    from yq.research.orderflow_backtest import PROMOTION_FRAMEWORK_VERSION
    assert PROMOTION_FRAMEWORK_VERSION == "phase14_3_promotion_v1"

def test_walk_forward_version():
    from yq.research.orderflow_backtest import WALK_FORWARD_VERSION
    assert WALK_FORWARD_VERSION == "walk_forward_v1"

def test_classify_insufficient_trades():
    evidence = {
        "trades": 1, "independent_observations": 1, "folds": 0,
        "oos_trades": 0, "net_expectancy_usd": 0.0, "profit_factor_net": 1.0,
        "max_drawdown_pct": 0.0, "cost_sensitivity_positive": True,
        "oos_positive": True, "data_quality_ok": True, "net_positive": True,
        "dsr": 0.99, "pbo": 0.1, "oos_degradation_pct": 1.0,
        "min_required_feature_coverage": 0.99, "required_feature_coverage": 1.0,
        "sufficient_data": True,
    }
    result = classify_strategy_status(evidence)
    assert result["status"] == "INSUFFICIENT_DATA"

def test_classify_rejected_no_edge():
    evidence = {
        "trades": 500, "independent_observations": 500, "folds": 5,
        "oos_trades": 400, "net_expectancy_usd": -0.05, "profit_factor_net": 0.8,
        "max_drawdown_pct": 10.0, "cost_sensitivity_positive": True,
        "oos_positive": True, "data_quality_ok": True, "net_positive": True,
        "dsr": 0.99, "pbo": 0.1, "oos_degradation_pct": 1.0,
        "min_required_feature_coverage": 0.99, "required_feature_coverage": 1.0,
        "sufficient_data": True,
    }
    result = classify_strategy_status(evidence)
    assert result["status"] == "REJECTED_NO_EDGE"

def test_classify_overfit_dsr():
    evidence = {
        "trades": 500, "independent_observations": 500, "folds": 5,
        "oos_trades": 400, "net_expectancy_usd": 0.1, "profit_factor_net": 1.5,
        "max_drawdown_pct": 5.0, "cost_sensitivity_positive": True,
        "oos_positive": True, "data_quality_ok": True, "net_positive": True,
        "dsr": 0.5, "pbo": 0.1, "oos_degradation_pct": 1.0,
        "min_required_feature_coverage": 0.99, "required_feature_coverage": 1.0,
        "sufficient_data": True,
    }
    result = classify_strategy_status(evidence)
    assert result["status"] == "OVERFIT_WARNING"

def test_classify_oos_review():
    evidence = {
        "trades": 500, "independent_observations": 500, "folds": 5,
        "oos_trades": 400, "net_expectancy_usd": 0.1, "profit_factor_net": 1.5,
        "max_drawdown_pct": 5.0, "cost_sensitivity_positive": True,
        "oos_positive": False, "data_quality_ok": True, "net_positive": True,
        "dsr": 0.99, "pbo": 0.1, "oos_degradation_pct": 1.0,
        "min_required_feature_coverage": 0.99, "required_feature_coverage": 1.0,
        "sufficient_data": True,
    }
    result = classify_strategy_status(evidence)
    assert result["status"] == "OUT_OF_SAMPLE_REVIEW"

def test_classify_research_only():
    evidence = {
        "trades": 500, "independent_observations": 500, "folds": 5,
        "oos_trades": 400, "net_expectancy_usd": 0.1, "profit_factor_net": 1.5,
        "max_drawdown_pct": 3.0, "cost_sensitivity_positive": True,
        "oos_positive": True, "data_quality_ok": False, "net_positive": True,
        "dsr": 0.99, "pbo": 0.1, "oos_degradation_pct": 1.0,
        "min_required_feature_coverage": 0.99, "required_feature_coverage": 1.0,
        "sufficient_data": True,
    }
    result = classify_strategy_status(evidence)
    assert result["status"] == "RESEARCH_ONLY"
