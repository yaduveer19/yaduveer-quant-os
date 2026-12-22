"""Time Series Analysis for YADUVEER QUANT OS."""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from .probability import (
    mean,
    variance,
    std_dev,
    normal_cdf,
    normal_pdf,
    normal_inv,
)


def _validate_series(data: List[float], min_length: int = 2) -> None:
    """Validate time series data."""
    if not isinstance(data, list):
        raise TypeError(f"data must be a list, got {type(data).__name__}")
    if len(data) < min_length:
        raise ValueError(f"data must have at least {min_length} elements, got {len(data)}")
    for i, v in enumerate(data):
        if not isinstance(v, (int, float)):
            raise TypeError(f"data[{i}] must be numeric, got {type(v).__name__}")
        if math.isnan(v) or math.isinf(v):
            raise ValueError(f"data[{i}] must be finite, got {v}")


def adf_test(data: List[float]) -> dict:
    """Augmented Dickey-Fuller test for stationarity."""
    _validate_series(data, 10)

    n = len(data)
    # Simple ADF implementation (simplified)
    # Estimate rho from regression: y_t = rho * y_{t-1} + error
    y = data[1:]
    x = data[:-1]

    n_obs = len(y)
    sum_xy = sum(x[i] * y[i] for i in range(n_obs))
    sum_xx = sum(x[i] * x[i] for i in range(n_obs))

    if sum_xx == 0:
        return {"statistic": 0.0, "p_value": 1.0, "is_stationary": False}

    rho = sum_xy / sum_xx
    residual = [y[i] - rho * x[i] for i in range(n_obs)]
    sigma = math.sqrt(sum(r * r for r in residual) / (n_obs - 1)) if n_obs > 1 else 0.0

    # t-statistic for rho = 1
    t_stat = (rho - 1.0) / (sigma / math.sqrt(sum_xx)) if sum_xx > 0 else 0.0

    # Approximate p-value (simplified)
    p_value = min(1.0, max(0.0, 0.5 - t_stat * 0.1))

    return {
        "statistic": t_stat,
        "p_value": p_value,
        "is_stationary": p_value < 0.05,
    }


def kpss_test(data: List[float]) -> dict:
    """KPSS test for stationarity."""
    _validate_series(data, 10)

    n = len(data)
    # Calculate mean
    m = mean(data)

    # Calculate cumulative sum of deviations
    cumsum = 0.0
    cumdevs = []
    for x in data:
        cumsum += x - m
        cumdevs.append(cumsum)

    # Calculate test statistic
    sigma2 = sum((x - m) ** 2 for x in data) / n
    stat = sum(c * c for c in cumdevs) / (n * n * sigma2) if sigma2 > 0 else 0.0

    # Approximate p-value
    p_value = min(1.0, max(0.0, 0.5 - stat * 0.5))

    return {
        "statistic": stat,
        "p_value": p_value,
        "is_stationary": p_value > 0.05,
    }


def acf(data: List[float], max_lag: int = 20) -> List[float]:
    """Autocorrelation function."""
    _validate_series(data, 3)

    n = len(data)
    m = mean(data)
    var = sum((x - m) ** 2 for x in data) / n

    if var == 0:
        return [0.0] * max_lag

    result = []
    for lag in range(1, max_lag + 1):
        if lag >= n:
            result.append(0.0)
            continue

        cov = sum((data[i] - m) * (data[i - lag] - m) for i in range(lag, n))
        corr = cov / ((n - lag) * var)
        result.append(corr)

    return result


def pacf(data: List[float], max_lag: int = 20) -> List[float]:
    """Partial autocorrelation function (simplified)."""
    _validate_series(data, 3)

    n = len(data)
    result = []

    for lag in range(1, max_lag + 1):
        if lag >= n:
            result.append(0.0)
            continue

        # Simplified PACF using Yule-Walker approximation
        if lag == 1:
            corr = acf(data, 1)[0]
            result.append(corr)
        else:
            # Approximate: subtract the effect of lower lags
            acf_vals = acf(data, lag)
            # Simple partial: correlation minus sum of lower lag contributions
            partial = acf_vals[lag - 1]
            for k in range(1, lag):
                partial -= (acf_vals[k - 1] / max(abs(acf_vals[k - 1]), 1e-10)) * acf_vals[lag - 1 - k]
            result.append(max(-1.0, min(1.0, partial)))

    return result


def autocorrelation(data: List[float], lag: int) -> float:
    """Autocorrelation at a specific lag."""
    _validate_series(data, 2)
    if lag <= 0 or lag >= len(data):
        raise ValueError(f"lag must be in [1, {len(data)-1}], got {lag}")

    m = mean(data)
    var = sum((x - m) ** 2 for x in data) / len(data)

    if var == 0:
        return 0.0

    cov = sum((data[i] - m) * (data[i - lag] - m) for i in range(lag, len(data)))
    return cov / ((len(data) - lag) * var)


def partial_autocorrelation(data: List[float], lag: int) -> float:
    """Partial autocorrelation at a specific lag (simplified)."""
    if lag <= 0 or lag >= len(data):
        raise ValueError(f"lag must be in [1, {len(data)-1}], got {lag}")

    # Use the pacf function and extract
    pacf_vals = pacf(data, lag)
    return pacf_vals[lag - 1]


def arma_forecast(data: List[float], p: int = 1, q: int = 1, horizon: int = 1) -> List[float]:
    """ARMA forecast (simplified)."""
    _validate_series(data, p + q + 5)

    # Simple AR(1) approximation
    n = len(data)
    m = mean(data)

    # Estimate AR(1) coefficient
    if n > 2:
        ac1 = autocorrelation(data, 1)
        ar_coef = ac1
    else:
        ar_coef = 0.0

    # Forecast
    last_val = data[-1]
    forecasts = []
    for h in range(1, horizon + 1):
        # Simple: mean revert with AR coefficient
        forecast = m + ar_coef ** h * (last_val - m)
        forecasts.append(forecast)

    return forecasts


def garch_volatility(data: List[float], omega: float = 0.01, alpha: float = 0.1, beta: float = 0.8) -> List[float]:
    """GARCH(1,1) volatility estimation."""
    _validate_series(data, 10)

    if omega <= 0 or alpha < 0 or beta < 0 or alpha + beta >= 1:
        raise ValueError("Invalid GARCH parameters: omega>0, alpha>=0, beta>=0, alpha+beta<1")

    n = len(data)
    # Calculate returns if not already
    returns = data

    # Initialize variance
    long_run_var = sum(r * r for r in returns) / n
    h = [long_run_var] * n

    # GARCH recursion
    for t in range(1, n):
        h[t] = omega + alpha * returns[t-1] ** 2 + beta * h[t-1]
        if h[t] < 0:
            h[t] = long_run_var  # Safety

    return [math.sqrt(max(0, ht)) for ht in h]


def hmm_fit(data: List[float], n_states: int = 2, max_iter: int = 100) -> dict:
    """Hidden Markov Model fitting (simplified)."""
    _validate_series(data, 10)

    # Simplified HMM - just cluster the data
    n = len(data)

    # Sort data to find state boundaries
    sorted_data = sorted(data)
    state_boundaries = []
    for i in range(1, n_states):
        idx = i * n // n_states
        state_boundaries.append(sorted_data[idx])

    # Assign states
    states = []
    for x in data:
        state = 0
        for boundary in state_boundaries:
            if x > boundary:
                state += 1
        states.append(min(state, n_states - 1))

    # Calculate emission means per state
    emission_means = []
    for s in range(n_states):
        state_values = [data[i] for i in range(n) if states[i] == s]
        if state_values:
            emission_means.append(mean(state_values))
        else:
            emission_means.append(0.0)

    # Transition matrix
    transition = [[0.0] * n_states for _ in range(n_states)]
    for i in range(n - 1):
        transition[states[i]][states[i + 1]] += 1.0

    # Normalize
    for i in range(n_states):
        row_sum = sum(transition[i])
        if row_sum > 0:
            transition[i] = [t / row_sum for t in transition[i]]
        else:
            transition[i] = [1.0 / n_states] * n_states

    return {
        "states": states,
        "transition_matrix": transition,
        "emission_means": emission_means,
        "n_states": n_states,
    }


def cointegration_test(series1: List[float], series2: List[float]) -> dict:
    """Cointegration test (Engle-Granger, simplified)."""
    if len(series1) != len(series2):
        raise ValueError("series1 and series2 must have the same length")
    _validate_series(series1, 10)
    _validate_series(series2, 10)

    # Engle-Granger: regress series1 on series2, test residuals for stationarity
    n = len(series1)

    # Simple linear regression
    x = series2
    y = series1
    mx = mean(x)
    my = mean(y)

    # Slope
    cov = sum((x[i] - mx) * (y[i] - my) for i in range(n))
    var_x = sum((xi - mx) ** 2 for xi in x)

    if var_x == 0:
        return {"statistic": 0.0, "p_value": 1.0, "is_cointegrated": False}

    slope = cov / var_x
    intercept = my - slope * mx

    # Residuals
    residuals = [y[i] - (intercept + slope * x[i]) for i in range(n)]

    # Test residuals for stationarity (ADF)
    adf_result = adf_test(residuals)

    return {
        "statistic": adf_result["statistic"],
        "p_value": adf_result["p_value"],
        "is_cointegrated": adf_result["is_stationary"],
        "slope": slope,
        "intercept": intercept,
    }


def kalman_filter(data: List[float], process_noise: float = 0.01, measurement_noise: float = 0.1) -> dict:
    """Kalman filter for state estimation."""
    _validate_series(data, 2)

    n = len(data)

    # Initialize
    x = [0.0] * n  # state estimate
    P = [0.0] * n  # error covariance
    x[0] = data[0]
    P[0] = 1.0

    filtered = [x[0]]
    predicted = [data[0]]

    for t in range(1, n):
        # Predict
        x_pred = x[t-1]
        P_pred = P[t-1] + process_noise

        # Update
        K = P_pred / (P_pred + measurement_noise)  # Kalman gain
        x[t] = x_pred + K * (data[t] - x_pred)
        P[t] = (1 - K) * P_pred

        filtered.append(x[t])
        predicted.append(x_pred)

    return {
        "filtered": filtered,
        "predicted": predicted,
        "final_state": x[-1],
        "final_covariance": P[-1],
    }


def change_point_detection(data: List[float], threshold: float = 2.0) -> List[int]:
    """Change point detection (simplified CUSUM)."""
    _validate_series(data, 10)

    n = len(data)
    m = mean(data)
    sd = std_dev(data, ddof=1)

    if sd == 0:
        return []

    # CUSUM
    cumsum = 0.0
    change_points = []

    for i, x in enumerate(data):
        cumsum += (x - m) / sd
        if abs(cumsum) > threshold:
            change_points.append(i)
            cumsum = 0.0  # Reset

    return change_points


def stationarity_test(data: List[float]) -> dict:
    """Combined stationarity test (ADF + KPSS)."""
    adf = adf_test(data)
    kpss = kpss_test(data)

    # Consensus: both tests must agree
    is_stat = adf["is_stationary"] and kpss["is_stationary"]

    return {
        "adf": adf,
        "kpss": kpss,
        "is_stationary": is_stat,
    }