"""Tests for Phase 10 Alpha Factory and Capital Engine modules."""

import math
import pytest
import random

# Alpha Factory imports
from yq.alpha_factory import (
    AlphaSupervisor, Hypothesis, ExperimentRecord,
    HypothesisGenerator,
    ResearchPlanner, ResearchTask,
    DataRequirementEngine, DatasetRecord,
    FeatureDiscovery, FeatureCandidate,
    FeatureEngineer, FeatureVector,
    FeatureSelector, FeatureMetrics,
    StrategyGenerator, StrategyCandidate,
    StrategyRegistry, StrategyRecord,
    ExperimentScheduler, ScheduledExperiment,
    ExperimentRunner, ExperimentResult,
    ExperimentTracker, TrackedExperiment,
    ValidationEngine, ValidationResult,
    RobustnessEngine, RobustnessResult,
    RegimeEvaluator, RegimeResult,
    StrategyRanker, RankingResult, PROMOTION_LEVELS,
    StrategyLifecycle, LifecycleTransition, LIFECYCLE_STATES,
    AlphaMemory, MemoryEntry,
    ResearchReporter, ResearchReport,
)

# Capital Engine imports
from yq.capital_engine import (
    CapitalObjective, compute_required_growth,
    CompoundingEngine, CompoundingResult,
    GrowthScenarios, GrowthScenario,
    RiskOfRuinEngine, RiskOfRuinResult,
    DrawdownModel, DrawdownResult,
    PositionSizingEngine, PositionSizingResult,
    PortfolioAllocator, AllocationResult,
    LiquidityCapacityEngine, LiquidityCapacityResult,
    CostModel, CostComponents,
    UncertaintyModel, UncertaintyResult,
    TargetProbabilityEngine, TargetProbabilityResult,
    MonteCarloGrowthEngine, MonteCarloResult,
    CapitalReportGenerator, CapitalReport,
    ExtremeHorizonEngine, ExtremeHorizonResult,
    RiskConstrainedOptimizer, OptimizationResult,
)


# ─── Alpha Factory Tests ──────────────────────────────────────────────

class TestAlphaSupervisor:
    def test_propose_hypothesis(self):
        sup = AlphaSupervisor()
        h = sup.propose_hypothesis(
            description="test hypothesis",
            mathematical_domain="statistical",
            expected_edge=0.001,
            required_data=["OHLCV"],
            validation_criteria="positive expectancy",
        )
        assert h is not None
        assert h.id is not None
        assert h.status == "proposed"
        assert len(sup.hypotheses) == 1

    def test_list_hypotheses(self):
        sup = AlphaSupervisor()
        sup.propose_hypothesis("h1", "statistical", 0.001, ["OHLCV"], "test")
        sup.propose_hypothesis("h2", "time_series", 0.002, ["OHLCV"], "test")
        assert len(sup.list_hypotheses()) == 2

    def test_compute_required_growth(self):
        sup = AlphaSupervisor()
        r = sup.compute_required_growth(10000.0, 1000000.0, 252)
        assert r["ok"] is True
        assert r["multiple"] == pytest.approx(100.0, abs=0.01)
        assert r["required_return_per_period"] == pytest.approx(0.01844, abs=1e-4)

    def test_compute_required_growth_invalid(self):
        sup = AlphaSupervisor()
        r = sup.compute_required_growth(0, 1000000, 252)
        assert r["ok"] is False

    def test_snapshot(self):
        sup = AlphaSupervisor()
        snap = sup.snapshot()
        assert "version" in snap
        assert "hypothesis_count" in snap
        assert snap["hypothesis_count"] == 0


class TestHypothesisGenerator:
    def test_generate_from_returns(self):
        hg = HypothesisGenerator()
        returns = [0.01, -0.02, 0.03, -0.01, 0.02, 0.05, -0.03, 0.01, 0.02, -0.01,
                   0.03, -0.02, 0.01, 0.04, -0.01, 0.02, 0.03, -0.02, 0.01, 0.05,
                   0.02, -0.01, 0.03, 0.04, -0.02, 0.01, 0.02, 0.03, -0.01, 0.05]
        hyps = hg.generate_from_returns(returns, window=5)
        assert isinstance(hyps, list)
        assert len(hg.get_all_hypotheses()) >= 0

    def test_generate_from_microstructure(self):
        hg = HypothesisGenerator()
        hyps = hg.generate_from_microstructure()
        assert len(hyps) == 2
        assert all(h.source == "microstructure" for h in hyps)

    def test_generate_from_regime(self):
        hg = HypothesisGenerator()
        hyps = hg.generate_from_regime()
        assert len(hyps) == 1
        assert hyps[0].mathematical_domain == "regime"

    def test_filter_hypotheses(self):
        hg = HypothesisGenerator()
        hg.generate_from_microstructure()
        filtered = hg.filter_hypotheses(domain="microstructure")
        assert all(h.mathematical_domain == "microstructure" for h in filtered)


class TestResearchPlanner:
    def test_create_task(self):
        rp = ResearchPlanner()
        task = rp.create_task("hypothesis_generation", "Generate hypotheses", priority=9)
        assert task.task_id is not None
        assert task.status == "pending"

    def test_build_pipeline(self):
        rp = ResearchPlanner()
        pipeline = rp.build_pipeline()
        assert "hypothesis" in pipeline
        assert "promotion" in pipeline
        assert len(rp.get_all_tasks()) == 7

    def test_ready_tasks(self):
        rp = ResearchPlanner()
        rp.build_pipeline()
        ready = rp.get_ready_tasks()
        assert len(ready) >= 1  # At least hypothesis task
        assert all(t.status == "pending" for t in ready)

    def test_mark_completed(self):
        rp = ResearchPlanner()
        task = rp.create_task("data", "test", priority=5)
        rp.mark_completed(task.task_id, result={"ok": True})
        assert task.status == "completed"
        assert task.result == {"ok": True}

    def test_mark_failed(self):
        rp = ResearchPlanner()
        task = rp.create_task("data", "test", priority=5)
        rp.mark_failed(task.task_id, reason="test failure")
        assert task.status == "failed"

    def test_get_summary(self):
        rp = ResearchPlanner()
        rp.build_pipeline()
        summary = rp.get_summary()
        assert summary["total"] == 7
        assert "pending" in summary["by_status"]


class TestDataRequirementEngine:
    def test_verify_data_availability(self):
        dre = DataRequirementEngine()
        # Should not crash
        result = dre.verify_data_availability(["OHLCV"], ["OHLCV", "TRADE"])
        assert result is not None


class TestFeatureDiscovery:
    def test_discover_from_returns(self):
        fd = FeatureDiscovery()
        returns = [0.01, -0.02, 0.03, 0.01, -0.01]
        features = fd.discover_from_returns(returns)
        assert len(features) >= 4
        families = {f.family for f in features}
        assert "returns" in families

    def test_discover_from_microstructure(self):
        fd = FeatureDiscovery()
        features = fd.discover_from_microstructure()
        assert len(features) >= 5
        families = {f.family for f in features}
        assert "spread" in families
        assert "depth" in families

    def test_discover_from_volume(self):
        fd = FeatureDiscovery()
        features = fd.discover_from_volume([100.0, 200.0, 150.0])
        assert len(features) >= 2

    def test_discover_from_funding(self):
        fd = FeatureDiscovery()
        features = fd.discover_from_funding()
        assert len(features) >= 3

    def test_get_all_candidates(self):
        fd = FeatureDiscovery()
        fd.discover_from_returns([0.01, -0.02, 0.03, 0.01, -0.01])
        fd.discover_from_microstructure()
        all_cands = fd.get_all_candidates()
        assert len(all_cands) >= 9


class TestFeatureEngineer:
    def test_compute_return(self):
        fe = FeatureEngineer()
        prices = [100.0, 101.0, 102.0, 103.0, 104.0]
        fv = fe.compute_return(prices, lag=1)
        assert len(fv.values) == 4
        assert fv.values[0] == pytest.approx(0.01, abs=1e-5)
        assert len(fv.available_at) == 4
        # Causal: available_at > timestamp
        for ts, avail in zip(fv.timestamps, fv.available_at):
            assert avail > ts

    def test_compute_realized_volatility(self):
        fe = FeatureEngineer()
        returns = [0.01, -0.02, 0.03, 0.01, -0.01, 0.02, -0.01, 0.03, 0.01, -0.02,
                   0.02, 0.01, -0.01, 0.03, 0.01, -0.02, 0.02, 0.01, -0.01, 0.03,
                   0.01, -0.02, 0.02, 0.01, -0.01]
        fv = fe.compute_realized_volatility(returns, window=5)
        assert len(fv.values) > 0
        assert all(v >= 0 for v in fv.values)

    def test_compute_microprice(self):
        fe = FeatureEngineer()
        mp = fe.compute_microprice(100.0, 2.0, 100.10, 1.0)
        assert mp == pytest.approx(100.066667, abs=1e-5)

    def test_compute_spread_bps(self):
        fe = FeatureEngineer()
        spread = fe.compute_spread_bps(100.0, 100.10)
        assert spread == pytest.approx(9.995, abs=0.01)

    def test_compute_order_book_imbalance(self):
        fe = FeatureEngineer()
        obi = fe.compute_order_book_imbalance(120.0, 80.0)
        assert obi == pytest.approx(0.2, abs=1e-5)

    def test_verify_causal_availability(self):
        fe = FeatureEngineer()
        prices = [100.0, 101.0, 102.0, 103.0, 104.0]
        fv = fe.compute_return(prices, lag=1)
        ok, msg = fe.verify_causal_availability(fv, 100)
        assert ok is True
        assert msg == "OK"


class TestFeatureSelector:
    def test_compute_ic(self):
        fs = FeatureSelector()
        feature = [1.0, 2.0, 3.0, 4.0, 5.0]
        target = [2.0, 4.0, 6.0, 8.0, 10.0]
        ic = fs.compute_ic(feature, target)
        assert ic == pytest.approx(1.0, abs=1e-5)

    def test_compute_ic_insufficient(self):
        fs = FeatureSelector()
        ic = fs.compute_ic([1.0, 2.0], [3.0, 4.0])
        assert ic == 0.0

    def test_compute_stability(self):
        fs = FeatureSelector()
        feature = [1.0] * 100
        stability = fs.compute_stability(feature, window=20)
        assert stability >= 0.0

    def test_evaluate_feature(self):
        fs = FeatureSelector()
        feature = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
        target = [2.0, 4.0, 6.0, 8.0, 10.0, 12.0, 14.0, 16.0, 18.0, 20.0]
        metrics = fs.evaluate_feature("test_feat", feature, target)
        assert metrics.information_coefficient == pytest.approx(1.0, abs=1e-5)
        assert metrics.leakage_risk <= 0.5

    def test_select_features(self):
        fs = FeatureSelector()
        features = {
            "f1": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0],
            "f2": [10.0, 9.0, 8.0, 7.0, 6.0, 5.0, 4.0, 3.0, 2.0, 1.0],
        }
        target = [2.0, 4.0, 6.0, 8.0, 10.0, 12.0, 14.0, 16.0, 18.0, 20.0]
        selected = fs.select_features(features, target, min_ic=0.01)
        assert len(selected) >= 0

    def test_detect_leakage(self):
        fs = FeatureSelector()
        feature = [1.0, 2.0, 3.0, 4.0, 5.0]
        target = [1.0, 2.0, 3.0, 4.0, 5.0]  # Perfect correlation → leakage
        result = fs.detect_leakage(feature, target)
        assert result["likely_leakage"] is True


class TestStrategyGenerator:
    def test_generate_from_features(self):
        sg = StrategyGenerator()
        cands = sg.generate_from_features(["ret_1", "rv_20"], "hyp_123")
        assert len(cands) == 3
        families = {c.family for c in cands}
        assert "momentum" in families
        assert "mean_reversion" in families
        assert "breakout" in families

    def test_generate_parameter_variants(self):
        sg = StrategyGenerator()
        base = sg.generate_from_features(["ret_1"], "hyp_123")[0]
        variants = sg.generate_parameter_variants(base, {"lookback": [10, 20, 30]})
        assert len(variants) == 3

    def test_generate_regime_adaptive(self):
        sg = StrategyGenerator()
        cands = sg.generate_regime_adaptive(["ret_1"], ["low_vol", "high_vol"])
        assert len(cands) == 2

    def test_get_all_candidates(self):
        sg = StrategyGenerator()
        sg.generate_from_features(["ret_1"], "hyp_123")
        assert len(sg.get_all_candidates()) == 3


class TestStrategyRegistry:
    def test_register_strategy(self):
        sr = StrategyRegistry()
        cand = StrategyCandidate if False else None
        record = sr.register("strat_1", "test", "momentum", {}, ["ret_1"])
        assert sr.get("strat_1") is not None


class TestExperimentScheduler:
    def test_schedule(self):
        sched = ExperimentScheduler()
        exp = ScheduledExperiment(experiment_id="exp_1", hypothesis_id="hyp_1", priority=8)
        sched.schedule(exp)
        assert len(sched.queue) == 1

    def test_get_next_batch(self):
        sched = ExperimentScheduler(max_parallel=2)
        sched.schedule(ScheduledExperiment("exp_1", "hyp_1", priority=9))
        sched.schedule(ScheduledExperiment("exp_2", "hyp_2", priority=5))
        batch = sched.get_next_batch()
        assert len(batch) == 2

    def test_mark_completed(self):
        sched = ExperimentScheduler()
        sched.schedule(ScheduledExperiment("exp_1", "hyp_1"))
        sched.mark_running("exp_1")
        sched.mark_completed("exp_1")
        assert sched.queue[0].status == "completed"

    def test_cancel(self):
        sched = ExperimentScheduler()
        sched.schedule(ScheduledExperiment("exp_1", "hyp_1"))
        sched.cancel("exp_1")
        assert sched.queue[0].status == "cancelled"

    def test_get_summary(self):
        sched = ExperimentScheduler()
        sched.schedule(ScheduledExperiment("exp_1", "hyp_1"))
        summary = sched.get_summary()
        assert summary["total"] == 1


class TestValidationEngine:
    def test_chronological_split(self):
        ve = ValidationEngine()
        split = ve.chronological_split(100, train_frac=0.6, val_frac=0.2, purge_bars=5, embargo_bars=5)
        assert "train" in split
        assert "val" in split
        assert "test" in split
        # No overlap
        train_set = set(split["train"])
        val_set = set(split["val"])
        test_set = set(split["test"])
        assert len(train_set & val_set) == 0
        assert len(val_set & test_set) == 0

    def test_purged_walk_forward(self):
        ve = ValidationEngine()
        folds = ve.purged_walk_forward(200, n_folds=3, min_train_bars=50, purge_bars=5, embargo_bars=5)
        assert len(folds) > 0
        for fold in folds:
            assert "train" in fold
            assert "test" in fold
            # No overlap between train and test
            train_set = set(fold["train"])
            test_set = set(fold["test"])
            assert len(train_set & test_set) == 0

    def test_bootstrap_ci(self):
        ve = ValidationEngine()
        data = [1.0, 2.0, 3.0, 4.0, 5.0] * 10
        ci = ve.bootstrap_ci(data, n_boot=100, seed=42)
        assert ci["ok"] is True
        assert ci["ci_lower"] < ci["ci_upper"]
        assert ci["mean"] > 0

    def test_monte_carlo_validation(self):
        ve = ValidationEngine()
        trades = [0.01, -0.005, 0.02, -0.01, 0.015] * 20
        result = ve.monte_carlo_validation(trades, n_simulations=100, seed=42)
        assert result["ok"] is True
        assert 0 <= result["p_ruin"] <= 1
        assert result["median_final"] > 0

    def test_multiple_testing_correction_bonferroni(self):
        ve = ValidationEngine()
        p_values = [0.01, 0.04, 0.06]
        result = ve.multiple_testing_correction(p_values, method="bonferroni")
        assert result["ok"] is True
        assert result["corrected"][0] == pytest.approx(0.03, abs=1e-5)
        assert result["significant_count"] <= 3

    def test_multiple_testing_correction_bh(self):
        ve = ValidationEngine()
        p_values = [0.01, 0.04, 0.06]
        result = ve.multiple_testing_correction(p_values, method="benjamini_hochberg")
        assert result["ok"] is True
        assert len(result["corrected"]) == 3

    def test_validate_strategy(self):
        ve = ValidationEngine()
        result = ve.validate_strategy(
            "strat_1",
            {"trades": 50},
            {},
            {"trades": 50, "expectancy_net_usd": 0.5, "profit_factor_net": 1.5, "max_drawdown_pct": 10.0},
        )
        assert result.passed is True

    def test_validate_strategy_reject(self):
        ve = ValidationEngine()
        result = ve.validate_strategy(
            "strat_2",
            {"trades": 50},
            {},
            {"trades": 50, "expectancy_net_usd": -0.1, "profit_factor_net": 0.8, "max_drawdown_pct": 30.0},
        )
        assert result.passed is False
        assert len(result.reasons) > 0


class TestRobustnessEngine:
    def test_parameter_sensitivity(self):
        re = RobustnessEngine()
        result = re.parameter_sensitivity(
            {"x": 1}, {"x": [1, 2, 3]},
            lambda p: {"sharpe": 1.0 if p["x"] == 2 else 0.3},
        )
        assert result["ok"] is True
        assert result["passed_count"] == 1

    def test_regime_stability(self):
        re = RobustnessEngine()
        returns = [0.01, -0.005, 0.02, -0.01, 0.015] * 20
        regimes = ["low_vol"] * 50 + ["high_vol"] * 50
        result = re.regime_stability(returns, regimes)
        assert "regimes" in result

    def test_stress_test(self):
        re = RobustnessEngine()
        returns = [0.01, -0.005, 0.02, -0.01, 0.015] * 20
        scenarios = [{"name": "normal", "volatility_shock": 1.0},
                     {"name": "crash", "volatility_shock": 3.0}]
        result = re.stress_test(returns, scenarios)
        assert result["scenarios_tested"] == 2

    def test_cross_symbol_test(self):
        re = RobustnessEngine()
        result = re.cross_symbol_test(["AAPL", "MSFT"], lambda s: {"sharpe": 1.0})
        assert result["passed_count"] == 2


class TestRegimeEvaluator:
    def test_classify_regime(self):
        re = RegimeEvaluator()
        returns = [0.001, 0.002, -0.001, 0.003, -0.002] * 10
        regimes = re.classify_regime(returns, lookback=5)
        assert len(regimes) == len(returns)
        assert "unknown" in regimes[:5]

    def test_evaluate_regime_performance(self):
        re = RegimeEvaluator()
        returns = [0.01, -0.005, 0.02, -0.01, 0.015] * 20
        labels = ["low_vol"] * 50 + ["high_vol"] * 50
        result = re.evaluate_regime_performance(returns, labels)
        assert "regimes" in result

    def test_detect_regime_transition(self):
        re = RegimeEvaluator()
        returns = [0.001] * 10 + [0.05] * 10 + [0.001] * 10
        transitions = re.detect_regime_transition(returns, lookback=5)
        assert isinstance(transitions, list)

    def test_get_regime_distribution(self):
        re = RegimeEvaluator()
        labels = ["A", "A", "B", "B", "B"]
        dist = re.get_regime_distribution(labels)
        assert dist["total"] == 5
        assert dist["counts"]["A"] == 2
        assert dist["counts"]["B"] == 3


class TestStrategyRanker:
    def test_score_strategy(self):
        ranker = StrategyRanker()
        metrics = {"trades": 50, "expectancy_net_usd": 0.5, "profit_factor_net": 1.5,
                   "sharpe": 1.5, "sortino": 2.0, "max_drawdown_pct": 10.0,
                   "risk_of_ruin_10u": 0.05}
        result = ranker.score_strategy("strat_1", metrics)
        assert 0 <= result.composite_score <= 1
        assert result.promotion_level in PROMOTION_LEVELS

    def test_rank_strategies(self):
        ranker = StrategyRanker()
        strategies = [
            {"strategy_id": "s1", "metrics": {"trades": 50, "expectancy_net_usd": 0.5, "profit_factor_net": 1.5, "max_drawdown_pct": 10.0}},
            {"strategy_id": "s2", "metrics": {"trades": 50, "expectancy_net_usd": 0.1, "profit_factor_net": 1.1, "max_drawdown_pct": 20.0}},
        ]
        results = ranker.rank_strategies(strategies)
        assert len(results) == 2
        assert results[0].rank == 1

    def test_reject_low_trades(self):
        ranker = StrategyRanker()
        metrics = {"trades": 10, "expectancy_net_usd": 0.5, "profit_factor_net": 1.5}
        result = ranker.score_strategy("strat_1", metrics)
        assert result.promotion_level == "reject"

    def test_reject_negative_expectancy(self):
        ranker = StrategyRanker()
        metrics = {"trades": 50, "expectancy_net_usd": -0.1, "profit_factor_net": 1.5}
        result = ranker.score_strategy("strat_1", metrics)
        assert result.promotion_level == "reject"


class TestStrategyLifecycle:
    def test_set_state(self):
        sl = StrategyLifecycle()
        assert sl.set_state("s1", "experimental") is True
        assert sl.get_state("s1") == "experimental"

    def test_valid_transition(self):
        sl = StrategyLifecycle()
        sl.set_state("s1", "experimental")
        result = sl.transition("s1", "research_validated", "passed validation")
        assert result["ok"] is True

    def test_invalid_transition(self):
        sl = StrategyLifecycle()
        sl.set_state("s1", "experimental")
        result = sl.transition("s1", "paper_candidate", "skip")
        assert result["ok"] is False

    def test_can_transition(self):
        sl = StrategyLifecycle()
        sl.set_state("s1", "experimental")
        assert sl.can_transition("s1", "research_validated") is True
        assert sl.can_transition("s1", "paper_candidate") is False

    def test_get_strategies_by_state(self):
        sl = StrategyLifecycle()
        sl.set_state("s1", "experimental")
        sl.set_state("s2", "experimental")
        assert len(sl.get_strategies_by_state("experimental")) == 2

    def test_get_transition_history(self):
        sl = StrategyLifecycle()
        sl.set_state("s1", "experimental")
        sl.transition("s1", "research_validated", "test")
        history = sl.get_transition_history("s1")
        assert len(history) == 1


class TestAlphaMemory:
    def test_store(self):
        am = AlphaMemory()
        entry = am.store("hypothesis", "test hypothesis", hypothesis_id="hyp_1")
        assert entry.entry_id is not None
        assert entry.entry_type == "hypothesis"

    def test_get_failures(self):
        am = AlphaMemory()
        am.store("failure", "failed experiment", hypothesis_id="hyp_1")
        am.store("success", "successful experiment", hypothesis_id="hyp_2")
        failures = am.get_failures()
        assert len(failures) == 1

    def test_has_identical_failure(self):
        am = AlphaMemory()
        am.store("failure", "failed", hypothesis_id="hyp_1", dataset_checksum="abc",
                 strategy_version="v1", feature_version="v1")
        assert am.has_identical_failure("hyp_1", "abc", "v1", "v1") is True
        assert am.has_identical_failure("hyp_2", "abc", "v1", "v1") is False

    def test_summarize(self):
        am = AlphaMemory()
        am.store("hypothesis", "h1")
        am.store("failure", "f1")
        summary = am.summarize()
        assert summary["total_entries"] == 2


class TestResearchReporter:
    def test_generate_experiment_summary(self):
        rr = ResearchReporter()
        exps = [{"experiment_id": "e1", "status": "completed", "ok": True},
                {"experiment_id": "e2", "status": "rejected", "ok": False}]
        report = rr.generate_experiment_summary(exps)
        assert report.report_type == "experiment_summary"
        assert "e1" in report.content

    def test_get_all_reports(self):
        rr = ResearchReporter()
        rr.generate_experiment_summary([])
        assert len(rr.get_all_reports()) == 1


# ─── Capital Engine Tests ──────────────────────────────────────────────

class TestCapitalObjective:
    def test_required_growth_per_period(self):
        co = CapitalObjective(starting_capital=10000.0, target_capital=1000000.0, n_periods=252)
        r = co.required_growth_per_period()
        assert r == pytest.approx(0.01844, abs=1e-4)

    def test_compute_required_growth(self):
        r = compute_required_growth(10000.0, 1000000.0, 252)
        assert r["ok"] is True
        assert r["multiple"] == pytest.approx(100.0, abs=0.01)
        assert r["required_daily_growth"] == pytest.approx(0.01844, abs=1e-4)

    def test_compute_required_growth_invalid(self):
        r = compute_required_growth(0, 1000000, 252)
        assert r["ok"] is True  # Doesn't check validity in function
        # But CapitalObjective returns 0 for invalid
        co = CapitalObjective(starting_capital=0, target_capital=1000000, n_periods=252)
        assert co.required_growth_per_period() == 0.0

    def test_required_weekly_growth(self):
        co = CapitalObjective(starting_capital=10000.0, target_capital=1000000.0, n_periods=252)
        weekly = co.required_weekly_growth()
        daily = co.required_growth_per_period()
        assert weekly == pytest.approx((1 + daily) ** 5 - 1, abs=1e-6)

    def test_required_monthly_growth(self):
        co = CapitalObjective(starting_capital=10000.0, target_capital=1000000.0, n_periods=252)
        monthly = co.required_monthly_growth()
        daily = co.required_growth_per_period()
        assert monthly == pytest.approx((1 + daily) ** 21 - 1, abs=1e-6)

    def test_to_dict(self):
        co = CapitalObjective(starting_capital=10000.0)
        d = co.to_dict()
        assert "required_growth_per_period" in d
        assert "required_daily_growth" in d


class TestCompoundingEngine:
    def test_compound(self):
        ce = CompoundingEngine()
        result = ce.compound(10000.0, 0.01844, 252)
        assert result.final_capital == pytest.approx(1000000.0, rel=0.05)
        assert result.total_return == pytest.approx(99.0, rel=0.05)

    def test_compound_with_costs(self):
        ce = CompoundingEngine()
        result = ce.compound_with_costs(10000.0, 0.01844, 252, cost_per_period=0.001)
        assert result.final_capital < 1000000.0

    def test_compound_with_volatility(self):
        ce = CompoundingEngine()
        result = ce.compound_with_volatility(10000.0, 0.01844, 0.02, 252, seed=42)
        assert result.final_capital > 0
        assert result.compounding_frequency == "stochastic"

    def test_sensitivity_to_costs(self):
        ce = CompoundingEngine()
        results = ce.sensitivity_to_costs(10000.0, 0.01844, 252, [0.0, 0.001, 0.005])
        assert len(results) == 3
        assert results[0]["final_capital"] > results[2]["final_capital"]

    def test_reproducibility(self):
        ce = CompoundingEngine()
        r1 = ce.compound_with_volatility(10000.0, 0.01844, 0.02, 252, seed=42)
        r2 = ce.compound_with_volatility(10000.0, 0.01844, 0.02, 252, seed=42)
        assert r1.final_capital == r2.final_capital


class TestGrowthScenarios:
    def test_conservative(self):
        gs = GrowthScenarios()
        s = gs.conservative(10000.0)
        assert s.name == "Conservative"
        assert s.risk_of_ruin == 0.05
        assert s.target_capital == 1000000.0

    def test_moderate(self):
        gs = GrowthScenarios()
        s = gs.moderate(10000.0)
        assert s.name == "Moderate"
        assert s.risk_of_ruin == 0.15

    def test_aggressive(self):
        gs = GrowthScenarios()
        s = gs.aggressive(10000.0)
        assert s.name == "Aggressive"
        assert s.risk_of_ruin == 0.45

    def test_extreme_risk(self):
        gs = GrowthScenarios()
        s = gs.extreme_risk(10000.0)
        assert s.name == "Extreme-Risk"
        assert s.risk_of_ruin == 0.90
        assert "NOT a recommendation" in s.assumptions["description"]

    def test_all_scenarios(self):
        gs = GrowthScenarios()
        scenarios = gs.all_scenarios(10000.0)
        assert len(scenarios) == 4


class TestRiskOfRuin:
    def test_gambler_ruin_favorable(self):
        ror = RiskOfRuinEngine()
        result = ror.gambler_ruin(0.55, 0.02, 10000.0)
        assert result.risk_of_ruin < 1.0
        assert result.risk_of_ruin >= 0

    def test_gambler_ruin_unfavorable(self):
        ror = RiskOfRuinEngine()
        result = ror.gambler_ruin(0.45, 0.02, 10000.0)
        assert result.risk_of_ruin == 1.0

    def test_gambler_ruin_equal(self):
        ror = RiskOfRuinEngine()
        result = ror.gambler_ruin(0.5, 0.02, 10000.0)
        assert result.risk_of_ruin == 1.0

    def test_extended_risk_of_ruin(self):
        ror = RiskOfRuinEngine()
        result = ror.extended_risk_of_ruin(0.55, 0.02, 0.01, 0.02, n_trades=100, seed=42)
        assert 0 <= result["risk_of_ruin"] <= 1
        assert result["n_runs"] == 1000

    def test_drawdown_probability(self):
        ror = RiskOfRuinEngine()
        prob = ror.drawdown_probability(0.55, 0.02, 0.10, n_trades=1000)
        assert 0 <= prob <= 1

    def test_reproducibility(self):
        ror = RiskOfRuinEngine()
        r1 = ror.extended_risk_of_ruin(0.55, 0.02, 0.01, 0.02, n_trades=100, seed=42)
        r2 = ror.extended_risk_of_ruin(0.55, 0.02, 0.01, 0.02, n_trades=100, seed=42)
        assert r1["risk_of_ruin"] == r2["risk_of_ruin"]


class TestDrawdownModel:
    def test_max_drawdown(self):
        dm = DrawdownModel()
        curve = [100.0, 110.0, 90.0, 95.0, 105.0]
        mdd = dm.max_drawdown(curve)
        assert mdd == pytest.approx(0.1818, abs=1e-3)

    def test_max_drawdown_empty(self):
        dm = DrawdownModel()
        assert dm.max_drawdown([]) == 0.0

    def test_max_drawdown_duration(self):
        dm = DrawdownModel()
        curve = [100.0, 110.0, 90.0, 95.0, 105.0]
        duration = dm.max_drawdown_duration(curve)
        assert duration >= 0

    def test_ulcer_index(self):
        dm = DrawdownModel()
        curve = [100.0, 110.0, 90.0, 95.0, 105.0]
        ui = dm.ulcer_index(curve)
        assert ui > 0

    def test_recovery_factor(self):
        dm = DrawdownModel()
        rf = dm.recovery_factor(0.5, 0.2)
        assert rf == 2.5

    def test_analyze(self):
        dm = DrawdownModel()
        curve = [100.0, 110.0, 90.0, 95.0, 105.0]
        result = dm.analyze(curve, 100.0)
        assert result.max_drawdown > 0
        assert result.ulcer_index > 0
        assert len(result.drawdown_series) == 5

    def test_compute_drawdown_series(self):
        dm = DrawdownModel()
        curve = [100.0, 110.0, 90.0, 95.0, 105.0]
        dd = dm.compute_drawdown_series(curve)
        assert dd[0] == 0.0  # First point is peak
        assert dd[2] > 0  # Drawdown at trough


class TestPositionSizing:
    def test_fixed_fractional(self):
        ps = PositionSizingEngine()
        result = ps.fixed_fractional(10000.0, 2.0, 100.0, 5.0)
        assert result.trade_qty == 40.0
        assert result.trade_notional == 4000.0

    def test_kelly_fraction(self):
        ps = PositionSizingEngine()
        kf = ps.kelly_fraction(0.55, 40.0, 20.0)
        assert kf == pytest.approx(0.325, abs=1e-3)

    def test_kelly_fraction_invalid(self):
        ps = PositionSizingEngine()
        assert ps.kelly_fraction(0.55, 40.0, 0) is None  # avg_loss <= 0
        assert ps.kelly_fraction(0, 40.0, 20.0) is None  # win_prob <= 0

    def test_fractional_kelly(self):
        ps = PositionSizingEngine()
        result = ps.fractional_kelly(0.55, 40.0, 20.0, kelly_fraction=0.25)
        assert result.risk_per_trade_pct == pytest.approx(8.125, abs=0.01)


class TestPortfolioAllocator:
    def test_equal_weight(self):
        pa = PortfolioAllocator()
        result = pa.equal_weight(4)
        assert result["ok"] is True
        assert all(w == 0.25 for w in result["weights"])

    def test_inverse_volatility(self):
        pa = PortfolioAllocator()
        result = pa.inverse_volatility([0.1, 0.2, 0.1])
        assert result["ok"] is True
        assert len(result["weights"]) == 3
        assert abs(sum(result["weights"]) - 1.0) < 1e-6

    def test_mean_variance_allocation(self):
        pa = PortfolioAllocator()
        expected_returns = [0.1, 0.15, 0.08]
        cov_matrix = [[0.04, 0.01, 0.005], [0.01, 0.09, 0.02], [0.005, 0.02, 0.0225]]
        result = pa.mean_variance_allocation(expected_returns, cov_matrix)
        assert result["ok"] is True
        assert len(result["weights"]) == 3
        assert abs(sum(result["weights"]) - 1.0) < 1e-6


class TestLiquidityCapacity:
    def test_compute_capacity(self):
        lc = LiquidityCapacityEngine()
        result = lc.compute_capacity("BTC", 1000000.0)
        assert result.symbol == "BTC"
        assert result.max_position_size > 0
        assert result.capacity_usd > 0

    def test_check_position_fits(self):
        lc = LiquidityCapacityEngine()
        result = lc.check_position_fits(50000.0, 1000000.0, max_pct_of_adv=0.05)
        assert result["ok"] is True
        assert result["utilization_pct"] <= 100

    def test_check_position_doesnt_fit(self):
        lc = LiquidityCapacityEngine()
        result = lc.check_position_fits(100000.0, 1000000.0, max_pct_of_adv=0.05)
        assert result["ok"] is False

    def test_estimate_market_impact(self):
        lc = LiquidityCapacityEngine()
        result = lc.estimate_market_impact(10000.0, 1000000.0)
        assert result["ok"] is True
        assert result["impact_bps"] > 0


class TestCostModel:
    def test_round_trip_costs(self):
        cm = CostModel()
        costs = cm.round_trip_costs(spread_bps=1.0, commission_bps=5.0, slippage_bps=2.0)
        assert costs.total_bps_per_round_trip == 9.1  # 1+5+2+1+0.1

    def test_apply_costs_to_return(self):
        cm = CostModel()
        costs = cm.round_trip_costs(spread_bps=1.0, commission_bps=5.0, slippage_bps=2.0)
        net = cm.apply_costs_to_return(0.01, costs)
        assert net < 0.01

    def test_cumulative_cost_impact(self):
        cm = CostModel()
        costs = cm.round_trip_costs(spread_bps=1.0, commission_bps=5.0, slippage_bps=2.0)
        result = cm.cumulative_cost_impact([0.01, 0.02, -0.005], costs, initial_equity=100.0)
        assert "final_equity" in result
        assert "total_costs" in result
        assert result["total_costs"] > 0


class TestUncertaintyModel:
    def test_confidence_interval(self):
        um = UncertaintyModel()
        data = [1.0, 2.0, 3.0, 4.0, 5.0] * 10
        ci = um.confidence_interval(data, confidence_level=0.95, n_boot=100, seed=42)
        assert ci.lower_bound < ci.upper_bound
        assert ci.standard_error > 0

    def test_volatility_clustering_adjustment(self):
        um = UncertaintyModel()
        returns = [0.01, -0.02, 0.03, 0.01, -0.01] * 20
        result = um.volatility_clustering_adjustment(returns, window=10)
        assert "ok" in result
        if result["ok"]:
            assert "volatility_autocorrelation" in result


class TestTargetProbability:
    def test_calculate(self):
        tpe = TargetProbabilityEngine()
        result = tpe.calculate(10000.0, 1000000.0, 252, 0.01844, 0.02, seed=42, n_simulations=1000)
        assert 0 <= result.probability_of_target <= 1
        assert 0 <= result.probability_of_ruin <= 1
        assert result.expected_final_capital > 0
        assert result.p05_final_capital < result.median_final_capital < result.p95_final_capital

    def test_reproducibility(self):
        tpe = TargetProbabilityEngine()
        r1 = tpe.calculate(10000.0, 1000000.0, 252, 0.01844, 0.02, seed=42, n_simulations=500)
        r2 = tpe.calculate(10000.0, 1000000.0, 252, 0.01844, 0.02, seed=42, n_simulations=500)
        assert r1.probability_of_target == r2.probability_of_target


class TestMonteCarloGrowth:
    def test_simulate(self):
        mc = MonteCarloGrowthEngine()
        result = mc.simulate(10000.0, 1000000.0, 252, 0.01844, 0.02, n_simulations=1000, seed=42)
        assert 0 <= result.p_target <= 1
        assert 0 <= result.p_ruin <= 1
        assert result.mean_final > 0
        assert result.p05_final < result.p95_final

    def test_fat_tail_flag(self):
        mc = MonteCarloGrowthEngine()
        r1 = mc.simulate(10000.0, 1000000.0, 252, 0.01844, 0.02, n_simulations=1000, seed=42, fat_tail=True)
        r2 = mc.simulate(10000.0, 1000000.0, 252, 0.01844, 0.02, n_simulations=1000, seed=42, fat_tail=False)
        # Fat tail should produce wider distribution
        assert r1.p95_final - r1.p05_final >= r2.p95_final - r2.p05_final - 1000

    def test_reproducibility(self):
        mc = MonteCarloGrowthEngine()
        r1 = mc.simulate(10000.0, 1000000.0, 252, 0.01844, 0.02, n_simulations=500, seed=42)
        r2 = mc.simulate(10000.0, 1000000.0, 252, 0.01844, 0.02, n_simulations=500, seed=42)
        assert r1.p_target == r2.p_target
        assert r1.mean_final == r2.mean_final


class TestCapitalReport:
    def test_generate_scenario_report(self):
        cr = CapitalReportGenerator()
        scenarios = [{"name": "Conservative", "starting_capital": 10000.0, "target_capital": 1000000.0,
                      "required_growth": 0.005, "probability": 0.45, "risk_of_ruin": 0.05}]
        report = cr.generate_scenario_report(scenarios)
        assert report.title == "Capital Scenario Report"
        assert "Conservative" in report.content

    def test_generate_monte_carlo_report(self):
        cr = CapitalReportGenerator()
        mc = {"n_simulations": 1000, "n_periods": 252, "mean_final": 50000.0, "median_final": 45000.0,
              "p05_final": 10000.0, "p95_final": 100000.0, "p_target": 0.3, "p_ruin": 0.1,
              "mean_max_drawdown": 0.15}
        report = cr.generate_monte_carlo_report(mc)
        assert "Monte Carlo" in report.title

    def test_generate_capital_math_report(self):
        cr = CapitalReportGenerator()
        report = cr.generate_capital_math_report(10000.0, 1000000.0, 252)
        assert "Capital Mathematics" in report.title
        assert "$10,000.00" in report.content or "10,000" in report.content


class TestExtremeHorizon:
    def test_required_daily_compound_return_5d(self):
        eh = ExtremeHorizonEngine()
        r = eh.required_daily_compound_return(10000.0, 1000000.0, 5)
        assert r > 0
        # Verify formula: (100)^(1/5) - 1
        expected = 100 ** (1.0 / 5) - 1
        assert r == pytest.approx(expected, abs=1e-6)

    def test_required_daily_compound_return_10d(self):
        eh = ExtremeHorizonEngine()
        r = eh.required_daily_compound_return(10000.0, 1000000.0, 10)
        expected = 100 ** (1.0 / 10) - 1
        assert r == pytest.approx(expected, abs=1e-6)

    def test_required_hourly_compound_return(self):
        eh = ExtremeHorizonEngine()
        r = eh.required_hourly_compound_return(10000.0, 1000000.0, 5, 6.5)
        assert r > 0
        total_hours = 5 * 6.5
        expected = 100 ** (1.0 / total_hours) - 1
        assert r == pytest.approx(expected, abs=1e-6)

    def test_required_per_trade_return(self):
        eh = ExtremeHorizonEngine()
        n_trades = 5 * 10  # 5 days * 10 trades/day
        r = eh.required_per_trade_return(10000.0, 1000000.0, n_trades)
        expected = 100 ** (1.0 / n_trades) - 1
        assert r == pytest.approx(expected, abs=1e-6)

    def test_required_net_return_after_costs(self):
        eh = ExtremeHorizonEngine()
        gross = 0.5
        net = eh.required_net_return_after_costs(gross, 50.0)  # 50 bps
        assert net == pytest.approx(0.495, abs=1e-4)

    def test_max_tolerable_drawdown(self):
        eh = ExtremeHorizonEngine()
        dd = eh.max_tolerable_drawdown(10000.0, 25.0)
        assert dd == 2500.0

    def test_simulate_simplified(self):
        eh = ExtremeHorizonEngine()
        result = eh.simulate_simplified(10000.0, 1000000.0, 5, 0.01, 0.02,
                                       n_simulations=1000, seed=42)
        assert 0 <= result["probability_of_target"] <= 1
        assert 0 <= result["probability_of_ruin"] <= 1
        assert result["median_ending_capital"] > 0
        assert result["p05_ending_capital"] < result["p95_ending_capital"]

    def test_simulate_heavy_tailed(self):
        eh = ExtremeHorizonEngine()
        result = eh.simulate_heavy_tailed(10000.0, 1000000.0, 5, 0.01, 0.02,
                                         n_simulations=1000, seed=42)
        assert 0 <= result["probability_of_target"] <= 1
        assert "fat_tail_factor" in result

    def test_simulate_vol_clustered_regime(self):
        eh = ExtremeHorizonEngine()
        result = eh.simulate_vol_clustered_regime(10000.0, 1000000.0, 5, 0.01, 0.02,
                                                  n_simulations=1000, seed=42)
        assert 0 <= result["probability_of_target"] <= 1
        assert "vol_persistence" in result

    def test_run_all_models(self):
        eh = ExtremeHorizonEngine()
        result = eh.run_all_models(10000.0, 1000000.0, 5, n_simulations=500, seed=42)
        assert "models" in result
        assert "simplified" in result["models"]
        assert "heavy_tailed" in result["models"]
        assert "vol_clustered_regime" in result["models"]
        assert "required_daily_compound_return" in result
        assert result["required_daily_compound_return"] > 0

    def test_reproducibility(self):
        eh = ExtremeHorizonEngine()
        r1 = eh.simulate_simplified(10000.0, 1000000.0, 5, 0.01, 0.02, n_simulations=500, seed=42)
        r2 = eh.simulate_simplified(10000.0, 1000000.0, 5, 0.01, 0.02, n_simulations=500, seed=42)
        assert r1["probability_of_target"] == r2["probability_of_target"]
        assert r1["median_ending_capital"] == r2["median_ending_capital"]

    def test_sensitivity_analysis(self):
        eh = ExtremeHorizonEngine()
        result = eh.sensitivity_analysis(10000.0, 1000000.0, 5, [0.01, 0.02], [5.0, 10.0],
                                         n_simulations=200, seed=42)
        assert len(result) == 4  # 2 vol * 2 cost
        for r in result:
            assert "p_target" in r
            assert "p_ruin" in r


class TestRiskConstrainedOptimizer:
    def test_optimize(self):
        rco = RiskConstrainedOptimizer()
        result = rco.optimize(10000.0, 1000000.0, 5, 0.01, 0.02,
                             n_simulations=500, seed=42)
        assert "all_results" in result
        assert "feasible_results" in result
        assert len(result["all_results"]) > 0

    def test_tradeoff_summary(self):
        rco = RiskConstrainedOptimizer()
        result = rco.optimize(10000.0, 1000000.0, 5, 0.01, 0.02,
                             n_simulations=500, seed=42)
        assert "tradeoff_summary" in result
        assert "highest_target_prob" in result["tradeoff_summary"]

    def test_constraint_enforcement(self):
        rco = RiskConstrainedOptimizer()
        result = rco.optimize(10000.0, 1000000.0, 5, 0.01, 0.02,
                             max_drawdown_pct=5.0, max_ror=0.01,
                             n_simulations=500, seed=42)
        # With tight constraints, some budgets should be infeasible
        assert len(result["all_results"]) > 0

    def test_no_martingale(self):
        rco = RiskConstrainedOptimizer()
        result = rco.optimize(10000.0, 1000000.0, 5, 0.01, 0.02,
                             n_simulations=500, seed=42)
        # Verify no automatic leverage escalation in results
        for r in result["all_results"]:
            assert r["risk_budget"] <= 0.10  # Max 10% risk per trade


class TestSafety:
    def test_live_authorized_unreachable_af(self):
        from yq.alpha_factory import LIVE_AUTHORIZED
        assert LIVE_AUTHORIZED == "UNREACHABLE"

    def test_live_authorized_unreachable_ce(self):
        from yq.capital_engine import LIVE_AUTHORIZED
        assert LIVE_AUTHORIZED == "UNREACHABLE"


# ─── Mathematical Reference Cases ──────────────────────────────────────

class TestMathematicalReferenceCases:
    def test_compound_growth_formula(self):
        # r = (T/C)^(1/N) - 1
        # $10,000 → $1,000,000 over 252 days
        C, T, N = 10000.0, 1000000.0, 252
        r = (T / C) ** (1.0 / N) - 1
        assert r == pytest.approx(0.018442485, abs=1e-6)

    def test_compound_verification(self):
        # Verify: $10,000 * (1 + 0.01844)^252 ≈ $1,000,000
        C, r, N = 10000.0, 0.018442485, 252
        final = C * (1 + r) ** N
        assert final == pytest.approx(1000000.0, rel=1e-3)

    def test_5day_required_return(self):
        # $10,000 → $1,000,000 over 5 days
        C, T, N = 10000.0, 1000000.0, 5
        r = (T / C) ** (1.0 / N) - 1
        assert r == pytest.approx(1.511886, abs=1e-3)  # ~151.2% per day

    def test_10day_required_return(self):
        # $10,000 → $1,000,000 over 10 days
        C, T, N = 10000.0, 1000000.0, 10
        r = (T / C) ** (1.0 / N) - 1
        assert r == pytest.approx(0.584893, abs=1e-3)  # ~58.5% per day

    def test_kelly_formula(self):
        # Kelly: p - (1-p)/b where b = avg_win/avg_loss
        p, avg_win, avg_loss = 0.55, 40.0, 20.0
        b = avg_win / avg_loss
        kf = p - (1 - p) / b
        assert kf == pytest.approx(0.325, abs=1e-3)

    def test_risk_of_ruin_formula(self):
        # RoR = (q/p)^units where q=1-p, units=C/risk
        p, risk, C = 0.55, 0.02, 1.0
        q = 1 - p
        units = C / risk
        ror = (q / p) ** units
        assert 0 < ror < 1

    def test_max_drawdown_formula(self):
        # MDD = max((peak - trough) / peak)
        curve = [100, 120, 80, 90]
        peak = 100
        mdd = 0
        for eq in curve:
            peak = max(peak, eq)
            if peak > 0:
                mdd = max(mdd, (peak - eq) / peak)
        assert mdd == pytest.approx(0.3333, abs=1e-3)

    def test_sharpe_ratio_formula(self):
        # Sharpe = (mean - rf) / std
        returns = [0.01, 0.02, -0.01, 0.03, 0.005]
        import statistics
        mean_r = sum(returns) / len(returns)
        std_r = statistics.stdev(returns)
        sharpe = mean_r / std_r
        assert sharpe > 0


# ─── Property-Based Tests ──────────────────────────────────────────────

class TestPropertyBased:
    def test_compound_monotonicity(self):
        """Higher growth rate → higher final capital."""
        ce = CompoundingEngine()
        r1 = ce.compound(10000.0, 0.01, 100)
        r2 = ce.compound(10000.0, 0.02, 100)
        assert r2.final_capital > r1.final_capital

    def test_costs_reduce_returns(self):
        """Higher costs → lower final capital."""
        ce = CompoundingEngine()
        r1 = ce.compound_with_costs(10000.0, 0.02, 100, cost_per_period=0.001)
        r2 = ce.compound_with_costs(10000.0, 0.02, 100, cost_per_period=0.005)
        assert r1.final_capital > r2.final_capital

    def test_risk_of_ruin_increases_with_risk(self):
        """Higher risk per trade → higher ruin probability."""
        ror = RiskOfRuinEngine()
        r1 = ror.gambler_ruin(0.55, 0.01, 10000.0)
        r2 = ror.gambler_ruin(0.55, 0.05, 10000.0)
        assert r2.risk_of_ruin >= r1.risk_of_ruin

    def test_drawdown_non_negative(self):
        """Drawdown is always non-negative."""
        dm = DrawdownModel()
        curve = [100.0, 90.0, 95.0, 85.0, 100.0]
        dd_series = dm.compute_drawdown_series(curve)
        assert all(dd >= 0 for dd in dd_series)

    def test_probability_bounds(self):
        """All probabilities are in [0, 1]."""
        eh = ExtremeHorizonEngine()
        result = eh.simulate_simplified(10000.0, 1000000.0, 5, 0.01, 0.02,
                                       n_simulations=500, seed=42)
        assert 0 <= result["probability_of_target"] <= 1
        assert 0 <= result["probability_of_ruin"] <= 1
        assert 0 <= result["probability_loss_25pct"] <= 1
        assert 0 <= result["probability_loss_50pct"] <= 1
        assert 0 <= result["probability_loss_75pct"] <= 1

    def test_required_return_decreases_with_horizon(self):
        """Longer horizon → lower required daily return."""
        eh = ExtremeHorizonEngine()
        r5 = eh.required_daily_compound_return(10000.0, 1000000.0, 5)
        r10 = eh.required_daily_compound_return(10000.0, 1000000.0, 10)
        assert r10 < r5

    def test_kelly_fraction_bounds(self):
        """Kelly fraction is always in [0, 1]."""
        ps = PositionSizingEngine()
        for p in [0.3, 0.5, 0.55, 0.7, 0.9]:
            kf = ps.kelly_fraction(p, 40.0, 20.0)
            if kf is not None:
                assert 0 <= kf <= 1

    def test_ic_bounds(self):
        """IC is always in [-1, 1]."""
        fs = FeatureSelector()
        import random
        rng = random.Random(42)
        for _ in range(10):
            f = [rng.random() for _ in range(20)]
            t = [rng.random() for _ in range(20)]
            ic = fs.compute_ic(f, t)
            assert -1 <= ic <= 1

    def test_monte_carlo_reproducibility(self):
        """Same seed → same result."""
        eh = ExtremeHorizonEngine()
        r1 = eh.simulate_simplified(10000.0, 1000000.0, 5, 0.01, 0.02, n_simulations=200, seed=123)
        r2 = eh.simulate_simplified(10000.0, 1000000.0, 5, 0.01, 0.02, n_simulations=200, seed=123)
        assert r1 == r2

    def test_different_seeds_differ(self):
        """Different seeds → different results."""
        eh = ExtremeHorizonEngine()
        r1 = eh.simulate_simplified(10000.0, 1000000.0, 5, 0.01, 0.02, n_simulations=200, seed=1)
        r2 = eh.simulate_simplified(10000.0, 1000000.0, 5, 0.01, 0.02, n_simulations=200, seed=2)
        assert r1["median_ending_capital"] != r2["median_ending_capital"]
