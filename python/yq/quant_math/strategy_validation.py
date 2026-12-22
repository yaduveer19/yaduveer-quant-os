"""Strategy Validation for YADUVEER QUANT OS."""

from __future__ import annotations

import math
from typing import List, Optional, Tuple

from .probability import mean, variance, std_dev, sharpe_ratio


def _validate_series(data):
    """Validate a data series."""
    if not data:
        raise ValueError("data must be non-empty")
    for i, v in enumerate(data):
        if not isinstance(v, (int, float)):
            raise TypeError(f"data[{i}] must be numeric")
        if math.isnan(v) or math.isinf(v):
            raise ValueError(f"data[{i}] must be finite")


def expectancy(trades):
    """Expectancy (average trade return)."""
    _validate_series(trades)
    return mean(trades)


def profit_factor(trades):
    """Profit factor."""
    _validate_series(trades)

    gross_profit = sum(t for t in trades if t > 0)
    gross_loss = abs(sum(t for t in trades if t < 0))

    if gross_loss == 0:
        return float("inf") if gross_profit > 0 else 0.0
    return gross_profit / gross_loss


def win_rate(trades):
    """Win rate."""
    _validate_series(trades)

    if not trades:
        return 0.0
    wins = sum(1 for t in trades if t > 0)
    return wins / len(trades)


def recovery_factor(trades, prices=None):
    """Recovery factor."""
    _validate_series(trades)

    total_return = sum(trades)

    if prices and len(prices) >= 2:
        mdd = max_drawdown(prices)
    else:
        # Calculate drawdown from cumulative returns
        cumulative = 0.0
        peak = 0.0
        max_dd = 0.0
        for t in trades:
            cumulative += t
            if cumulative > peak:
                peak = cumulative
            dd = (peak - cumulative) / abs(peak) if peak != 0 else 0.0
            if dd > max_dd:
                max_dd = dd
        mdd = max_dd

    if mdd == 0:
        return float("inf") if total_return > 0 else 0.0
    return total_return / mdd


def calmar_ratio(returns, prices=None):
    """Calmar ratio."""
    _validate_series(returns)

    if prices and len(prices) >= 2:
        mdd = max_drawdown(prices)
    else:
        mdd = max_drawdown_from_returns(returns)

    total_return = sum(returns)
    annualized = total_return * (252.0 / len(returns)) if returns else 0.0

    if mdd == 0:
        return float("inf") if annualized > 0 else 0.0
    return annualized / mdd


def max_drawdown_from_returns(returns):
    """Maximum drawdown from returns series."""
    _validate_series(returns)

    cumulative = 0.0
    peak = 0.0
    max_dd = 0.0

    for r in returns:
        cumulative += r
        if cumulative > peak:
            peak = cumulative
        dd = (peak - cumulative) / abs(peak) if peak != 0 else 0.0
        if dd > max_dd:
            max_dd = dd

    return max_dd


def information_ratio(returns, benchmark):
    """Information ratio."""
    _validate_series(returns)
    if len(returns) != len(benchmark):
        raise ValueError("returns and benchmark must have same length")

    active_returns = [r - b for r, b in zip(returns, benchmark)]

    if not active_returns:
        return 0.0

    mean_active = mean(active_returns)
    std_active = std_dev(active_returns, ddof=1)

    if std_active == 0:
        return 0.0
    return mean_active / std_active


def tail_ratio(returns, percentile=0.95):
    """Tail ratio."""
    _validate_series(returns)
    if percentile <= 0 or percentile >= 1:
        raise ValueError(f"percentile must be in (0, 1), got {percentile}")

    sorted_returns = sorted(returns)
    n = len(sorted_returns)

    idx_95 = int(percentile * n)
    idx_5 = int((1 - percentile) * n)

    idx_95 = min(idx_95, n - 1)
    idx_5 = max(0, idx_5)

    p95 = sorted_returns[idx_95]
    p5 = sorted_returns[idx_5]

    if p5 == 0:
        return float("inf") if p95 > 0 else 0.0
    return abs(p95 / p5)


def skewness_ratio(returns):
    """Skewness ratio (simplified)."""
    from .probability import skewness
    _validate_series(returns)
    return skewness(returns)


def kurtosis_ratio(returns):
    """Kurtosis ratio (simplified)."""
    from .probability import kurtosis
    _validate_series(returns)
    return kurtosis(returns)


def max_drawdown_duration(returns):
    """Maximum drawdown duration (in periods)."""
    _validate_series(returns)

    cumulative = 0.0
    peak = 0.0
    peak_idx = 0
    max_duration = 0
    current_duration = 0

    for i, r in enumerate(returns):
        cumulative += r
        if cumulative > peak:
            peak = cumulative
            peak_idx = i
            current_duration = 0
        else:
            current_duration += 1
            if current_duration > max_duration:
                max_duration = current_duration

    return max_duration


def ulcer_index(returns):
    """Ulcer index."""
    _validate_series(returns)

    cumulative = 0.0
    peak = 0.0
    drawdowns = []

    for r in returns:
        cumulative += r
        if cumulative > peak:
            peak = cumulative
        dd = (peak - cumulative) / abs(peak) if peak != 0 else 0.0
        drawdowns.append(dd)

    if not drawdowns:
        return 0.0
    return math.sqrt(sum(d * d for d in drawdowns) / len(drawdowns))


def deflated_sharpe_ratio(sharpe, n_trials, n_obs):
    """Deflated Sharpe ratio (Bailey & López de Prado)."""
    if n_trials < 1 or n_obs < 2:
        return sharpe

    # Simplified deflation
    gamma = 0.5772  # Euler-Mascheroni constant
    deflation = 1.0 - gamma * (math.log(n_trials) / math.sqrt(n_obs))
    deflation = max(0.0, min(1.0, deflation))

    return sharpe * deflation


def probability_of_backtest_overfitting(is_returns, oos_returns):
    """Probability of Backtest Overfitting (PBO)."""
    if not is_returns or not oos_returns:
        raise ValueError("is_returns and oos_returns must be non-empty")
    if len(is_returns) != len(oos_returns):
        raise ValueError("is_returns and oos_returns must have same number of strategies")

    # Simplified PBO: count how many strategies have IS Sharpe > median but OOS Sharpe < median
    is_sharpes = [sharpe_ratio(r) for r in is_returns]
    oos_sharpes = [sharpe_ratio(r) for r in oos_returns]

    median_is = sorted(is_sharpes)[len(is_sharpes) // 2]
    median_oos = sorted(oos_sharpes)[len(oos_sharpes) // 2]

    # Count strategies that overfit (good IS, bad OOS)
    overfit_count = 0
    total = len(is_returns)

    for i in range(total):
        is_good = is_sharpes[i] > median_is
        oos_bad = oos_sharpes[i] < median_oos
        if is_good and oos_bad:
            overfit_count += 1

    return overfit_count / total if total > 0 else 0.0


def purged_walk_forward(data, train_size, test_size, purge=1, embargo=1):
    """Purged walk-forward analysis."""
    _validate_series(data)

    if train_size <= 0 or test_size <= 0:
        raise ValueError("train_size and test_size must be positive")
    if purge < 0 or embargo < 0:
        raise ValueError("purge and embargo must be non-negative")

    n = len(data)
    splits = []
    start = 0

    while start + train_size + purge + test_size + embargo <= n:
        train_start = start
        train_end = start + train_size
        test_start = train_end + purge
        test_end = test_start + test_size

        splits.append({
            "train_start": train_start,
            "train_end": train_end,
            "test_start": test_start,
            "test_end": test_end,
            "train_size": train_size,
            "test_size": test_size,
            "purge": purge,
            "embargo": embargo,
        })

        start += test_size + embargo

    return splits


def max_drawdown(prices):
    """Maximum drawdown."""
    if not prices:
        raise ValueError("prices must be non-empty")
    if len(prices) < 2:
        return 0.0
    peak = prices[0]
    max_dd = 0.0
    for price in prices:
        if price > peak:
            peak = price
        dd = (peak - price) / peak
        if dd > max_dd:
            max_dd = dd
    return max_dd


def _validate_probability(p):
    if not isinstance(p, (int, float)):
        raise TypeError("p must be a number")
    if p < 0 or p > 1:
        raise ValueError(f"p must be in [0, 1], got {p}")