"""Market Microstructure for YADUVEER QUANT OS."""

from __future__ import annotations

import math
from typing import List, Optional, Tuple

from .probability import mean, std_dev


def _validate_positive(x, name):
    if not isinstance(x, (int, float)):
        raise TypeError(f"{name} must be a number")
    if math.isnan(x) or math.isinf(x):
        raise ValueError(f"{name} must be finite")
    if x <= 0:
        raise ValueError(f"{name} must be positive")


def _validate_non_negative(x, name):
    if not isinstance(x, (int, float)):
        raise TypeError(f"{name} must be a number")
    if math.isnan(x) or math.isinf(x):
        raise ValueError(f"{name} must be finite")
    if x < 0:
        raise ValueError(f"{name} must be non-negative")


def bid_ask_spread(bid, ask):
    """Bid-ask spread (absolute)."""
    _validate_positive(bid, "bid")
    _validate_positive(ask, "ask")
    if ask < bid:
        raise ValueError(f"ask ({ask}) must be >= bid ({bid})")
    return ask - bid


def relative_spread(bid, ask):
    """Relative bid-ask spread."""
    spread = bid_ask_spread(bid, ask)
    mid = (bid + ask) / 2.0
    if mid == 0:
        return 0.0
    return spread / mid


def mid_price(bid, ask):
    """Mid price."""
    _validate_positive(bid, "bid")
    _validate_positive(ask, "ask")
    return (bid + ask) / 2.0


def microprice(bid, ask, bid_size, ask_size):
    """Microprice (size-weighted mid price)."""
    _validate_positive(bid, "bid")
    _validate_positive(ask, "ask")
    _validate_non_negative(bid_size, "bid_size")
    _validate_non_negative(ask_size, "ask_size")

    total_size = bid_size + ask_size
    if total_size == 0:
        return mid_price(bid, ask)
    return (bid * ask_size + ask * bid_size) / total_size


def order_book_imbalance(bid_size, ask_size):
    """Order book imbalance (OBI)."""
    _validate_non_negative(bid_size, "bid_size")
    _validate_non_negative(ask_size, "ask_size")

    total = bid_size + ask_size
    if total == 0:
        return 0.0
    return (bid_size - ask_size) / total


def order_flow_imbalance(bid_volume, ask_volume):
    """Order flow imbalance (OFI)."""
    _validate_non_negative(bid_volume, "bid_volume")
    _validate_non_negative(ask_volume, "ask_volume")

    total = bid_volume + ask_volume
    if total == 0:
        return 0.0
    return (bid_volume - ask_volume) / total


def volume_weighted_average_price(prices, volumes):
    """Volume-weighted average price (VWAP)."""
    if len(prices) != len(volumes):
        raise ValueError("prices and volumes must have same length")
    if not prices:
        raise ValueError("prices must be non-empty")

    total_volume = sum(volumes)
    if total_volume == 0:
        return sum(prices) / len(prices)

    weighted_sum = sum(p * v for p, v in zip(prices, volumes))
    return weighted_sum / total_volume


def price_impact(trade_size, liquidity):
    """Price impact estimate."""
    _validate_non_negative(trade_size, "trade_size")
    _validate_positive(liquidity, "liquidity")
    return trade_size / liquidity


def effective_spread(trade_price, mid_price_at_trade):
    """Effective spread."""
    _validate_positive(trade_price, "trade_price")
    _validate_positive(mid_price_at_trade, "mid_price_at_trade")
    return 2.0 * abs(trade_price - mid_price_at_trade) / mid_price_at_trade


def realized_spread(trade_price, mid_price_later):
    """Realized spread."""
    _validate_positive(trade_price, "trade_price")
    _validate_positive(mid_price_later, "mid_price_later")
    return 2.0 * (trade_price - mid_price_later) / mid_price_later


def liquidity_score(bid_size, ask_size, depth=10.0):
    """Liquidity score (simplified)."""
    _validate_non_negative(bid_size, "bid_size")
    _validate_non_negative(ask_size, "ask_size")

    total = bid_size + ask_size
    if total == 0:
        return 0.0
    normalized = min(total / depth, 1.0)
    return normalized


def depth_imbalance(bid_depth, ask_depth):
    """Depth imbalance."""
    _validate_non_negative(bid_depth, "bid_depth")
    _validate_non_negative(ask_depth, "ask_depth")

    total = bid_depth + ask_depth
    if total == 0:
        return 0.0
    return (bid_depth - ask_depth) / total


def trade_imbalance(buy_volume, sell_volume):
    """Trade imbalance."""
    _validate_non_negative(buy_volume, "buy_volume")
    _validate_non_negative(sell_volume, "sell_volume")

    total = buy_volume + sell_volume
    if total == 0:
        return 0.0
    return (buy_volume - sell_volume) / total


def volume_profile(prices, volumes, num_bins=10):
    """Volume profile (price levels with volume)."""
    if len(prices) != len(volumes):
        raise ValueError("prices and volumes must have same length")
    if not prices:
        raise ValueError("prices must be non-empty")
    if num_bins <= 0:
        raise ValueError("num_bins must be positive")

    min_price = min(prices)
    max_price = max(prices)
    bin_size = (max_price - min_price) / num_bins

    if bin_size == 0:
        return [{"price_low": min_price, "price_high": max_price, "volume": sum(volumes)}]

    bins = []
    for i in range(num_bins):
        price_low = min_price + i * bin_size
        price_high = min_price + (i + 1) * bin_size
        bin_volume = sum(v for p, v in zip(prices, volumes) if price_low <= p < price_high)
        bins.append({
            "price_low": price_low,
            "price_high": price_high,
            "volume": bin_volume,
        })

    return bins


def point_of_control(volume_profile):
    """Point of Control (POC) - price level with highest volume."""
    if not volume_profile:
        raise ValueError("volume_profile must be non-empty")

    max_bin = max(volume_profile, key=lambda b: b.get("volume", 0))
    return (max_bin.get("price_low", 0) + max_bin.get("price_high", 0)) / 2.0


def value_area(volume_profile, pct=0.70):
    """Value Area - price range containing pct% of volume."""
    if not volume_profile:
        raise ValueError("volume_profile must be non-empty")
    if pct <= 0 or pct > 1:
        raise ValueError(f"pct must be in (0, 1], got {pct}")

    total_volume = sum(b.get("volume", 0) for b in volume_profile)
    if total_volume == 0:
        return (0.0, 0.0)

    target_volume = total_volume * pct

    # Sort by volume descending
    sorted_bins = sorted(volume_profile, key=lambda b: b.get("volume", 0), reverse=True)

    # Accumulate until we reach target
    accumulated = 0.0
    selected_bins = []
    for b in sorted_bins:
        if accumulated >= target_volume:
            break
        selected_bins.append(b)
        accumulated += b.get("volume", 0)

    if not selected_bins:
        return (0.0, 0.0)

    low = min(b.get("price_low", 0) for b in selected_bins)
    high = max(b.get("price_high", 0) for b in selected_bins)

    return (low, high)