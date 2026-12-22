"""Derivatives and Risk for YADUVEER QUANT OS."""

from __future__ import annotations

import math
from typing import List, Optional, Tuple

from .probability import normal_cdf, normal_pdf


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


def _validate_probability(p):
    if not isinstance(p, (int, float)):
        raise TypeError("p must be a number")
    if p < 0 or p > 1:
        raise ValueError(f"p must be in [0, 1], got {p}")


def _safe_exp(x):
    """Safely compute exp(x), avoiding overflow."""
    if x > 700:
        return float("inf")
    if x < -700:
        return 0.0
    return math.exp(x)


def _safe_log(x):
    """Safely compute log(x), avoiding domain errors."""
    if x <= 0:
        raise ValueError(f"log requires positive argument, got {x}")
    if x > 1e308:
        raise ValueError(f"log argument too large, got {x}")
    return math.log(x)


def black_scholes_call(S, K, T, r=0.0, sigma=0.2):
    """Black-Scholes call option price."""
    _validate_positive(S, "S")
    _validate_positive(K, "K")
    _validate_non_negative(T, "T")
    _validate_probability(sigma)
    _validate_numeric(r, "r")

    if T == 0:
        if S > K:
            return max(S - K, 0.0)
        else:
            return 0.0

    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)

    call_price = S * normal_cdf(d1) - K * math.exp(-r * T) * normal_cdf(d2)
    return max(call_price, 0.0)


def black_scholes_put(S, K, T, r=0.0, sigma=0.2):
    """Black-Scholes put option price."""
    _validate_positive(S, "S")
    _validate_positive(K, "K")
    _validate_non_negative(T, "T")
    _validate_probability(sigma)
    _validate_numeric(r, "r")

    if T == 0:
        if K > S:
            return max(K - S, 0.0)
        else:
            return 0.0

    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)

    put_price = K * math.exp(-r * T) * normal_cdf(-d2) - S * normal_cdf(-d1)
    return max(put_price, 0.0)


def delta(S, K, T, r=0.0, sigma=0.2):
    """Option delta."""
    _validate_positive(S, "S")
    _validate_positive(K, "K")
    _validate_non_negative(T, "T")
    _validate_probability(sigma)
    _validate_numeric(r, "r")

    if T == 0:
        if S > K:
            return 1.0
        elif S < K:
            return 0.0
        else:
            return 0.5

    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    return normal_cdf(d1)


def gamma(S, K, T, r=0.0, sigma=0.2):
    """Option gamma."""
    _validate_positive(S, "S")
    _validate_positive(K, "K")
    _validate_non_negative(T, "T")
    _validate_probability(sigma)
    _validate_numeric(r, "r")

    if T == 0:
        return 0.0

    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    return normal_pdf(d1) / (S * sigma * math.sqrt(T))


def vega(S, K, T, r=0.0, sigma=0.2):
    """Option vega."""
    _validate_positive(S, "S")
    _validate_positive(K, "K")
    _validate_non_negative(T, "T")
    _validate_probability(sigma)
    _validate_numeric(r, "r")

    if T == 0:
        return 0.0

    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    return S * normal_pdf(d1) * math.sqrt(T) / 100.0  # per 1% vol change


def theta(S, K, T, r=0.0, sigma=0.2):
    """Option theta."""
    _validate_positive(S, "S")
    _validate_positive(K, "K")
    _validate_non_negative(T, "T")
    _validate_probability(sigma)
    _validate_numeric(r, "r")

    if T == 0:
        return 0.0

    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)

    # Negative theta typically (time decay)
    theta_val = -(S * normal_pdf(d1) * sigma / (2.0 * math.sqrt(T)) + r * K * math.exp(-r * T) * normal_cdf(d2)) / 365.0
    return theta_val


def rho(S, K, T, r=0.0, sigma=0.2):
    """Option rho."""
    _validate_positive(S, "S")
    _validate_positive(K, "K")
    _validate_non_negative(T, "T")
    _validate_probability(sigma)
    _validate_numeric(r, "r")

    if T == 0:
        return 0.0

    d2 = (math.log(S / K) + (r - 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    return K * T * math.exp(-r * T) * normal_cdf(d2)


def implied_volatility(S, K, T, r, market_price, option_type="call"):
    """Implied volatility via Newton-Raphson."""
    _validate_positive(S, "S")
    _validate_positive(K, "K")
    _validate_non_negative(T, "T")
    _validate_numeric(r, "r")
    _validate_positive(market_price, "market_price")

    if option_type not in ("call", "put"):
        raise ValueError(f"option_type must be 'call' or 'put', got {option_type}")

    # Newton-Raphson iteration
    sigma = 0.2  # Initial guess

    for i in range(100):  # Max iterations
        # Price with current sigma
        if option_type == "call":
            price = black_scholes_call(S, K, T, r, sigma)
        else:
            price = black_scholes_put(S, K, T, r, sigma)

        # Difference between market and model
        diff = price - market_price

        if abs(diff) < 1e-8:
            return max(sigma, 0.001)

        # Derivative (vega)
        vega_val = vega(S, K, T, r, sigma)

        if vega_val < 1e-10:
            break

        # Newton update
        sigma = sigma - diff / vega_val
        sigma = max(sigma, 0.001)  # Don't go negative

    return max(sigma, 0.001)


def option_greeks(S, K, T, r=0.0, sigma=0.2):
    """Calculate all option Greeks."""
    _validate_positive(S, "S")
    _validate_positive(K, "K")
    _validate_non_negative(T, "T")
    _validate_probability(sigma)
    _validate_numeric(r, "r")

    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)

    return {
        "delta": normal_cdf(d1),
        "gamma": normal_pdf(d1) / (S * sigma * math.sqrt(T)),
        "vega": S * normal_pdf(d1) * math.sqrt(T) / 100.0,
        "theta": -(S * normal_pdf(d1) * sigma / (2.0 * math.sqrt(T)) + r * K * math.exp(-r * T) * normal_cdf(d2)) / 365.0,
        "rho": K * T * math.exp(-r * T) * normal_cdf(d2),
    }


def funding_rate(long_rate, short_rate, time_fraction=1.0):
    """Funding rate between long and short positions."""
    _validate_positive(long_rate, "long_rate")
    _validate_positive(short_rate, "short_rate")
    _validate_non_negative(time_fraction, "time_fraction")

    return (long_rate - short_rate) * time_fraction / 4.0  # Quarterly funding


def basis(spot_price, futures_price, cost_of_carry=0.0):
    """Futures basis."""
    _validate_positive(spot_price, "spot_price")
    _validate_positive(futures_price, "futures_price")
    _validate_numeric(cost_of_carry, "cost_of_carry")

    return futures_price - spot_price - cost_of_carry


def volatility_surface(S_grid, T_grid, prices):
    """Volatility surface from option prices."""
    if len(S_grid) == 0 or len(T_grid) == 0:
        raise ValueError("S_grid and T_grid must be non-empty")
    if len(prices) != len(S_grid):
        raise ValueError("prices must have same S count as S_grid")
    if any(len(row) != len(T_grid) for row in prices):
        raise ValueError("prices rows must have same T count as T_grid")

    return {
        "S_grid": S_grid,
        "T_grid": T_grid,
        "prices": prices,
    }


def option_price(S, K, T, r=0.0, sigma=0.2, option_type="call"):
    """General option price calculator."""
    _validate_positive(S, "S")
    _validate_positive(K, "K")
    _validate_non_negative(T, "T")
    _validate_probability(sigma)
    _validate_numeric(r, "r")
    _validate_positive(S, "S")

    if option_type == "call":
        return black_scholes_call(S, K, T, r, sigma)
    elif option_type == "put":
        return black_scholes_put(S, K, T, r, sigma)
    else:
        raise ValueError(f"option_type must be 'call' or 'put', got {option_type}")


def _validate_numeric(x, name):
    if not isinstance(x, (int, float)):
        raise TypeError(f"{name} must be a number")
    if math.isnan(x) or math.isinf(x):
        raise ValueError(f"{name} must be finite")