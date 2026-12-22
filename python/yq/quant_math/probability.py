"""Probability and Statistics for YADUVEER QUANT OS."""

from __future__ import annotations

import math


def _validate_numeric(x, name):
    if not isinstance(x, (int, float)):
        raise TypeError(f"{name} must be a number")
    if math.isnan(x) or math.isinf(x):
        raise ValueError(f"{name} must be finite")


def _validate_positive(x, name):
    _validate_numeric(x, name)
    if x <= 0:
        raise ValueError(f"{name} must be positive")


def _validate_probability(p):
    _validate_numeric(p, "p")
    if p < 0 or p > 1:
        raise ValueError(f"p must be in [0, 1]")


def normal_pdf(x, mu=0.0, sigma=1.0):
    _validate_numeric(x, "x")
    _validate_numeric(mu, "mu")
    _validate_positive(sigma, "sigma")
    z = (x - mu) / sigma
    if abs(z) > 38.0:
        return 0.0
    return (1.0 / (sigma * math.sqrt(2.0 * math.pi))) * math.exp(-0.5 * z * z)


def normal_cdf(x, mu=0.0, sigma=1.0):
    _validate_numeric(x, "x")
    _validate_numeric(mu, "mu")
    _validate_positive(sigma, "sigma")
    z = (x - mu) / (sigma * math.sqrt(2.0))
    return 0.5 * (1.0 + math.erf(z))


def normal_inv(p, mu=0.0, sigma=1.0):
    _validate_probability(p)
    _validate_numeric(mu, "mu")
    _validate_positive(sigma, "sigma")
    if p == 0.0:
        return float("-inf")
    if p == 1.0:
        return float("inf")
    if hasattr(math, "erfinv"):
        z = math.sqrt(2.0) * math.erfinv(2.0 * p - 1.0)
    else:
        a = 0.147
        ln = math.log(1.0 - (2.0 * p - 1.0) ** 2)
        z = math.copysign(math.sqrt(math.sqrt((-2.0 / (math.pi * a)) * ln - (math.log(-ln) / 2.0 / a) + (1.0 / a))), 2.0 * p - 1.0)
    return mu + sigma * z


def binomial_probability(n, k, p):
    if not isinstance(n, int) or n < 0:
        raise ValueError("n must be non-negative integer")
    if not isinstance(k, int) or k < 0 or k > n:
        raise ValueError("k must be in [0, n]")
    _validate_probability(p)
    if p == 0:
        return 1.0 if k == 0 else 0.0
    if p == 1:
        return 1.0 if k == n else 0.0
    log_comb = math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
    log_p = math.log(p)
    log_q = math.log(1 - p)
    return math.exp(log_comb + k * log_p + (n - k) * log_q)


def poisson_probability(lam, k):
    if lam < 0:
        raise ValueError("lam must be non-negative")
    if not isinstance(k, int) or k < 0:
        raise ValueError("k must be non-negative integer")
    if lam == 0:
        return 1.0 if k == 0 else 0.0
    log_prob = k * math.log(lam) - lam - math.lgamma(k + 1)
    return math.exp(log_prob)


def exponential_cdf(x, lam=1.0):
    _validate_numeric(x, "x")
    _validate_positive(lam, "lam")
    if x < 0:
        return 0.0
    return 1.0 - math.exp(-lam * x)


def mean(data):
    if not data:
        raise ValueError("data must be non-empty")
    for i, v in enumerate(data):
        _validate_numeric(v, f"data[{i}]")
    return sum(data) / len(data)


def variance(data, ddof=0):
    if not data:
        raise ValueError("data must be non-empty")
    if ddof >= len(data):
        raise ValueError("ddof must be less than data length")
    m = mean(data)
    sq_diffs = [(x - m) ** 2 for x in data]
    return sum(sq_diffs) / (len(data) - ddof)


def std_dev(data, ddof=0):
    return math.sqrt(variance(data, ddof))


def covariance(data_x, data_y, ddof=0):
    if len(data_x) != len(data_y):
        raise ValueError("data_x and data_y must have same length")
    if not data_x:
        raise ValueError("data must be non-empty")
    if ddof >= len(data_x):
        raise ValueError("ddof must be less than data length")
    mx = mean(data_x)
    my = mean(data_y)
    cov = sum((x - mx) * (y - my) for x, y in zip(data_x, data_y))
    return cov / (len(data_x) - ddof)


def correlation(data_x, data_y):
    if len(data_x) != len(data_y):
        raise ValueError("data_x and data_y must have same length")
    if not data_x:
        raise ValueError("data must be non-empty")
    cov = covariance(data_x, data_y, ddof=1)
    sx = std_dev(data_x, ddof=1)
    sy = std_dev(data_y, ddof=1)
    if sx == 0 or sy == 0:
        return 0.0
    return cov / (sx * sy)


def skewness(data):
    if len(data) < 3:
        raise ValueError("data must have at least 3 elements")
    m = mean(data)
    n = len(data)
    s = std_dev(data, ddof=0)
    if s == 0:
        return 0.0
    return (1.0 / n) * sum(((x - m) / s) ** 3 for x in data)


def kurtosis(data):
    if len(data) < 4:
        raise ValueError("data must have at least 4 elements")
    m = mean(data)
    n = len(data)
    s = std_dev(data, ddof=0)
    if s == 0:
        return 0.0
    return (1.0 / n) * sum(((x - m) / s) ** 4 for x in data) - 3.0


def sharpe_ratio(returns, risk_free_rate=0.0):
    if not returns:
        raise ValueError("returns must be non-empty")
    _validate_numeric(risk_free_rate, "risk_free_rate")
    mean_ret = mean(returns)
    std = std_dev(returns, ddof=1)
    if std == 0:
        return 0.0
    return (mean_ret - risk_free_rate) / std


def sortino_ratio(returns, risk_free_rate=0.0):
    if not returns:
        raise ValueError("returns must be non-empty")
    _validate_numeric(risk_free_rate, "risk_free_rate")
    mean_ret = mean(returns)
    downside_returns = [r for r in returns if r < risk_free_rate]
    if not downside_returns:
        return float("inf") if mean_ret > risk_free_rate else 0.0
    downside_sq = sum((r - risk_free_rate) ** 2 for r in downside_returns)
    downside_dev = math.sqrt(downside_sq / len(returns))
    if downside_dev == 0:
        return 0.0
    return (mean_ret - risk_free_rate) / downside_dev


def max_drawdown(prices):
    if not prices:
        raise ValueError("prices must be non-empty")
    if len(prices) < 2:
        return 0.0
    for i, p in enumerate(prices):
        _validate_positive(p, f"prices[{i}]")
    peak = prices[0]
    max_dd = 0.0
    for price in prices:
        if price > peak:
            peak = price
        dd = (peak - price) / peak
        if dd > max_dd:
            max_dd = dd
    return max_dd


def value_at_risk(returns, confidence=0.95):
    if not returns:
        raise ValueError("returns must be non-empty")
    _validate_probability(confidence)
    if confidence <= 0 or confidence >= 1:
        raise ValueError("confidence must be in (0, 1)")
    sorted_returns = sorted(returns)
    index = int((1 - confidence) * len(sorted_returns))
    index = max(0, min(index, len(sorted_returns) - 1))
    var = -sorted_returns[index]
    return max(0.0, var)


def conditional_value_at_risk(returns, confidence=0.95):
    if not returns:
        raise ValueError("returns must be non-empty")
    _validate_probability(confidence)
    if confidence <= 0 or confidence >= 1:
        raise ValueError("confidence must be in (0, 1)")
    sorted_returns = sorted(returns)
    threshold_index = int((1 - confidence) * len(sorted_returns))
    threshold_index = max(1, min(threshold_index, len(sorted_returns) - 1))
    tail_returns = sorted_returns[:threshold_index]
    if not tail_returns:
        return 0.0
    cvar = -sum(tail_returns) / len(tail_returns)
    return max(0.0, cvar)


def _incomplete_beta(a, b, x):
    if x < 0 or x > 1:
        raise ValueError("x must be in [0, 1]")
    if x == 0:
        return 0.0
    if x == 1:
        return 1.0
    if x < (a + 1) / (a + b + 2):
        return _incomplete_beta_cf(a, b, x)
    else:
        return 1.0 - _incomplete_beta_cf(b, a, 1.0 - x)


def _incomplete_beta_cf(a, b, x):
    epsilon = 1e-12
    max_iter = 1000
    am = 1.0
    bm = 1.0
    cm = 1.0
    prefix = math.exp(math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b) + a * math.log(x) + b * math.log(1.0 - x))
    for m in range(1, max_iter + 1):
        d = (m - 1) * (m - 1) / (a + 2 * m - 1)
        d2 = (m - 1) * (m - 1) / (b + 2 * m - 1)
        am = am * (1.0 + d)
        bm = bm * (1.0 + d2)
        cm = am * bm
        if abs(cm - 1.0) < epsilon:
            break
    return prefix / cm


def _lower_incomplete_gamma(s, x):
    if x < 0:
        raise ValueError("x must be non-negative")
    if x == 0:
        return 0.0
    epsilon = 1e-12
    max_iter = 1000
    term = 1.0 / s
    sum_val = term
    for n in range(1, max_iter + 1):
        term *= x / (s + n)
        sum_val += term
        if abs(term) < epsilon * sum_val:
            break
    return sum_val * math.exp(-x + s * math.log(x) - math.lgamma(s))