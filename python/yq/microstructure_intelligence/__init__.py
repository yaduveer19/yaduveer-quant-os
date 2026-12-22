"""YADUVEER QUANT OS Microstructure Intelligence Package.

Integrates and extends existing microstructure modules from yq.microstructure
and yq.quant_math.microstructure for autonomous market microstructure analysis.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

# Re-export existing microstructure functions
from ..microstructure import (
    validate_book,
    depth_sum,
    weighted_depth_imbalance,
    liquidity_gaps,
    depth_changes,
    ofi_from_top,
    update_rate,
    compute_book_features,
    MICRO_LEVELS_DEFAULT,
    OBI_LEVELS_DEFAULT,
    GAP_THRESHOLD_BPS_DEFAULT,
    CALC_VERSION as MICROSTRUCTURE_CALC_VERSION,
)

from ..quant_math.microstructure import (
    bid_ask_spread,
    relative_spread,
    mid_price,
    microprice,
    order_book_imbalance,
    order_flow_imbalance,
    volume_weighted_average_price,
    price_impact,
    effective_spread,
    realized_spread,
    liquidity_score,
    depth_imbalance,
    trade_imbalance,
    volume_profile,
    point_of_control,
    value_area,
)

# Re-export from quant_math
from .. import quant_math as qm

# Feature availability tracking
MICROSTRUCTURE_FEATURES = [
    "best_bid", "best_ask", "mid_price", "microprice", "spread", "relative_spread",
    "order_book_imbalance", "multi_level_obi", "order_flow_imbalance",
    "executed_buy_volume", "executed_sell_volume", "cumulative_volume_delta",
    "delta_divergence", "trade_intensity", "trade_size_distribution",
    "volume_imbalance", "absorption_candidates", "liquidity_depletion",
    "order_book_replenishment", "aggressive_trade_flow", "realized_volatility",
    "vwap", "volume_profile", "value_area", "point_of_control",
    "funding_rate", "basis", "open_interest_change",
]


class FeatureAvailability(str, Enum):
    """Availability status of a feature."""
    AVAILABLE = "AVAILABLE"
    WARMING_UP = "WARMING_UP"
    MISSING_DATA = "MISSING_DATA"
    NOT_AVAILABLE = "NOT_AVAILABLE"


@dataclass
class FeatureVector:
    """A vector of computed microstructure features."""
    timestamp_ms: int
    symbol: str
    features: Dict[str, Any] = field(default_factory=dict)
    availability: Dict[str, FeatureAvailability] = field(default_factory=dict)
    warmup_remaining: int = 0
    data_quality: str = "OK"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp_ms": self.timestamp_ms,
            "symbol": self.symbol,
            "features": self.features,
            "availability": {k: v.value for k, v in self.availability.items()},
            "warmup_remaining": self.warmup_remaining,
            "data_quality": self.data_quality,
        }


@dataclass
class MicrostructureConfig:
    """Configuration for microstructure computation."""
    levels: int = 20
    obi_levels: int = 5
    vwap_window: int = 100
    volume_profile_bins: int = 10
    volatility_window: int = 20
    warmup_periods: int = 10
    gap_threshold_bps: float = 10.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "levels": self.levels,
            "obi_levels": self.obi_levels,
            "vwap_window": self.vwap_window,
            "volume_profile_bins": self.volume_profile_bins,
            "volatility_window": self.volatility_window,
            "warmup_periods": self.warmup_periods,
            "gap_threshold_bps": self.gap_threshold_bps,
        }


class MicrostructureEngine:
    """Engine for computing microstructure features."""

    def __init__(self, config: MicrostructureConfig = None):
        self.config = config or MicrostructureConfig()
        self._feature_history: Dict[str, List[FeatureVector]] = {}

    def compute_features(self, book: Dict[str, Any], trades: List[Dict[str, Any]],
                        mark_price: float = None, funding_rate: float = None,
                        open_interest: float = None, timestamp_ms: int = None) -> FeatureVector:
        """Compute all microstructure features from market data."""
        ts = timestamp_ms or int(time.time() * 1000)
        symbol = book.get("symbol", "UNKNOWN")
        features = {}
        availability = {}

        # Best bid/ask
        bids = book.get("bids", [])
        asks = book.get("asks", [])
        
        if bids and asks:
            best_bid = float(bids[0][0]) if isinstance(bids[0], (list, tuple)) else float(bids[0].get("price", 0))
            best_ask = float(asks[0][0]) if isinstance(asks[0], (list, tuple)) else float(asks[0].get("price", 0))
            bid_qty = float(bids[0][1]) if isinstance(bids[0], (list, tuple)) else float(bids[0].get("qty", 0))
            ask_qty = float(asks[0][1]) if isinstance(asks[0], (list, tuple)) else float(asks[0].get("qty", 0))
            
            features["best_bid"] = best_bid
            features["best_ask"] = best_ask
            availability["best_bid"] = FeatureAvailability.AVAILABLE
            availability["best_ask"] = FeatureAvailability.AVAILABLE
            
            # Mid price
            features["mid_price"] = mid_price(best_bid, best_ask)
            availability["mid_price"] = FeatureAvailability.AVAILABLE
            
            # Microprice
            features["microprice"] = microprice(best_bid, best_ask, bid_qty, ask_qty)
            availability["microprice"] = FeatureAvailability.AVAILABLE
            
            # Spread
            features["spread"] = bid_ask_spread(best_bid, best_ask)
            features["relative_spread"] = relative_spread(best_bid, best_ask)
            availability["spread"] = FeatureAvailability.AVAILABLE
            availability["relative_spread"] = FeatureAvailability.AVAILABLE
            
            # Order book imbalance
            features["order_book_imbalance"] = order_book_imbalance(bid_qty, ask_qty)
            availability["order_book_imbalance"] = FeatureAvailability.AVAILABLE
            
            # Multi-level OBI
            multi_obi = self._compute_multi_level_obi(bids, asks)
            features["multi_level_obi"] = multi_obi
            availability["multi_level_obi"] = FeatureAvailability.AVAILABLE
            
            # Depth sum
            features["bid_depth"] = depth_sum(bids, self.config.levels)
            features["ask_depth"] = depth_sum(asks, self.config.levels)
            availability["bid_depth"] = FeatureAvailability.AVAILABLE
            availability["ask_depth"] = FeatureAvailability.AVAILABLE
            
            # Liquidity score
            features["liquidity_score"] = liquidity_score(bid_qty, ask_qty)
            availability["liquidity_score"] = FeatureAvailability.AVAILABLE
        else:
            for f in ["best_bid", "best_ask", "mid_price", "microprice", "spread", 
                      "relative_spread", "order_book_imbalance", "multi_level_obi",
                      "bid_depth", "ask_depth", "liquidity_score"]:
                availability[f] = FeatureAvailability.MISSING_DATA

        # Trade-based features
        if trades:
            buy_vol = sum(float(t.get("quantity", 0)) for t in trades if t.get("side") == "BUY")
            sell_vol = sum(float(t.get("quantity", 0)) for t in trades if t.get("side") == "SELL")
            
            features["executed_buy_volume"] = buy_vol
            features["executed_sell_volume"] = sell_vol
            features["cumulative_volume_delta"] = buy_vol - sell_vol
            features["trade_imbalance"] = trade_imbalance(buy_vol, sell_vol)
            features["trade_intensity"] = len(trades)
            
            availability["executed_buy_volume"] = FeatureAvailability.AVAILABLE
            availability["executed_sell_volume"] = FeatureAvailability.AVAILABLE
            availability["cumulative_volume_delta"] = FeatureAvailability.AVAILABLE
            availability["trade_imbalance"] = FeatureAvailability.AVAILABLE
            availability["trade_intensity"] = FeatureAvailability.AVAILABLE
            
            # VWAP
            prices = [float(t.get("price", 0)) for t in trades]
            volumes = [float(t.get("quantity", 0)) for t in trades]
            if prices and volumes:
                features["vwap"] = volume_weighted_average_price(prices, volumes)
                availability["vwap"] = FeatureAvailability.AVAILABLE
            
            # Volume profile and POC
            if len(prices) > 0:
                profile = volume_profile(prices, volumes, self.config.volume_profile_bins)
                features["volume_profile"] = profile
                features["point_of_control"] = point_of_control(profile)
                features["value_area"] = value_area(profile)
                availability["volume_profile"] = FeatureAvailability.AVAILABLE
                availability["point_of_control"] = FeatureAvailability.AVAILABLE
                availability["value_area"] = FeatureAvailability.AVAILABLE
        else:
            for f in ["executed_buy_volume", "executed_sell_volume", "cumulative_volume_delta",
                      "trade_imbalance", "trade_intensity", "vwap", "volume_profile",
                      "point_of_control", "value_area"]:
                availability[f] = FeatureAvailability.MISSING_DATA

        # Mark price features
        if mark_price is not None:
            features["mark_price"] = mark_price
            availability["mark_price"] = FeatureAvailability.AVAILABLE
            if "mid_price" in features:
                features["basis"] = mark_price - features["mid_price"]
                availability["basis"] = FeatureAvailability.AVAILABLE

        # Funding rate
        if funding_rate is not None:
            features["funding_rate"] = funding_rate
            availability["funding_rate"] = FeatureAvailability.AVAILABLE

        # Open interest
        if open_interest is not None:
            features["open_interest"] = open_interest
            availability["open_interest"] = FeatureAvailability.AVAILABLE

        # Realized volatility
        if "mid_price" in features:
            # Would need historical prices for this
            features["realized_volatility"] = 0.0
            availability["realized_volatility"] = FeatureAvailability.WARMING_UP

        vector = FeatureVector(
            timestamp_ms=ts,
            symbol=symbol,
            features=features,
            availability=availability,
            warmup_remaining=max(0, self.config.warmup_periods - len(self._feature_history.get(symbol, []))),
            data_quality="OK",
        )

        # Store in history
        self._feature_history.setdefault(symbol, []).append(vector)
        # Bound history
        if len(self._feature_history[symbol]) > 1000:
            self._feature_history[symbol] = self._feature_history[symbol][-500:]

        return vector

    def _compute_multi_level_obi(self, bids: List, asks: List) -> float:
        """Compute multi-level order book imbalance."""
        try:
            bid_depths = [float(b[1]) if isinstance(b, (list, tuple)) else float(b.get("qty", 0)) for b in bids[:self.config.levels]]
            ask_depths = [float(a[1]) if isinstance(a, (list, tuple)) else float(a.get("qty", 0)) for a in asks[:self.config.levels]]
            total_bid = sum(bid_depths)
            total_ask = sum(ask_depths)
            if total_bid + total_ask == 0:
                return 0.0
            return (total_bid - total_ask) / (total_bid + total_ask)
        except Exception:
            return 0.0

    def get_feature_history(self, symbol: str, limit: int = 100) -> List[FeatureVector]:
        """Get feature history for a symbol."""
        history = self._feature_history.get(symbol, [])
        return history[-limit:]

    def get_latest_features(self, symbol: str) -> Optional[FeatureVector]:
        """Get latest features for a symbol."""
        history = self._feature_history.get(symbol, [])
        return history[-1] if history else None

    def reset(self, symbol: str = None) -> None:
        """Reset feature history."""
        if symbol:
            self._feature_history.pop(symbol, None)
        else:
            self._feature_history.clear()
