"""Portfolio Research & Mathematical Capital Challenge Simulator (Phase 4).

Provides:
  - Multi-symbol exposure, correlation matrix, portfolio vol, HHI concentration,
    concurrent trade risk, funding exposure, stress scenarios
  - Inverse-volatility risk allocation
  - Theoretical fractional Kelly (strictly capped research estimate, never default aggressive sizing)
  - Enhanced Capital Challenge Simulator (INR 1,000 -> USD 1,000,000 math) —
    strictly labelled THEORETICAL SIMULATION, never promises profitability or escalates leverage.
"""
from __future__ import annotations

import math
import random
from typing import Any, Mapping, Sequence

from .. import quant as q
from . import features as fe

PORTFOLIO_VERSION = "portfolio_v4.0"


def analyze_portfolio(
    positions: Sequence[dict],
    equity_usd: float,
    *,
    returns_by_symbol: Mapping[str, Sequence[float]] | None = None,
    funding_rates_8h: Mapping[str, float] | None = None,
    shock_pcts: Sequence[float] = (-0.02, -0.05, -0.10),
) -> dict[str, Any]:
    """Compute portfolio risk, exposure, concentration, correlation, funding & stress."""
    eq = float(equity_usd or 0.0)
    if eq <= 0:
        return {"ok": False, "reason": "NON_POSITIVE_EQUITY"}

    exposures: dict[str, float] = {}
    signed_exposures: dict[str, float] = {}
    risk_dollars: dict[str, float] = {}
    gross = net = 0.0
    funding_daily = 0.0

    for p in positions or []:
        sym = str(p.get("symbol") or "UNKNOWN").upper()
        notional = abs(float(p.get("notional_usd") or (float(p.get("qty") or 0.0) * float(p.get("entry") or 0.0))))
        sign = 1.0 if str(p.get("side") or "LONG").upper() in ("LONG", "BUY") else -1.0
        exposures[sym] = exposures.get(sym, 0.0) + notional
        signed_exposures[sym] = signed_exposures.get(sym, 0.0) + sign * notional
        gross += notional
        net += sign * notional
        stop = p.get("stop")
        entry = p.get("entry")
        qty = abs(float(p.get("qty") or 0.0))
        if stop is not None and entry is not None and qty > 0:
            risk_dollars[sym] = risk_dollars.get(sym, 0.0) + abs(float(entry) - float(stop)) * qty
        fr = (funding_rates_8h or {}).get(sym, 0.0)
        funding_daily += sign * notional * float(fr) * 3.0  # 3 funding intervals/day

    hhi = sum((v / gross) ** 2 for v in exposures.values()) if gross > 0 else 0.0
    corr: dict[str, dict[str, float | None]] = {}
    syms = sorted(exposures.keys())
    port_vol = None
    if returns_by_symbol and syms:
        for s1 in syms:
            corr[s1] = {}
            for s2 in syms:
                if s1 == s2:
                    corr[s1][s2] = 1.0
                else:
                    c = fe.rolling_correlation(returns_by_symbol.get(s1, []), returns_by_symbol.get(s2, []))
                    corr[s1][s2] = round(c, 4) if c is not None else None
        # Portfolio variance approximation from signed weights * covariance
        w = {s: signed_exposures[s] / eq for s in syms}
        vols = {s: fe.rolling_volatility(returns_by_symbol.get(s, []), min(20, len(returns_by_symbol.get(s, [])))) or 0.0 for s in syms}
        var_p = 0.0
        for s1 in syms:
            for s2 in syms:
                c12 = corr[s1][s2] if corr[s1][s2] is not None else 0.0
                var_p += w[s1] * w[s2] * vols[s1] * vols[s2] * float(c12)
        port_vol = math.sqrt(max(0.0, var_p))

    scenarios = [
        {"shock_pct": round(s * 100.0, 2), "pnl_usd": round(net * s, 4),
         "equity_after": round(eq + net * s, 4),
         "drawdown_pct": round(max(0.0, -(net * s) / eq * 100.0), 3)}
        for s in shock_pcts
    ]
    return {
        "ok": True,
        "version": PORTFOLIO_VERSION,
        "equity_usd": round(eq, 4),
        "gross_exposure_usd": round(gross, 4),
        "net_exposure_usd": round(net, 4),
        "gross_leverage": round(gross / eq, 4),
        "net_leverage": round(net / eq, 4),
        "concentration_hhi": round(hhi, 4),
        "open_positions": len(positions or []),
        "concurrent_risk_usd": round(sum(risk_dollars.values()), 4),
        "concurrent_risk_pct": round(sum(risk_dollars.values()) / eq * 100.0, 3),
        "estimated_daily_funding_usd": round(funding_daily, 6),
        "portfolio_bar_vol": round(port_vol, 6) if port_vol is not None else None,
        "correlations": corr,
        "stress_scenarios": scenarios,
    }


def inverse_volatility_weights(vols_by_symbol: Mapping[str, float]) -> dict[str, float]:
    """Simple risk-based inverse-volatility allocation summing to 1.0."""
    inv = {s: 1.0 / float(v) for s, v in vols_by_symbol.items() if v is not None and float(v) > 0}
    tot = sum(inv.values())
    if tot <= 0:
        return {}
    return {s: round(w / tot, 4) for s, w in inv.items()}


def fractional_kelly_research(win_prob: float, win_frac: float, loss_frac: float,
                              *, fraction: float = 0.25, max_cap: float = 0.02) -> dict[str, Any]:
    """Theoretical Kelly research estimate capped conservatively (NEVER default live sizing)."""
    full = q.kelly_fraction(win_prob, win_frac, loss_frac)
    if full is None:
        return {"ok": False, "reason": "INVALID_INPUTS"}
    frac_k = max(0.0, full * max(0.0, min(1.0, fraction)))
    capped = min(frac_k, max_cap)
    return {
        "ok": True,
        "full_kelly": round(full, 5),
        "fraction_used": fraction,
        "fractional_kelly": round(frac_k, 5),
        "capped_research_risk_frac": round(capped, 5),
        "note": "Theoretical research estimate only; sensitive to probability estimation error.",
    }


def simulate_challenge(
    *,
    start_capital_usd: float = 11.111111,
    target_capital_usd: float = 1_000_000.0,
    trades: int = 100,
    win_rate: float = 0.55,
    reward_risk: float = 1.5,
    risk_per_trade_pct: float = 1.0,
    fees_bps_rt: float = 10.0,
    slippage_bps_rt: float = 4.0,
    funding_bps_per_trade: float = 1.0,
    leverage: float = 3.0,
    max_drawdown_limit_pct: float = 50.0,
    runs: int = 2000,
    seed: int = 42,
) -> dict[str, Any]:
    """Honest mathematical Capital Challenge Simulator — THEORETICAL SIMULATION ONLY.

    Never escalates leverage or size to chase a target. Shows cost drag, losing-streak
    sensitivity, ruin probability and distribution quantiles.
    """
    if start_capital_usd <= 0 or target_capital_usd <= start_capital_usd or trades < 1:
        return {"ok": False, "reason": "INVALID_CHALLENGE_INPUTS"}
    if not (0.0 <= win_rate <= 1.0) or reward_risk <= 0 or risk_per_trade_pct <= 0:
        return {"ok": False, "reason": "INVALID_STRATEGY_INPUTS"}
    mult_req = target_capital_usd / start_capital_usd
    req_net_per_trade = mult_req ** (1.0 / trades) - 1.0
    cost_bps_rt = fees_bps_rt + slippage_bps_rt + funding_bps_per_trade
    # Cost drag as fraction of equity depends on notional leverage used per trade
    risk_frac = risk_per_trade_pct / 100.0
    cost_equity_frac = (cost_bps_rt / 10_000.0) * max(1.0, leverage)
    win_frac = risk_frac * reward_risk - cost_equity_frac
    loss_frac = risk_frac + cost_equity_frac

    rng = random.Random(seed)
    finals: list[float] = []
    max_dds: list[float] = []
    longest_streaks: list[int] = []
    hits = ruins = 0
    for _ in range(max(100, int(runs))):
        eq = start_capital_usd
        peak = eq
        mdd = 0.0
        cur_streak = best_streak = 0
        for _t in range(trades):
            if rng.random() < win_rate:
                eq *= max(1e-9, 1.0 + win_frac)
                cur_streak = 0
            else:
                eq *= max(1e-9, 1.0 - loss_frac)
                cur_streak += 1
                best_streak = max(best_streak, cur_streak)
            peak = max(peak, eq)
            mdd = max(mdd, (peak - eq) / peak)
            if mdd * 100.0 >= max_drawdown_limit_pct or eq <= start_capital_usd * 0.01:
                ruins += 1
                break
        finals.append(eq)
        max_dds.append(mdd)
        longest_streaks.append(best_streak)
        if eq >= target_capital_usd:
            hits += 1
    finals.sort()
    max_dds.sort()
    longest_streaks.sort()
    pct = lambda arr, p: arr[min(len(arr) - 1, max(0, int(p * (len(arr) - 1))))]  # noqa: E731
    # Expected losing streak probability check: 10 consecutive losses in `trades`
    p_loss = 1.0 - win_rate
    return {
        "ok": True,
        "label": "THEORETICAL SIMULATION - NOT A PROMISE OR FORECAST",
        "inputs": {
            "start_capital_usd": round(start_capital_usd, 6),
            "target_capital_usd": target_capital_usd,
            "trades": trades, "win_rate": win_rate, "reward_risk": reward_risk,
            "risk_per_trade_pct": risk_per_trade_pct, "leverage": leverage,
            "cost_bps_rt": cost_bps_rt, "max_drawdown_limit_pct": max_drawdown_limit_pct,
            "runs": runs, "seed": seed,
        },
        "math": {
            "multiple_required": round(mult_req, 2),
            "required_net_growth_per_trade_pct": round(req_net_per_trade * 100.0, 4),
            "net_win_equity_pct": round(win_frac * 100.0, 4),
            "net_loss_equity_pct": round(loss_frac * 100.0, 4),
            "cost_drag_per_trade_pct_equity": round(cost_equity_frac * 100.0, 4),
            "expected_log_growth_pct": round(q.log_growth_per_trade(win_rate, max(win_frac, 1e-9), min(0.99, max(loss_frac, 1e-9))) * 100.0, 4),
            "p_10_consecutive_losses_once": round(p_loss ** 10, 6),
        },
        "outcomes": {
            "p_reach_target": round(hits / runs, 6),
            "p_ruin_or_dd_halt": round(ruins / runs, 6),
            "p05_final_usd": round(pct(finals, 0.05), 4),
            "median_final_usd": round(pct(finals, 0.50), 4),
            "p95_final_usd": round(pct(finals, 0.95), 4),
            "max_final_usd": round(finals[-1], 4),
            "median_max_dd_pct": round(pct(max_dds, 0.50) * 100.0, 2),
            "p95_max_dd_pct": round(pct(max_dds, 0.95) * 100.0, 2),
            "median_longest_loss_streak": pct(longest_streaks, 0.50),
            "p95_longest_loss_streak": pct(longest_streaks, 0.95),
        },
        "honesty": (
            "Mathematical simulation only. Extremely high compounded targets (e.g. 90,000x in 100 trades) "
            "are extraordinarily unlikely with controlled risk. Never escalate leverage or size to chase a target."
        ),
    }
