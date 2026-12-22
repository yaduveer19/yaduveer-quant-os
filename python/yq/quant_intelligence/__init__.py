from __future__ import annotations
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

LIVE_AUTHORIZED = 'UNREACHABLE'

MARKET_REGIMES = ['TRENDING','RANGING','HIGH_VOLATILITY','LOW_VOLATILITY','VOLATILITY_EXPANSION','VOLATILITY_CONTRACTION','LIQUIDITY_STRESS','ABNORMAL']

@dataclass
class MarketRegime:
    regime: str
    confidence: float
    evidence: List[str] = field(default_factory=list)
    timestamp_ms: float = field(default_factory=lambda: time.time() * 1000)

@dataclass
class MicrostructureSnapshot:
    spread_bps: Optional[float] = None
    mid_price: Optional[float] = None
    microprice: Optional[float] = None
    order_book_imbalance: Optional[float] = None
    order_flow_imbalance: Optional[float] = None
    cumulative_volume_delta: Optional[float] = None
    trade_aggressor_flow: Optional[float] = None
    volume_cluster_count: int = 0
    absorption_proxy: Optional[float] = None
    liquidity_change: Optional[float] = None
    book_pressure: Optional[float] = None
    market_impact_estimate: Optional[float] = None
    data_source_type: str = 'UNKNOWN'
    is_estimated: bool = False
    timestamp_ms: float = field(default_factory=lambda: time.time() * 1000)

@dataclass
class QuantIntelligenceReport:
    market_regime: MarketRegime
    microstructure: MicrostructureSnapshot
    statistical_features: Dict[str, Any] = field(default_factory=dict)
    derivatives: Dict[str, Any] = field(default_factory=dict)
    alpha_signals: List[Dict[str, Any]] = field(default_factory=list)
    risk_assessment: Dict[str, Any] = field(default_factory=dict)
    data_quality: str = 'UNKNOWN'
    provenance: List[str] = field(default_factory=list)
    timestamp_ms: float = field(default_factory=lambda: time.time() * 1000)
    def to_dict(self) -> Dict[str, Any]:
        return {'market_regime':asdict(self.market_regime),'microstructure':asdict(self.microstructure),'statistical_features':self.statistical_features,'derivatives':self.derivatives,'alpha_signals':self.alpha_signals,'risk_assessment':self.risk_assessment,'data_quality':self.data_quality,'provenance':self.provenance,'timestamp_ms':self.timestamp_ms,'live_authorized':LIVE_AUTHORIZED}

class UnifiedIntelligenceEngine:
    def __init__(self) -> None:
        self._modules_loaded: List[str] = []
        self._try_load_modules()
    def _try_load_modules(self) -> None:
        module_names = ['market_intelligence','microstructure_intelligence','alpha_factory','capital_engine','research','quant_math']
        for mod in module_names:
            try:
                __import__(f'yq.{mod}')
                self._modules_loaded.append(mod)
            except ImportError:
                pass
    def get_loaded_modules(self) -> List[str]:
        return list(self._modules_loaded)
    def analyze_market_regime(self, prices, volumes=None) -> MarketRegime:
        if not prices or len(prices) < 2:
            return MarketRegime(regime='UNKNOWN', confidence=0.0, evidence=['Insufficient data'])
        returns = [(prices[i] / prices[i-1] - 1) for i in range(1, len(prices))]
        if not returns:
            return MarketRegime(regime='UNKNOWN', confidence=0.0, evidence=['No returns computed'])
        mean_ret = sum(returns) / len(returns)
        vol = (sum((r - mean_ret) ** 2 for r in returns) / len(returns)) ** 0.5
        mid = len(prices) // 2
        first_half_avg = sum(prices[:mid]) / mid if mid > 0 else 0
        second_half_avg = sum(prices[mid:]) / (len(prices) - mid) if (len(prices) - mid) > 0 else 0
        regime = 'RANGING'
        confidence = 0.5
        evidence = []
        if vol > 0.03:
            regime = 'HIGH_VOLATILITY'
            confidence = 0.6
            evidence.append(f'High realized volatility: {vol:.4f}')
        elif vol < 0.005:
            regime = 'LOW_VOLATILITY'
            confidence = 0.6
            evidence.append(f'Low realized volatility: {vol:.4f}')
        if first_half_avg > 0 and second_half_avg > first_half_avg * 1.02:
            regime = 'TRENDING'
            confidence = 0.65
            evidence.append('Upward trend detected')
        elif first_half_avg > 0 and second_half_avg < first_half_avg * 0.98:
            regime = 'TRENDING'
            confidence = 0.65
            evidence.append('Downward trend detected')
        if len(returns) >= 4:
            recent_vol = (sum((r - mean_ret) ** 2 for r in returns[-len(returns)//2:]) / (len(returns)//2)) ** 0.5
            older_vol = (sum((r - mean_ret) ** 2 for r in returns[:len(returns)//2]) / (len(returns)//2)) ** 0.5
            if recent_vol > older_vol * 1.5:
                regime = 'VOLATILITY_EXPANSION'
                confidence = 0.6
                evidence.append('Recent volatility expanding')
            elif recent_vol < older_vol * 0.67:
                regime = 'VOLATILITY_CONTRACTION'
                confidence = 0.6
                evidence.append('Recent volatility contracting')
        return MarketRegime(regime=regime, confidence=confidence, evidence=evidence)
    def compute_microstructure_features(self, bid=None, ask=None, last_price=None, volume=None, data_source_type='UNKNOWN') -> MicrostructureSnapshot:
        spread = None
        mid = None
        microprice = None
        if bid is not None and ask is not None and bid > 0 and ask > 0:
            spread = ask - bid
            mid = (bid + ask) / 2.0
            microprice = mid
        is_estimated = data_source_type in ('ESTIMATED','INFERRED','PROXY')
        return MicrostructureSnapshot(
            spread_bps=spread / mid * 10000 if spread and mid else None,
            mid_price=mid,
            microprice=microprice,
            data_source_type=data_source_type,
            is_estimated=is_estimated,
        )
    def generate_intelligence_report(self, prices, volumes=None, bid=None, ask=None, data_source_type='UNKNOWN') -> QuantIntelligenceReport:
        regime = self.analyze_market_regime(prices, volumes)
        micro = self.compute_microstructure_features(bid=bid, ask=ask, data_source_type=data_source_type)
        returns = [(prices[i] / prices[i-1] - 1) for i in range(1, len(prices))] if len(prices) > 1 else []
        stat_features = {'mean_return': sum(returns)/len(returns) if returns else 0.0, 'realized_volatility': (sum((r - (sum(returns)/len(returns)))**2 for r in returns)/len(returns))**0.5 if returns else 0.0, 'max_drawdown': self._compute_max_drawdown(prices), 'n_observations': len(prices)}
        provenance = [f'loaded_modules: {chr(44).join(self._modules_loaded)}']
        if data_source_type != 'UNKNOWN':
            provenance.append(f'data_source_type: {data_source_type}')
        return QuantIntelligenceReport(market_regime=regime, microstructure=micro, statistical_features=stat_features, data_quality='REAL_DATA' if data_source_type != 'UNKNOWN' else 'SIMULATION_ONLY', provenance=provenance)
    def _compute_max_drawdown(self, prices):
        if not prices: return 0.0
        peak = prices[0]
        max_dd = 0.0
        for p in prices:
            if p > peak: peak = p
            dd = (peak - p) / peak if peak > 0 else 0.0
            if dd > max_dd: max_dd = dd
        return max_dd
