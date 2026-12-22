"""Feature Engineering — Computes features with causal availability tracking."""

from __future__ import annotations

import math
import hashlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms

FEATURE_ENGINEERING_VERSION = "feature_engineering_v1"

@dataclass
class FeatureVector:
    feature_name: str
    values: List[float]
    timestamps: List[int]
    available_at: List[int]  # Causal availability timestamps
    version: str
    checksum: str = ""

    def to_dict(self):
        return {"feature_name": self.feature_name, "values_count": len(self.values),
                "timestamps_count": len(self.timestamps), "available_at_count": len(self.available_at),
                "version": self.version, "checksum": self.checksum}

class FeatureEngineer:
    def __init__(self, version=FEATURE_ENGINEERING_VERSION):
        self.version = version

    def compute_return(self, prices, lag=1):
        """Compute returns with causal availability (uses only past data)."""
        if len(prices) < lag + 1:
            return FeatureVector(feature_name=f"return_{lag}", values=[], timestamps=[],
                                available_at=[], version=self.version, checksum="")
        values = []
        timestamps = []
        available_at = []
        for i in range(lag, len(prices)):
            if prices[i-lag] == 0:
                continue
            ret = (prices[i] - prices[i-lag]) / prices[i-lag]
            values.append(ret)
            timestamps.append(i)
            available_at.append(i + 1)  # Available next period
        checksum = hashlib.sha256(str(values).encode()).hexdigest()[:16] if values else ""
        return FeatureVector(feature_name=f"return_{lag}", values=values, timestamps=timestamps,
                            available_at=available_at, version=self.version, checksum=checksum)

    def compute_realized_volatility(self, returns, window=20):
        """Compute realized volatility over a rolling window."""
        if len(returns) < window:
            return FeatureVector(feature_name=f"rv_{window}", values=[], timestamps=[],
                                available_at=[], version=self.version, checksum="")
        values = []
        timestamps = []
        available_at = []
        for i in range(window, len(returns)):
            window_rets = returns[i-window:i]
            var = sum(r**2 for r in window_rets) / len(window_rets)
            vol = math.sqrt(var)
            values.append(vol)
            timestamps.append(i)
            available_at.append(i + 1)
        checksum = hashlib.sha256(str(values).encode()).hexdigest()[:16] if values else ""
        return FeatureVector(feature_name=f"rv_{window}", values=values, timestamps=timestamps,
                            available_at=available_at, version=self.version, checksum=checksum)

    def compute_microprice(self, bid, bid_qty, ask, ask_qty):
        """Compute microprice from book (Glosten-Milgrom)."""
        total = bid_qty + ask_qty
        if total == 0:
            return None
        return (bid * ask_qty + ask * bid_qty) / total

    def compute_spread_bps(self, bid, ask):
        """Compute spread in basis points."""
        mid = (bid + ask) / 2
        if mid == 0:
            return None
        return (ask - bid) / mid * 10000

    def compute_order_book_imbalance(self, bid_qty, ask_qty):
        """Compute order book imbalance."""
        total = bid_qty + ask_qty
        if total == 0:
            return 0.0
        return (bid_qty - ask_qty) / total

    def verify_causal_availability(self, feature_vector, current_time):
        """Verify no future information is used."""
        for ts in feature_vector.available_at:
            if ts > current_time:
                return False, "FUTURE_DATA_USED"
        return True, "OK"

__all__ = ["FeatureEngineer", "FeatureVector", "FEATURE_ENGINEERING_VERSION"]