"""Feature Discovery — Discovers candidate features."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

FEATURE_DISCOVERY_VERSION = "feature_discovery_v1"

@dataclass
class FeatureCandidate:
    feature_id: str
    name: str
    family: str
    description: str
    lookback: int
    formula: str
    causal: bool = True
    timestamp: Optional[int] = None

    def to_dict(self):
        return {"feature_id": self.feature_id, "name": self.name, "family": self.family,
                "description": self.description, "lookback": self.lookback,
                "formula": self.formula, "causal": self.causal, "timestamp": self.timestamp}

class FeatureDiscovery:
    def __init__(self, version=FEATURE_DISCOVERY_VERSION):
        self.version = version
        self.candidates: List[FeatureCandidate] = []

    def discover_from_returns(self, returns):
        features = [
            FeatureCandidate(feature_id="ret_1", name="1-period return", family="returns",
                            description="Simple return over 1 period", lookback=1, formula="(P_t - P_{t-1}) / P_{t-1}"),
            FeatureCandidate(feature_id="ret_5", name="5-period return", family="returns",
                            description="Simple return over 5 periods", lookback=5, formula="(P_t - P_{t-5}) / P_{t-5}"),
            FeatureCandidate(feature_id="rv_20", name="Realized volatility 20", family="realized_volatility",
                            description="RV 20-period", lookback=20, formula="sqrt(sum(r_i^2))"),
            FeatureCandidate(feature_id="acf_1", name="Lag-1 autocorrelation", family="autocorrelation",
                            description="ACF lag 1", lookback=20, formula="corr(r_t, r_{t-1})"),
        ]
        self.candidates.extend(features)
        return features

    def discover_from_microstructure(self):
        features = [
            FeatureCandidate(feature_id="spread_bps", name="Bid-ask spread bps", family="spread",
                            description="Relative spread", lookback=1, formula="(ask-bid)/mid*10000"),
            FeatureCandidate(feature_id="microprice_deviation", name="Microprice deviation", family="microprice",
                            description="Microprice - mid", lookback=1, formula="microprice - mid_price"),
            FeatureCandidate(feature_id="obi", name="Order book imbalance", family="depth",
                            description="OBI", lookback=1, formula="(bid-ask)/(bid+ask)"),
            FeatureCandidate(feature_id="ofi", name="Order flow imbalance", family="order_flow",
                            description="OFI", lookback=1, formula="OFI step"),
            FeatureCandidate(feature_id="trade_imbalance", name="Trade imbalance", family="trade_imbalance",
                            description="Trade imbalance", lookback=20, formula="sum(trade_signs)"),
        ]
        self.candidates.extend(features)
        return features

    def discover_from_volume(self, volumes):
        features = [
            FeatureCandidate(feature_id="vol_zscore", name="Volume z-score", family="volume",
                            description="Volume z-score", lookback=20, formula="(V-mean)/std"),
            FeatureCandidate(feature_id="volume_profile_poc", name="Volume profile POC", family="volume",
                            description="POC", lookback=24, formula="POC of volume profile"),
        ]
        self.candidates.extend(features)
        return features

    def discover_from_funding(self):
        features = [
            FeatureCandidate(feature_id="funding_rate", name="Funding rate", family="funding",
                            description="Funding rate", lookback=1, formula="funding_rate_8h"),
            FeatureCandidate(feature_id="basis", name="Futures basis", family="basis",
                            description="Basis", lookback=1, formula="(futures-spot)/spot"),
            FeatureCandidate(feature_id="oi_change", name="OI change", family="open_interest",
                            description="OI change", lookback=20, formula="OI_t - OI_{t-1}"),
        ]
        self.candidates.extend(features)
        return features

    def get_all_candidates(self):
        return self.candidates

    def get_candidates_by_family(self, family):
        return [c for c in self.candidates if c.family == family]

__all__ = ["FeatureDiscovery", "FeatureCandidate", "FEATURE_DISCOVERY_VERSION"]