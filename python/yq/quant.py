"""Quant formula library (QF-001 .. QF-069 subset + helpers).

Every function is pure, deterministic and returns None when an input is missing
or invalid, following docs/QUANT_FORMULA_CATALOG.md. Unit tests live in
tests/test_quant.py and check the verified Phase 0 examples.
"""
from __future__ import annotations

import math
import random
from typing import Iterable, Sequence


def _ok(*vals: float | None) -> bool:
    return all(v is not None and isinstance(v, (int, float)) and v == v for v in vals)


# ---------------------------------------------------------------- QF-001..003
def spread(best_bid: float | None, best_ask: float | None) -> float | None:
    """QF-001: spread = ask - bid. None on crossed/one-sided book."""
    if not _ok(best_bid, best_ask) or best_ask <= best_bid:
        return None
    return best_ask - best_bid


def mid_price(best_bid: float | None, best_ask: float | None) -> float | None:
    """QF-002: mid = (ask + bid) / 2."""
    if not _ok(best_bid, best_ask) or best_ask < best_bid:
        return None
    return (best_ask + best_bid) / 2.0


def relative_spread_bps(best_bid: float | None, best_ask: float | None) -> float | None:
    s = spread(best_bid, best_ask)
    m = mid_price(best_bid, best_ask)
    if s is None or not m:
        return None
    return s / m * 10_000.0


def microprice(best_bid: float, bid_qty: float, best_ask: float, ask_qty: float) -> float | None:
    """QF-003: (P_a * Q_b + P_b * Q_a) / (Q_b + Q_a)."""
    if not _ok(best_bid, bid_qty, best_ask, ask_qty):
        return None
    if bid_qty <= 0 or ask_qty <= 0 or best_ask <= best_bid:
        return None
    return (best_ask * bid_qty + best_bid * ask_qty) / (bid_qty + ask_qty)


# ---------------------------------------------------------------- QF-004..005
def order_book_imbalance(bid_depth: float, ask_depth: float) -> float | None:
    """QF-004: (B - A) / (B + A), range [-1, 1]."""
    if not _ok(bid_depth, ask_depth):
        return None
    total = bid_depth + ask_depth
    if total <= 0:
        return None
    return (bid_depth - ask_depth) / total


def ofi_step(
    pb0: float, qb0: float, pa0: float, qa0: float,
    pb1: float, qb1: float, pa1: float, qa1: float,
) -> float | None:
    """QF-005: Cont-Kukanov-Stoikov one-step Order Flow Imbalance."""
    if not _ok(pb0, qb0, pa0, qa0, pb1, qb1, pa1, qa1):
        return None
    e_bid = (qb1 if pb1 >= pb0 else 0.0) - (qb0 if pb1 <= pb0 else 0.0)
    e_ask = -(qa1 if pa1 <= pa0 else 0.0) + (qa0 if pa1 >= pa0 else 0.0)
    return e_bid + e_ask


# ---------------------------------------------------------------- flow / volume
def cvd(deltas: Iterable[float]) -> float:
    """Cumulative Volume Delta over a sequence of signed deltas."""
    return float(sum(deltas))


def vwap(prices: Sequence[float], volumes: Sequence[float]) -> float | None:
    """VWAP = sum(p*v) / sum(v)."""
    if not prices or not volumes or len(prices) != len(volumes):
        return None
    tv = float(sum(volumes))
    if tv <= 0:
        return None
    return float(sum(p * v for p, v in zip(prices, volumes)) / tv)


def taker_delta(volume: float, taker_buy_base: float) -> float:
    """Aggressor delta = buy - sell = 2*taker_buy - volume (base units)."""
    return 2.0 * taker_buy_base - volume


# ---------------------------------------------------------------- QF-030..039 vol
def realized_volatility(prices: Sequence[float]) -> float | None:
    """Close-to-close RV over the window: sqrt(sum of squared log returns)."""
    if len(prices) < 2 or any(p is None or p <= 0 for p in prices):
        return None
    return math.sqrt(sum(math.log(prices[i] / prices[i - 1]) ** 2 for i in range(1, len(prices))))


def parkinson_vol(high: float, low: float) -> float | None:
    """QF Parkinson single-bar: sqrt(ln(H/L)^2 / (4 ln 2))."""
    if not _ok(high, low) or high <= 0 or low <= 0 or high < low:
        return None
    return math.sqrt(math.log(high / low) ** 2 / (4.0 * math.log(2.0)))


def garman_klass_vol(high: float, low: float, open_: float, close: float) -> float | None:
    """Garman-Klass single-bar estimator."""
    if not _ok(high, low, open_, close) or min(high, low, open_, close) <= 0 or high < low:
        return None
    return math.sqrt(
        0.5 * math.log(high / low) ** 2
        - (2.0 * math.log(2.0) - 1.0) * math.log(close / open_) ** 2
    )


def ewma_volatility(returns: Sequence[float], lam: float = 0.94) -> float | None:
    """EWMA volatility (RiskMetrics): sqrt of EWMA variance of returns."""
    if not returns:
        return None
    var = returns[0] ** 2
    for r in returns[1:]:
        var = lam * var + (1.0 - lam) * r * r
    return math.sqrt(max(var, 0.0))


# ---------------------------------------------------------------- indicators
def sma(values: Sequence[float], period: int) -> list[float | None]:
    out: list[float | None] = []
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= period:
            s -= values[i - period]
        out.append(s / period if i >= period - 1 else None)
    return out


def ema(values: Sequence[float], period: int) -> list[float | None]:
    out: list[float | None] = []
    k = 2.0 / (period + 1.0)
    prev: float | None = None
    for i, v in enumerate(values):
        if i == period - 1:
            prev = sum(values[:period]) / period
        elif i >= period and prev is not None:
            prev = v * k + prev * (1.0 - k)
        out.append(prev)
    return out


def rsi(closes: Sequence[float], period: int = 14) -> float | None:
    if len(closes) < period + 1:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    avg_g, avg_l = gains / period, losses / period
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (period - 1) + max(d, 0.0)) / period
        avg_l = (avg_l * (period - 1) + max(-d, 0.0)) / period
    if avg_l == 0:
        return 100.0 if avg_g > 0 else 50.0
    rs = avg_g / avg_l
    return 100.0 - 100.0 / (1.0 + rs)


def true_range(high: float, low: float, prev_close: float) -> float:
    return max(high - low, abs(high - prev_close), abs(low - prev_close))


def atr(highs: Sequence[float], lows: Sequence[float], closes: Sequence[float], period: int = 14) -> float | None:
    if len(closes) < period + 1:
        return None
    trs = [true_range(highs[i], lows[i], closes[i - 1]) for i in range(1, len(closes))]
    prev = sum(trs[:period]) / period
    for tr in trs[period:]:
        prev = (prev * (period - 1) + tr) / period
    return prev


def zscore(values: Sequence[float], lookback: int = 20) -> float | None:
    window = list(values[-lookback:])
    if len(window) < 2:
        return None
    m = sum(window) / len(window)
    var = sum((x - m) ** 2 for x in window) / len(window)
    sd = math.sqrt(var)
    if sd == 0:
        return 0.0
    return (window[-1] - m) / sd


def roc(closes: Sequence[float], period: int) -> float | None:
    if len(closes) <= period or closes[-1 - period] == 0:
        return None
    return (closes[-1] / closes[-1 - period] - 1.0) * 100.0


def linreg_slope(values: Sequence[float]) -> float | None:
    n = len(values)
    if n < 2:
        return None
    xs = range(n)
    mx = (n - 1) / 2.0
    my = sum(values) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, values)) / den


def volume_profile(candles: Sequence[dict], bins: int = 24) -> dict | None:
    """Approximate candle volume profile: POC, VAH, VAL (70% value area)."""
    if not candles:
        return None
    lo = min(c["low"] for c in candles)
    hi = max(c["high"] for c in candles)
    if hi <= lo or bins < 2:
        return None
    width = (hi - lo) / bins
    vols = [0.0] * bins
    for c in candles:
        tp = (c["high"] + c["low"] + c["close"]) / 3.0
        idx = min(bins - 1, max(0, int((tp - lo) / width)))
        vols[idx] += c["volume"]
    total = sum(vols)
    if total <= 0:
        return None
    poc_idx = max(range(bins), key=lambda i: vols[i])
    covered = vols[poc_idx]
    left = right = poc_idx
    target = 0.7 * total
    while covered < target and (left > 0 or right < bins - 1):
        take_l = vols[left - 1] if left > 0 else -1.0
        take_r = vols[right + 1] if right < bins - 1 else -1.0
        if take_l >= take_r and left > 0:
            left -= 1
            covered += vols[left]
        elif right < bins - 1:
            right += 1
            covered += vols[right]
        else:
            break
    return {
        "poc": lo + (poc_idx + 0.5) * width,
        "vah": lo + (right + 1) * width,
        "val": lo + left * width,
        "low": lo,
        "high": hi,
        "bins": bins,
    }


# ---------------------------------------------------------------- derivatives / options
def basis_annualized(futures_price: float, spot_price: float, days: float) -> float | None:
    if not _ok(futures_price, spot_price, days) or spot_price <= 0 or days <= 0:
        return None
    return (futures_price - spot_price) / spot_price * (365.0 / days)


def funding_annualized(rate: float, intervals_per_day: float = 3.0) -> float:
    return rate * intervals_per_day * 365.0


def dollar_gex(spot: float, gamma: float, open_interest: float, multiplier: float = 1.0, dealer_sign: float = 1.0) -> float | None:
    """Dollar gamma exposure per 1% move: 0.01 * S^2 * dealer_sign * gamma * OI * mult.

    dealer_sign is an explicit assumption (C1: calls +1, puts -1), not observed.
    """
    if not _ok(spot, gamma, open_interest, multiplier, dealer_sign):
        return None
    return 0.01 * spot * spot * (dealer_sign * gamma * open_interest * multiplier)


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def bs_price(side: str, s: float, k: float, t: float, r: float, sigma: float) -> float | None:
    """Black-Scholes European price. side = 'CALL' | 'PUT'."""
    if not _ok(s, k, t, r, sigma) or s <= 0 or k <= 0 or t <= 0 or sigma <= 0:
        return None
    d1 = (math.log(s / k) + (r + 0.5 * sigma * sigma) * t) / (sigma * math.sqrt(t))
    d2 = d1 - sigma * math.sqrt(t)
    if side.upper() == "CALL":
        return s * norm_cdf(d1) - k * math.exp(-r * t) * norm_cdf(d2)
    return k * math.exp(-r * t) * norm_cdf(-d2) - s * norm_cdf(-d1)


def bs_greeks(side: str, s: float, k: float, t: float, r: float, sigma: float) -> dict | None:
    """Return price, delta, gamma, vega, theta (per year), rho for a European option."""
    if not _ok(s, k, t, r, sigma) or s <= 0 or k <= 0 or t <= 0 or sigma <= 0:
        return None
    sqt = math.sqrt(t)
    d1 = (math.log(s / k) + (r + 0.5 * sigma * sigma) * t) / (sigma * sqt)
    d2 = d1 - sigma * sqt
    disc = math.exp(-r * t)
    pdf = norm_pdf(d1)
    gamma = pdf / (s * sigma * sqt)
    vega = s * pdf * sqt
    theta_common = -(s * pdf * sigma) / (2.0 * sqt)
    if side.upper() == "CALL":
        price = s * norm_cdf(d1) - k * disc * norm_cdf(d2)
        delta = norm_cdf(d1)
        theta = theta_common - r * k * disc * norm_cdf(d2)
        rho = k * t * disc * norm_cdf(d2)
    else:
        price = k * disc * norm_cdf(-d2) - s * norm_cdf(-d1)
        delta = norm_cdf(d1) - 1.0
        theta = theta_common + r * k * disc * norm_cdf(-d2)
        rho = -k * t * disc * norm_cdf(-d2)
    return {
        "price": price, "delta": delta, "gamma": gamma, "vega": vega,
        "theta": theta, "theta_per_day": theta / 365.0, "rho": rho,
    }


def implied_vol(side: str, price: float, s: float, k: float, t: float, r: float) -> float | None:
    """Implied volatility by bisection on Black-Scholes price. Returns None if no bracket."""
    if not _ok(price, s, k, t, r) or price <= 0 or t <= 0:
        return None
    lo, hi = 1e-4, 5.0
    for _ in range(80):
        mid = (lo + hi) / 2.0
        p = bs_price(side, s, k, t, r, mid)
        if p is None:
            return None
        if p > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2.0


# ---------------------------------------------------------------- portfolio / challenge math
def expectancy(win_prob: float, avg_win: float, avg_loss: float, cost: float = 0.0) -> float:
    """Expected value per trade in quote units: p*W - (1-p)*L - cost."""
    return win_prob * avg_win - (1.0 - win_prob) * avg_loss - cost


def kelly_fraction(win_prob: float, win: float, loss: float) -> float | None:
    if loss <= 0:
        return None
    b = win / loss
    return win_prob - (1.0 - win_prob) / b


def risk_of_ruin(win_prob: float, units: int = 10) -> float | None:
    """Gambler's ruin for a unit random walk: ((1-p)/p)^units when p > 0.5."""
    if win_prob <= 0.5 or win_prob >= 1.0:
        return None
    return ((1.0 - win_prob) / win_prob) ** units


def max_drawdown(equity: Sequence[float]) -> float:
    if not equity:
        return 0.0
    peak = equity[0]
    mdd = 0.0
    for v in equity:
        peak = max(peak, v)
        if peak > 0:
            mdd = max(mdd, (peak - v) / peak)
    return mdd


def profit_factor(pnls: Sequence[float]) -> float | None:
    gross_w = sum(p for p in pnls if p > 0)
    gross_l = -sum(p for p in pnls if p < 0)
    if gross_l == 0:
        return None if gross_w == 0 else float("inf")
    return gross_w / gross_l


def sharpe_ratio(returns: Sequence[float], periods_per_year: float) -> float | None:
    n = len(returns)
    if n < 2:
        return None
    m = sum(returns) / n
    var = sum((r - m) ** 2 for r in returns) / (n - 1)
    sd = math.sqrt(var)
    if sd == 0:
        return None
    return (m / sd) * math.sqrt(periods_per_year)


def sortino_ratio(returns: Sequence[float], periods_per_year: float) -> float | None:
    n = len(returns)
    if n < 2:
        return None
    m = sum(returns) / n
    down = [min(r, 0.0) ** 2 for r in returns]
    dd = math.sqrt(sum(down) / n)
    if dd == 0:
        return None
    return (m / dd) * math.sqrt(periods_per_year)


def challenge_multiple(start_usd: float, goal_usd: float) -> float:
    if start_usd <= 0:
        return float("inf")
    return goal_usd / start_usd


def required_growth_per_trade(multiple: float, trades: int) -> float | None:
    if multiple <= 0 or trades <= 0:
        return None
    return multiple ** (1.0 / trades) - 1.0


def gross_up(net_growth: float, cost_fraction: float) -> float | None:
    if cost_fraction >= 1.0:
        return None
    return (1.0 + net_growth) / (1.0 - cost_fraction) - 1.0


def log_growth_per_trade(win_prob: float, win_frac: float, loss_frac: float) -> float:
    """Expected log-equity growth per trade for fractional wins/losses."""
    if loss_frac >= 1.0 or loss_frac <= 0 or win_frac <= 0:
        return float("-inf")
    g = 0.0
    if win_prob > 0:
        g += win_prob * math.log(1.0 + win_frac)
    if win_prob < 1:
        g += (1.0 - win_prob) * math.log(1.0 - loss_frac)
    return g


def trades_to_target(win_prob: float, risk_frac: float, rr: float, target_multiple: float) -> dict | None:
    """Planning tool only. Returns expected log growth/trade and approximate trade count."""
    if target_multiple <= 1.0 or risk_frac <= 0 or rr <= 0:
        return None
    g = log_growth_per_trade(win_prob, risk_frac * rr, risk_frac)
    if g <= 0:
        return {"growth_per_trade": g, "trades_needed": None}
    return {"growth_per_trade": g, "trades_needed": math.log(target_multiple) / g}


def monte_carlo_challenge(
    win_prob: float,
    win_frac: float,
    loss_frac: float,
    trades: int,
    target_multiple: float,
    runs: int = 5000,
    seed: int = 42,
    ruin_fraction: float = 0.01,
) -> dict:
    """QF-064 deterministic Monte Carlo. Simulated outcome distribution, never a forecast."""
    rng = random.Random(seed)
    finals: list[float] = []
    hits = 0
    ruins = 0
    for _ in range(runs):
        eq = 1.0
        peak = 1.0
        mdd = 0.0
        for _t in range(trades):
            if rng.random() < win_prob:
                eq *= 1.0 + win_frac
            else:
                eq *= 1.0 - loss_frac
            peak = max(peak, eq)
            if peak > 0:
                mdd = max(mdd, (peak - eq) / peak)
            if eq < ruin_fraction:
                break
        finals.append(eq)
        if eq >= target_multiple:
            hits += 1
        if eq < ruin_fraction:
            ruins += 1
    finals.sort()

    def pct(p: float) -> float:
        idx = min(len(finals) - 1, max(0, int(p * (len(finals) - 1))))
        return finals[idx]

    return {
        "runs": runs, "trades": trades, "seed": seed,
        "p_reach_target": hits / runs,
        "p_ruin": ruins / runs,
        "median_final": pct(0.5),
        "p05_final": pct(0.05),
        "p95_final": pct(0.95),
        "mean_final": sum(finals) / runs,
        "max_final": finals[-1],
    }


def walk_the_book(levels: Sequence[Sequence[float]], qty: float, side: str, best_mid: float) -> dict | None:
    """QF-067: VWAP fill and slippage bps for a market order walking L2 levels."""
    if not levels or qty <= 0 or best_mid <= 0:
        return None
    remaining = qty
    cost = 0.0
    for px, q in levels:
        if q <= 0:
            continue
        take = min(remaining, q)
        cost += take * px
        remaining -= take
        if remaining <= 1e-12:
            break
    if remaining > 1e-12:
        return None
    vwap_fill = cost / qty
    sign = 1.0 if side.upper() in ("BUY", "LONG") else -1.0
    slip = sign * (vwap_fill - best_mid) / best_mid * 10_000.0
    return {"qty": qty, "vwap_fill": vwap_fill, "slippage_bps": slip, "notional": cost}
