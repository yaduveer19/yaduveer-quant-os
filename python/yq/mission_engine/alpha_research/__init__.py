from __future__ import annotations
from typing import Any, Dict, List, Optional

LIVE_AUTHORIZED = 'UNREACHABLE'

STRATEGY_FAMILIES = [
    'order_flow',
    'microstructure',
    'momentum',
    'mean_reversion',
    'volatility_breakout',
    'funding_basis',
    'cross_sectional',
    'liquidity_based',
    'market_regime',
    'portfolio_level',
]

VALIDATION_STAGES = [
    'HYPOTHESIS',
    'FEATURE_ENGINEERING',
    'DATA_VALIDATION',
    'BACKTEST',
    'WALK_FORWARD_VALIDATION',
    'MULTIPLE_TESTING_CORRECTION',
    'OUT_OF_SAMPLE_VALIDATION',
    'PAPER_TRADING',
    'PROMOTION_REVIEW',
]

INSUFFICIENT_VALIDATION_DATA = 'INSUFFICIENT_VALIDATION_DATA'
NO_VALIDATED_POSITIVE_EDGE = 'NO_VALIDATED_POSITIVE_EDGE'

class AlphaResearchPipeline:
    def __init__(self) -> None:
        self.strategies: List[Dict[str, Any]] = []
        self.validation_results: Dict[str, Any] = {}

    def register_strategy(self, name: str, family: str, hypothesis: str) -> Dict[str, Any]:
        if family not in STRATEGY_FAMILIES:
            return {'ok': False, 'error': f'Unknown strategy family: {family}'}
        strategy = {'name': name, 'family': family, 'hypothesis': hypothesis, 'stage': 'HYPOTHESIS', 'status': 'REGISTERED'}
        self.strategies.append(strategy)
        return {'ok': True, 'strategy': strategy}

    def advance_stage(self, name: str, stage: str) -> Dict[str, Any]:
        if stage not in VALIDATION_STAGES:
            return {'ok': False, 'error': f'Unknown stage: {stage}'}
        for s in self.strategies:
            if s['name'] == name:
                s['stage'] = stage
                return {'ok': True, 'strategy': s}
        return {'ok': False, 'error': f'Strategy not found: {name}'}

    def validate_data_sufficiency(self, n_samples: int, min_required: int = 100) -> Dict[str, Any]:
        if n_samples < min_required:
            return {'status': INSUFFICIENT_VALIDATION_DATA, 'n_samples': n_samples, 'min_required': min_required}
        return {'status': 'OK', 'n_samples': n_samples, 'min_required': min_required}

    def get_validation_status(self) -> Dict[str, Any]:
        return {'strategies': self.strategies, 'validation_results': self.validation_results, 'edge_status': NO_VALIDATED_POSITIVE_EDGE, 'live_authorized': LIVE_AUTHORIZED}
