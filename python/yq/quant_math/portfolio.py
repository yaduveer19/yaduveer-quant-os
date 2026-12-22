"""Portfolio Optimization for YADUVEER QUANT OS."""

from __future__ import annotations

import math
from typing import List, Optional, Tuple

from .probability import mean, variance, std_dev, covariance


def _validate_series(data):
    """Validate a data series."""
    if not data:
        raise ValueError("data must be non-empty")
    for i, v in enumerate(data):
        if not isinstance(v, (int, float)):
            raise TypeError(f"data[{i}] must be numeric")
        if math.isnan(v) or math.isinf(v):
            raise ValueError(f"data[{i}] must be finite")


def portfolio_variance(weights, cov_matrix):
    """Portfolio variance."""
    n = len(weights)
    if n != len(cov_matrix):
        raise ValueError("weights and cov_matrix must have same dimension")
    if any(len(row) != n for row in cov_matrix):
        raise ValueError("cov_matrix must be square")

    # w^T * Cov * w
    variance = 0.0
    for i in range(n):
        for j in range(n):
            variance += weights[i] * weights[j] * cov_matrix[i][j]

    return variance


def equal_weight(n):
    """Equal weight portfolio."""
    if n <= 0:
        raise ValueError(f"n must be positive, got {n}")
    return [1.0 / n] * n


def inverse_volatility(returns):
    """Inverse volatility weighting."""
    if not returns:
        raise ValueError("returns must be non-empty")

    n = len(returns)
    vols = []
    for r in returns:
        if not r:
            raise ValueError("return series must be non-empty")
        vols.append(std_dev(r, ddof=1))

    # Handle zero volatility
    inv_vols = [1.0 / v if v > 0 else 0.0 for v in vols]

    total = sum(inv_vols)
    if total == 0:
        return equal_weight(n)

    return [iv / total for iv in inv_vols]


def risk_contribution(weights, cov_matrix):
    """Risk contribution of each asset."""
    n = len(weights)
    if n != len(cov_matrix):
        raise ValueError("weights and cov_matrix must have same dimension")

    # Portfolio variance
    pv = portfolio_variance(weights, cov_matrix)

    if pv == 0:
        return [0.0] * n

    # Marginal risk contribution
    contributions = []
    for i in range(n):
        marginal = sum(cov_matrix[i][j] * weights[j] for j in range(n))
        rc = weights[i] * marginal / pv
        contributions.append(rc)

    return contributions


def risk_parity(returns, max_iter=1000):
    """Risk parity portfolio (equal risk contribution)."""
    if not returns:
        raise ValueError("returns must be non-empty")

    n = len(returns)

    # Calculate covariance matrix
    cov_matrix = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            cov_matrix[i][j] = covariance(returns[i], returns[j], ddof=1)

    # Equal risk contribution: weights such that each asset contributes equally to portfolio risk
    # Use iterative approach
    weights = equal_weight(n)

    for iteration in range(max_iter):
        # Calculate risk contributions
        rc = risk_contribution(weights, cov_matrix)

        # Calculate deviations from equal
        target = 1.0 / n
        deviations = [rc[i] - target for i in range(n)]

        # Adjust weights (gradient descent-like)
        new_weights = [weights[i] * (1 - 0.1 * deviations[i]) for i in range(n)]

        # Normalize
        total = sum(new_weights)
        if total > 0:
            new_weights = [w / total for w in new_weights]

        # Check convergence
        if max(abs(new_weights[i] - weights[i]) for i in range(n)) < 1e-8:
            weights = new_weights
            break

        weights = new_weights

    # Final normalization
    total = sum(weights)
    if total > 0:
        weights = [w / total for w in weights]

    return weights


def kelly_criterion(win_prob, win_loss_ratio):
    """Kelly criterion for optimal bet size."""
    _validate_probability(win_prob)
    if win_loss_ratio <= 0:
        raise ValueError(f"win_loss_ratio must be positive, got {win_loss_ratio}")

    if win_prob <= 0 or win_prob >= 1:
        return 0.0

    # Kelly: f* = (p * b - q) / b where b = win_loss_ratio, q = 1 - p
    q = 1 - win_prob
    f_star = (win_prob * win_loss_ratio - q) / win_loss_ratio

    return max(0.0, min(1.0, f_star))


def fractional_kelly(win_prob, win_loss_ratio, fraction=0.5):
    """Fractional Kelly criterion."""
    if fraction <= 0 or fraction > 1:
        raise ValueError(f"fraction must be in (0, 1], got {fraction}")

    full_kelly = kelly_criterion(win_prob, win_loss_ratio)
    return full_kelly * fraction


def mean_variance_optimization(returns, target_return=None, risk_aversion=1.0):
    """Mean-variance optimization (simplified)."""
    if not returns:
        raise ValueError("returns must be non-empty")

    n = len(returns)

    # Calculate expected returns and covariance matrix
    expected_returns = [mean(r) for r in returns]
    cov_matrix = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            cov_matrix[i][j] = covariance(returns[i], returns[j], ddof=1)

    # Simple optimization: use Markowitz formula
    inv_var = [1.0 / (cov_matrix[i][i] + 1e-10) for i in range(n)]

    # Combine with expected returns
    scores = [inv_var[i] * expected_returns[i] * risk_aversion for i in range(n)]

    # Normalize to sum to 1
    total = sum(scores)
    if total == 0:
        return equal_weight(n)

    weights = [s / total for s in scores]

    return weights


def efficient_frontier(returns, num_portfolios=50):
    """Generate efficient frontier portfolios."""
    if not returns:
        raise ValueError("returns must be non-empty")
    if num_portfolios <= 0:
        raise ValueError(f"num_portfolios must be positive, got {num_portfolios}")

    n = len(returns)
    expected_returns = [mean(r) for r in returns]
    cov_matrix = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            cov_matrix[i][j] = covariance(returns[i], returns[j], ddof=1)

    # Generate portfolios with varying risk aversion
    portfolios = []
    for i in range(num_portfolios):
        risk_aversion = 0.1 + i * (10.0 / num_portfolios)
        weights = mean_variance_optimization(returns, risk_aversion=risk_aversion)

        port_return = sum(weights[k] * expected_returns[k] for k in range(n))
        port_variance = portfolio_variance(weights, cov_matrix)
        port_risk = math.sqrt(port_variance)

        portfolios.append({
            "weights": weights,
            "expected_return": port_return,
            "risk": port_risk,
            "sharpe": port_return / port_risk if port_risk > 0 else 0.0,
        })

    return portfolios


def maximum_sharpe(returns, risk_free_rate=0.0):
    """Maximum Sharpe ratio portfolio."""
    if not returns:
        raise ValueError("returns must be non-empty")

    n = len(returns)
    expected_returns = [mean(r) for r in returns]

    # Simple: weight by excess return / variance
    excess_returns = [er - risk_free_rate for er in expected_returns]

    # Calculate covariance matrix
    cov_matrix = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            cov_matrix[i][j] = covariance(returns[i], returns[j], ddof=1)

    # Weight by excess return / variance
    weights = []
    for i in range(n):
        if cov_matrix[i][i] > 0:
            weights.append(excess_returns[i] / cov_matrix[i][i])
        else:
            weights.append(0.0)

    # Normalize
    total = sum(weights)
    if total == 0:
        return equal_weight(n)

    # Only positive weights
    weights = [max(0, w) for w in weights]
    total = sum(weights)
    if total == 0:
        return equal_weight(n)

    return [w / total for w in weights]


def minimum_variance(returns):
    """Minimum variance portfolio."""
    if not returns:
        raise ValueError("returns must be non-empty")

    n = len(returns)

    # Calculate covariance matrix
    cov_matrix = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            cov_matrix[i][j] = covariance(returns[i], returns[j], ddof=1)

    # Use inverse of diagonal (variance) for weights
    inv_var = [1.0 / (cov_matrix[i][i] + 1e-10) for i in range(n)]
    total = sum(inv_var)

    if total == 0:
        return equal_weight(n)

    return [iv / total for iv in inv_var]


def drawdown_analysis(prices):
    """Drawdown analysis."""
    if not prices:
        raise ValueError("prices must be non-empty")

    peak = prices[0]
    max_dd = 0.0
    max_dd_start = 0
    max_dd_end = 0
    current_dd_start = 0
    current_dd = 0.0

    drawdowns = []

    for i, price in enumerate(prices):
        if price > peak:
            peak = price
            current_dd_start = i
            current_dd = 0.0
        else:
            current_dd = (peak - price) / peak
            if current_dd > max_dd:
                max_dd = current_dd
                max_dd_start = current_dd_start
                max_dd_end = i

        drawdowns.append(current_dd)

    # Recovery factor
    total_return = (prices[-1] - prices[0]) / prices[0]
    recovery_factor = total_return / max_dd if max_dd > 0 else float("inf")

    return {
        "max_drawdown": max_dd,
        "max_drawdown_start": max_dd_start,
        "max_drawdown_end": max_dd_end,
        "drawdowns": drawdowns,
        "recovery_factor": recovery_factor,
        "current_drawdown": drawdowns[-1] if drawdowns else 0.0,
    }


def _validate_probability(p):
    if not isinstance(p, (int, float)):
        raise TypeError("p must be a number")
    if p < 0 or p > 1:
        raise ValueError(f"p must be in [0, 1], got {p}")