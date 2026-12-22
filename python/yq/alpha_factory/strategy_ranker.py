"""Strategy Ranker — Multi-objective strategy ranking."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

STRATEGY_RANKER_VERSION = "strategy_ranker_v1"

PROMOTION_LEVELS = ["reject", "experimental", "research_validated", "oos_validated",
                    "paper_candidate", "paper_validated", "testnet_candidate", "live_readiness_review"]

@dataclass
class RankingResult:
    strategy_id: str
    composite_score: float
    rank: int
    promotion_level: str
    component_scores: dict
    reasons: List[str] = field(default_factory=list)

    def to_dict(self):
        return {"strategy_id": self.strategy_id, "composite_score": self.composite_score,
                "rank": self.rank, "promotion_level": self.promotion_level,
                "component_scores": self.component_scores, "reasons": self.reasons}

class StrategyRanker:
    def __init__(self, version=STRATEGY_RANKER_VERSION):
        self.version = version
        self.weights = {
            "net_expectancy": 0.15, "profit_factor": 0.10, "sharpe": 0.12, "sortino": 0.08,
            "max_drawdown": 0.10, "tail_risk": 0.05, "risk_of_ruin": 0.08, "recovery_factor": 0.05,
            "execution_costs": 0.05, "capacity": 0.03, "statistical_confidence": 0.07,
            "oos_stability": 0.07, "regime_robustness": 0.05, "param_sensitivity": 0.05,
            "correlation": 0.05}

    def score_strategy(self, strategy_id, metrics):
        scores = {}
        exp = metrics.get("expectancy_net_usd", 0)
        scores["net_expectancy"] = min(max(exp * 100, 0), 1.0) if exp is not None else 0
        pf = metrics.get("profit_factor_net", 1.0)
        scores["profit_factor"] = min(pf / 3.0, 1.0) if pf is not None else 0
        sharpe = metrics.get("sharpe", 0)
        scores["sharpe"] = min(max(sharpe / 3.0, 0), 1.0) if sharpe is not None else 0
        sortino = metrics.get("sortino", 0)
        scores["sortino"] = min(max(sortino / 3.0, 0), 1.0) if sortino is not None else 0
        mdd = metrics.get("max_drawdown_pct", 50)
        scores["max_drawdown"] = max(0, 1.0 - mdd / 50.0) if mdd is not None else 0
        cvar = metrics.get("tail_cvar_p05_usd", 0)
        scores["tail_risk"] = 1.0 if cvar is None else max(0, 1.0 + cvar / 100)
        ror = metrics.get("risk_of_ruin_10u", 0.5)
        scores["risk_of_ruin"] = max(0, 1.0 - ror * 10)
        rf = metrics.get("recovery_factor", 0)
        scores["recovery_factor"] = min(max(rf / 5.0, 0), 1.0) if rf is not None else 0
        costs = metrics.get("total_fees_usd", 0) + metrics.get("total_slippage_usd", 0)
        scores["execution_costs"] = max(0, 1.0 - costs / 100) if costs is not None else 1.0
        scores["capacity"] = 0.5
        ci = metrics.get("pnl_bootstrap_ci")
        scores["statistical_confidence"] = 1.0 if (ci is not None and min(ci) > 0 if isinstance(ci, list) else ci and ci > 0) else 0.3
        scores["oos_stability"] = 0.5
        scores["regime_robustness"] = 0.5
        scores["param_sensitivity"] = 0.5
        scores["correlation"] = 0.5
        composite = sum(scores.get(k, 0) * w for k, w in self.weights.items())
        promotion_level = self._determine_promotion_level(metrics, composite)
        return RankingResult(strategy_id=strategy_id, composite_score=composite, rank=0,
                            promotion_level=promotion_level, component_scores=scores)

    def _determine_promotion_level(self, metrics, composite):
        n_trades = metrics.get("trades", 0)
        exp = metrics.get("expectancy_net_usd", 0)
        pf = metrics.get("profit_factor_net")
        mdd = metrics.get("max_drawdown_pct", 100)
        ror = metrics.get("risk_of_ruin_10u")
        if n_trades < 30: return "reject"
        if exp is None or exp <= 0: return "reject"
        if pf is None or pf <= 1.0: return "reject"
        if mdd is not None and mdd > 25.0: return "reject"
        if ror is not None and ror > 0.10: return "reject"
        if composite >= 0.7: return "research_validated"
        elif composite >= 0.5: return "experimental"
        else: return "experimental"

    def rank_strategies(self, strategies):
        results = []
        for s in strategies:
            r = self.score_strategy(s.get("strategy_id", "unknown"), s.get("metrics", {}))
            results.append(r)
        results.sort(key=lambda r: r.composite_score, reverse=True)
        for i, r in enumerate(results):
            r.rank = i + 1
        return results

    def get_top_strategies(self, strategies, n=10):
        return self.rank_strategies(strategies)[:n]

    def filter_by_level(self, results, min_level):
        level_order = {l: i for i, l in enumerate(PROMOTION_LEVELS)}
        min_idx = level_order.get(min_level, 0)
        return [r for r in results if level_order.get(r.promotion_level, 0) >= min_idx]

__all__ = ["StrategyRanker", "RankingResult", "PROMOTION_LEVELS", "STRATEGY_RANKER_VERSION"]