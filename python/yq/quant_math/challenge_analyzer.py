"""High-Leverage Challenge & Risk-of-Ruin Mathematical Analyzer (Phase 24).

Provides exact closed-form compounding math, leverage/liquidation buffer and
fee-drag accounting, post-fee expectancy and Kelly sizing, deterministic seeded
Monte Carlo simulation with isolated-margin liquidation absorption, and honest
mathematical feasibility verdicts.

This module performs pure mathematical analysis. It never promises profit,
never claims guaranteed win rates, and marks all simulated figures as
hypothetical research outputs.
"""

from __future__ import annotations

import math
import random
from typing import Any, Dict, List, Optional

from .portfolio import fractional_kelly, kelly_criterion

CHALLENGE_ANALYZER_VERSION = "challenge_analyzer_v1"

VALID_EXECUTION_MODES = ("taker_taker", "maker_taker", "maker_maker")

HONEST_DISCLAIMER = (
    "Pure mathematical analysis and seeded Monte Carlo simulation under assumed "
    "parameters. No profit is guaranteed, assumed win rates and R:R ratios are "
    "unverified in live markets, and high leverage carries total-account "
    "liquidation risk."
)


def _validate_finite(val: float, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise TypeError(f"{name} must be numeric")
    fval = float(val)
    if math.isnan(fval) or math.isinf(fval):
        raise ValueError(f"{name} must be finite")
    return fval


def _validate_positive(val: float, name: str) -> float:
    fval = _validate_finite(val, name)
    if fval <= 0.0:
        raise ValueError(f"{name} must be positive, got {fval}")
    return fval


def _validate_non_negative(val: float, name: str) -> float:
    fval = _validate_finite(val, name)
    if fval < 0.0:
        raise ValueError(f"{name} must be non-negative, got {fval}")
    return fval


def _validate_probability(val: float, name: str) -> float:
    fval = _validate_finite(val, name)
    if fval < 0.0 or fval > 1.0:
        raise ValueError(f"{name} must be in [0, 1], got {fval}")
    return fval


def _percentile(sorted_values: List[float], q: float) -> float:
    """Linearly interpolated percentile for q in [0, 1] on a pre-sorted list."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = max(0.0, min(1.0, q)) * (len(sorted_values) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_values[lo])
    frac = pos - lo
    return float(sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac)


def _safe_round(val: Optional[float], digits: int = 6) -> Optional[float]:
    if val is None:
        return None
    if math.isnan(val) or math.isinf(val):
        return None
    return round(float(val), digits)


def _resolve_starting_capital_usd(
    starting_capital_usd: Optional[float],
    starting_inr: Optional[float],
    usd_inr: float,
) -> float:
    fx = _validate_positive(usd_inr, "usd_inr")
    if starting_capital_usd is not None:
        return _validate_positive(starting_capital_usd, "starting_capital_usd")
    if starting_inr is not None:
        inr = _validate_positive(starting_inr, "starting_inr")
        return inr / fx
    raise ValueError("Provide either starting_capital_usd or starting_inr")


def _resolve_round_trip_fee_bps(
    execution_mode: str,
    taker_fee_bps: float,
    maker_fee_bps: float,
) -> Dict[str, float]:
    if execution_mode not in VALID_EXECUTION_MODES:
        raise ValueError(
            f"execution_mode must be one of {VALID_EXECUTION_MODES}, got {execution_mode!r}"
        )
    taker = _validate_non_negative(taker_fee_bps, "taker_fee_bps")
    maker = _validate_non_negative(maker_fee_bps, "maker_fee_bps")
    if execution_mode == "taker_taker":
        entry_bps, exit_bps = taker, taker
    elif execution_mode == "maker_taker":
        entry_bps, exit_bps = maker, taker
    else:
        entry_bps, exit_bps = maker, maker
    return {
        "entry_fee_bps": entry_bps,
        "exit_fee_bps": exit_bps,
        "round_trip_fee_bps": entry_bps + exit_bps,
    }


def _resolve_payoffs(
    *,
    leverage: float,
    maintenance_margin_rate: float,
    reward_to_risk: Optional[float],
    avg_win_pct: Optional[float],
    avg_loss_pct: Optional[float],
    total_cost_drag_dec: float,
) -> Dict[str, Any]:
    """Resolve underlying moves and leveraged margin payoffs after costs and liquidation.

    `avg_win_pct` and `avg_loss_pct` are underlying asset price moves in percent
    (e.g. `1.0` means a 1.0% spot/perp price move).
    """
    liq_buffer_dec = max(0.0, (1.0 / leverage) - maintenance_margin_rate)
    liq_buffer_pct = liq_buffer_dec * 100.0

    if avg_win_pct is not None and avg_loss_pct is not None:
        win_move_pct = _validate_non_negative(avg_win_pct, "avg_win_pct")
        loss_move_pct = _validate_non_negative(avg_loss_pct, "avg_loss_pct")
        rr_effective = (win_move_pct / loss_move_pct) if loss_move_pct > 0.0 else None
        payoff_source = "explicit_underlying_moves"
    elif avg_loss_pct is not None:
        loss_move_pct = _validate_non_negative(avg_loss_pct, "avg_loss_pct")
        rr = _validate_positive(1.5 if reward_to_risk is None else reward_to_risk, "reward_to_risk")
        win_move_pct = loss_move_pct * rr
        rr_effective = rr
        payoff_source = "avg_loss_and_rr"
    elif avg_win_pct is not None:
        win_move_pct = _validate_non_negative(avg_win_pct, "avg_win_pct")
        rr = _validate_positive(1.5 if reward_to_risk is None else reward_to_risk, "reward_to_risk")
        loss_move_pct = win_move_pct / rr
        rr_effective = rr
        payoff_source = "avg_win_and_rr"
    else:
        rr = _validate_positive(1.5 if reward_to_risk is None else reward_to_risk, "reward_to_risk")
        # Default fixed-stop distance: 0.5% underlying move, capped at 50% of the
        # liquidation buffer only if buffer is positive; otherwise 0.5% (instant liq).
        if liq_buffer_pct > 0.0:
            loss_move_pct = min(0.5, liq_buffer_pct * 0.5)
        else:
            loss_move_pct = 0.5
        win_move_pct = loss_move_pct * rr
        rr_effective = rr
        payoff_source = "default_stop_and_rr"

    gross_win_margin = (win_move_pct / 100.0) * leverage
    gross_loss_margin = (loss_move_pct / 100.0) * leverage

    net_win_margin = gross_win_margin - total_cost_drag_dec
    raw_net_loss_margin = gross_loss_margin + total_cost_drag_dec

    adverse_move_hits_liq = (liq_buffer_pct <= 0.0) or (loss_move_pct >= liq_buffer_pct)
    loss_hits_liquidation = adverse_move_hits_liq or (raw_net_loss_margin >= 1.0)
    # Isolated margin loss cannot exceed 100% of allocated margin.
    net_loss_margin = 1.0 if loss_hits_liquidation else raw_net_loss_margin
    gross_loss_margin_capped = min(1.0, gross_loss_margin)

    return {
        "payoff_source": payoff_source,
        "liq_buffer_dec": liq_buffer_dec,
        "liq_buffer_pct": liq_buffer_pct,
        "effective_liq_buffer_after_costs_pct": max(0.0, (liq_buffer_dec - (total_cost_drag_dec / leverage)) * 100.0),
        "avg_win_underlying_pct": win_move_pct,
        "avg_loss_underlying_pct": loss_move_pct,
        "gross_reward_to_risk": rr_effective,
        "gross_win_margin": gross_win_margin,
        "gross_loss_margin_raw": gross_loss_margin,
        "gross_loss_margin_capped": gross_loss_margin_capped,
        "net_win_margin": net_win_margin,
        "net_loss_margin": net_loss_margin,
        "adverse_move_hits_liquidation": adverse_move_hits_liq,
        "loss_hits_liquidation": loss_hits_liquidation,
    }


def simulate_challenge_monte_carlo(
    *,
    starting_capital_usd: float,
    target_capital_usd: float,
    num_trades: int,
    leverage: float,
    maintenance_margin_rate: float = 0.0125,
    win_rate: float = 0.55,
    risk_fraction_per_trade: float = 0.25,
    reward_to_risk: Optional[float] = 1.5,
    avg_win_pct: Optional[float] = None,
    avg_loss_pct: Optional[float] = None,
    taker_fee_bps: float = 4.5,
    maker_fee_bps: float = 1.5,
    slippage_bps: float = 0.0,
    execution_mode: str = "taker_taker",
    funding_bps_per_8h: float = 0.0,
    holding_hours_per_trade: float = 0.0,
    mc_runs: int = 5000,
    seed: int = 42,
    dust_floor_ratio: float = 1e-6,
) -> Dict[str, Any]:
    """Run a deterministic seeded Monte Carlo simulation with real liquidation absorption.

    Every trade deducts round-trip fees, slippage, and funding drag from margin.
    If equity reaches ``<= 0`` (or dust below ``dust_floor_ratio * start``) or an
    all-in position suffers an adverse move >= the liquidation buffer, the
    account is absorbed at ``0.0`` (ruin).
    """
    start_usd = _validate_positive(starting_capital_usd, "starting_capital_usd")
    target_usd = _validate_positive(target_capital_usd, "target_capital_usd")
    if isinstance(num_trades, bool) or not isinstance(num_trades, int) or num_trades <= 0:
        raise ValueError(f"num_trades must be a positive integer, got {num_trades!r}")
    if isinstance(mc_runs, bool) or not isinstance(mc_runs, int) or mc_runs <= 0:
        raise ValueError(f"mc_runs must be a positive integer, got {mc_runs!r}")
    lev = _validate_finite(leverage, "leverage")
    if lev < 1.0:
        raise ValueError(f"leverage must be >= 1.0, got {lev}")
    mmr = _validate_non_negative(maintenance_margin_rate, "maintenance_margin_rate")
    if mmr >= 1.0:
        raise ValueError(f"maintenance_margin_rate must be < 1.0, got {mmr}")
    p_win = _validate_probability(win_rate, "win_rate")
    margin_frac = _validate_finite(risk_fraction_per_trade, "risk_fraction_per_trade")
    if margin_frac <= 0.0 or margin_frac > 1.0:
        raise ValueError(
            f"risk_fraction_per_trade must be in (0, 1], got {margin_frac}"
        )
    slip_bps = _validate_non_negative(slippage_bps, "slippage_bps")
    funding_bps = _validate_finite(funding_bps_per_8h, "funding_bps_per_8h")
    hold_hrs = _validate_non_negative(holding_hours_per_trade, "holding_hours_per_trade")
    dust_floor = _validate_non_negative(dust_floor_ratio, "dust_floor_ratio") * start_usd

    fees = _resolve_round_trip_fee_bps(execution_mode, taker_fee_bps, maker_fee_bps)
    funding_periods = hold_hrs / 8.0
    total_cost_bps = fees["round_trip_fee_bps"] + 2.0 * slip_bps + funding_bps * funding_periods
    total_cost_drag_dec = (total_cost_bps / 10_000.0) * lev

    pay = _resolve_payoffs(
        leverage=lev,
        maintenance_margin_rate=mmr,
        reward_to_risk=reward_to_risk,
        avg_win_pct=avg_win_pct,
        avg_loss_pct=avg_loss_pct,
        total_cost_drag_dec=total_cost_drag_dec,
    )

    win_mult = 1.0 + margin_frac * pay["net_win_margin"]
    loss_hits_liq = pay["loss_hits_liquidation"]
    # If full equity is deployed and the adverse move reaches liquidation, the account is absorbed.
    full_account_liq_on_loss = loss_hits_liq and margin_frac >= 1.0
    loss_mult = 0.0 if full_account_liq_on_loss else (1.0 - margin_frac * pay["net_loss_margin"])

    rng = random.Random(seed)
    final_equities: List[float] = []
    max_drawdowns: List[float] = []
    trades_to_ruin: List[int] = []
    trades_to_target: List[int] = []
    hit_target_count = 0
    end_above_target_count = 0
    ruin_count = 0
    near_ruin_count = 0
    runs_with_liq = 0
    total_liq_events = 0
    near_ruin_level = start_usd * 0.01

    for _ in range(mc_runs):
        equity = start_usd
        peak = start_usd
        max_dd = 0.0
        ruined = False
        touched_target = equity >= target_usd
        first_target_trade: Optional[int] = 0 if touched_target else None
        near_ruin = False
        liq_events = 0

        for step in range(1, num_trades + 1):
            if rng.random() < p_win:
                equity = equity * win_mult
            else:
                if loss_hits_liq:
                    liq_events += 1
                equity = equity * loss_mult

            if equity <= 0.0 or equity <= dust_floor:
                equity = 0.0
                max_dd = 1.0
                ruined = True
                near_ruin = True
                trades_to_ruin.append(step)
                break

            if equity > peak:
                peak = equity
            if peak > 0.0:
                dd = (peak - equity) / peak
                if dd > max_dd:
                    max_dd = dd

            if equity <= near_ruin_level:
                near_ruin = True

            if not touched_target and equity >= target_usd:
                touched_target = True
                first_target_trade = step

        if touched_target:
            hit_target_count += 1
            if first_target_trade is not None:
                trades_to_target.append(first_target_trade)
        if not ruined and equity >= target_usd:
            end_above_target_count += 1
        if ruined:
            ruin_count += 1
        if near_ruin:
            near_ruin_count += 1
        if liq_events > 0:
            runs_with_liq += 1
            total_liq_events += liq_events

        final_equities.append(equity)
        max_drawdowns.append(max_dd)

    final_equities.sort()
    max_drawdowns.sort()
    trades_to_ruin.sort()
    trades_to_target.sort()

    mean_final = sum(final_equities) / mc_runs

    return {
        "mc_runs": mc_runs,
        "seed": seed,
        "num_trades": num_trades,
        "p_hit_target": round(hit_target_count / mc_runs, 6),
        "p_end_above_target": round(end_above_target_count / mc_runs, 6),
        "p_ruin": round(ruin_count / mc_runs, 6),
        "p_near_ruin_99dd": round(near_ruin_count / mc_runs, 6),
        "median_final_equity": round(_percentile(final_equities, 0.50), 4),
        "p10_final_equity": round(_percentile(final_equities, 0.10), 4),
        "p90_final_equity": round(_percentile(final_equities, 0.90), 4),
        "mean_final_equity": round(mean_final, 4),
        "max_final_equity": round(final_equities[-1], 4),
        "max_drawdown_median": round(_percentile(max_drawdowns, 0.50), 6),
        "max_drawdown_p95": round(_percentile(max_drawdowns, 0.95), 6),
        "p_any_liquidation_event": round(runs_with_liq / mc_runs, 6),
        "avg_liquidation_events_per_run": round(total_liq_events / mc_runs, 4),
        "median_trades_to_ruin": (
            round(_percentile([float(x) for x in trades_to_ruin], 0.50), 1)
            if trades_to_ruin
            else None
        ),
        "median_trades_to_target": (
            round(_percentile([float(x) for x in trades_to_target], 0.50), 1)
            if trades_to_target
            else None
        ),
        "note": HONEST_DISCLAIMER,
    }


def _classify_verdict(
    *,
    net_expectancy_pct_of_margin: float,
    net_win_margin: float,
    liq_buffer_pct: float,
    loss_hits_liquidation: bool,
    leverage: float,
    max_possible_equity: float,
    target_capital_usd: float,
    p_hit_target: float,
    p_ruin: float,
    fee_drag_pct_of_margin: float,
    gross_expectancy_pct_of_margin: float,
) -> Dict[str, Any]:
    risk_flags: List[str] = []

    if liq_buffer_pct <= 0.0:
        risk_flags.append("INSTANT_LIQUIDATION_BUFFER")
    elif liq_buffer_pct <= 2.5:
        risk_flags.append("RAZOR_THIN_LIQUIDATION_BUFFER")
    if loss_hits_liquidation:
        risk_flags.append("STOP_BEYONDS_LIQUIDATION_BUFFER")
    if leverage >= 20.0:
        risk_flags.append("HIGH_LEVERAGE_20X_PLUS")
    if net_win_margin <= 0.0:
        risk_flags.append("COSTS_EXCEED_GROSS_WIN")
    if gross_expectancy_pct_of_margin > 0.0 and net_expectancy_pct_of_margin <= 0.0:
        risk_flags.append("FEE_DRAG_ERASED_GROSS_EDGE")
    if fee_drag_pct_of_margin >= 2.0:
        risk_flags.append("HIGH_FEE_DRAG_PER_ROUND_TRIP")
    if p_ruin >= 0.25:
        risk_flags.append("ELEVATED_RUIN_PROBABILITY")
    if max_possible_equity < target_capital_usd:
        risk_flags.append("TARGET_UNREACHABLE_EVEN_AT_100PCT_WR")

    if net_win_margin <= 0.0 or net_expectancy_pct_of_margin <= 0.0:
        verdict = "NEGATIVE_EXPECTANCY_HOSTILE"
        explanation = (
            "After fees, slippage, funding, and liquidation capping, expected return "
            "per trade is non-positive. Repeating this setup destroys capital over time."
        )
    elif max_possible_equity < target_capital_usd:
        verdict = "MATHEMATICALLY_IMPOSSIBLE_WITH_FIXED_SIZING"
        explanation = (
            f"Even winning 100% of trades in a row compounds only to "
            f"${max_possible_equity:,.2f}, below the ${target_capital_usd:,.2f} target."
        )
    elif liq_buffer_pct <= 0.0 or loss_hits_liquidation or p_ruin >= 0.25:
        verdict = "EXTREME_LIQUIDATION_RISK"
        explanation = (
            f"Liquidation buffer is {liq_buffer_pct:.2f}% adverse move and simulated "
            f"ruin probability is {p_ruin * 100:.2f}%. Routine volatility can absorb margin/account."
        )
    elif p_hit_target < 0.05:
        verdict = "MATHEMATICALLY_POSSIBLE_TAIL_OUTCOME"
        explanation = (
            f"Net expectancy is positive under the assumed inputs, but reaching the target "
            f"within the trade horizon has only a {p_hit_target * 100:.2f}% simulated probability "
            f"(extreme tail outcome)."
        )
    elif p_hit_target < 0.25:
        verdict = "POSITIVE_EXPECTANCY_LOW_PROBABILITY_TARGET"
        explanation = (
            f"Net expectancy is positive under assumed inputs, yet target hit rate is "
            f"{p_hit_target * 100:.2f}% with {p_ruin * 100:.2f}% ruin probability."
        )
    else:
        verdict = "FEASIBLE_UNDER_ASSUMPTIONS_UNVERIFIED_EDGE"
        explanation = (
            f"Target hit rate is {p_hit_target * 100:.2f}% ONLY if the assumed win rate and "
            f"payoff hold live after real slippage and fees — which is unverified and not guaranteed."
        )

    return {
        "verdict": verdict,
        "verdict_explanation": explanation,
        "risk_flags": risk_flags,
    }


def analyze_challenge(
    *,
    starting_capital_usd: Optional[float] = None,
    starting_inr: Optional[float] = None,
    usd_inr: float = 90.0,
    target_capital_usd: float = 1_000_000.0,
    num_trades: int = 100,
    num_days: float = 5.0,
    leverage: float = 40.0,
    maintenance_margin_rate: float = 0.0125,
    win_rate: float = 0.55,
    risk_fraction_per_trade: float = 0.25,
    reward_to_risk: Optional[float] = 1.5,
    avg_win_pct: Optional[float] = None,
    avg_loss_pct: Optional[float] = None,
    taker_fee_bps: float = 4.5,
    maker_fee_bps: float = 1.5,
    slippage_bps: float = 0.0,
    execution_mode: str = "taker_taker",
    funding_bps_per_8h: float = 0.0,
    holding_hours_per_trade: Optional[float] = None,
    mc_runs: int = 5000,
    seed: int = 42,
) -> Dict[str, Any]:
    """Perform exact closed-form and Monte Carlo analysis of a leveraged trading challenge.

    Parameters
    ----------
    starting_capital_usd:
        Initial capital in USD. If omitted, derived from ``starting_inr / usd_inr``.
    starting_inr / usd_inr:
        Optional INR capital and FX rate (default 90.0 INR/USD).
    target_capital_usd:
        Challenge target equity in USD.
    num_trades / num_days:
        Fixed trade count and calendar day horizon.
    leverage:
        Position leverage (>= 1.0).
    maintenance_margin_rate:
        Exchange maintenance margin rate (e.g. Hyperliquid 40x BTC -> 0.0125).
    win_rate:
        Assumed trade win probability in [0, 1].
    risk_fraction_per_trade:
        Fraction of current equity deployed as isolated margin per trade in (0, 1].
    reward_to_risk:
        Gross underlying win/loss move ratio when explicit moves are omitted.
    avg_win_pct / avg_loss_pct:
        Optional underlying asset price moves in percent (e.g. 1.0 == 1% move).
    taker_fee_bps / maker_fee_bps / slippage_bps:
        Per-side execution fee and slippage assumptions in basis points.
    execution_mode:
        ``"taker_taker"``, ``"maker_taker"``, or ``"maker_maker"``.
    funding_bps_per_8h:
        Signed perpetual funding drag per 8-hour interval in basis points.
    holding_hours_per_trade:
        Optional holding time per trade in hours. If omitted and funding != 0,
        defaults to ``(num_days * 24) / num_trades``.
    mc_runs / seed:
        Monte Carlo path count and deterministic RNG seed.
    """
    start_usd = _resolve_starting_capital_usd(starting_capital_usd, starting_inr, usd_inr)
    target_usd = _validate_positive(target_capital_usd, "target_capital_usd")
    if isinstance(num_trades, bool) or not isinstance(num_trades, int) or num_trades <= 0:
        raise ValueError(f"num_trades must be a positive integer, got {num_trades!r}")
    days = _validate_positive(num_days, "num_days")
    lev = _validate_finite(leverage, "leverage")
    if lev < 1.0:
        raise ValueError(f"leverage must be >= 1.0, got {lev}")
    mmr = _validate_non_negative(maintenance_margin_rate, "maintenance_margin_rate")
    if mmr >= 1.0:
        raise ValueError(f"maintenance_margin_rate must be < 1.0, got {mmr}")
    p_win = _validate_probability(win_rate, "win_rate")
    margin_frac = _validate_finite(risk_fraction_per_trade, "risk_fraction_per_trade")
    if margin_frac <= 0.0 or margin_frac > 1.0:
        raise ValueError(f"risk_fraction_per_trade must be in (0, 1], got {margin_frac}")
    slip_bps = _validate_non_negative(slippage_bps, "slippage_bps")
    funding_bps = _validate_finite(funding_bps_per_8h, "funding_bps_per_8h")
    if holding_hours_per_trade is None:
        hold_hrs = (days * 24.0 / num_trades) if funding_bps != 0.0 else 0.0
    else:
        hold_hrs = _validate_non_negative(holding_hours_per_trade, "holding_hours_per_trade")

    fees = _resolve_round_trip_fee_bps(execution_mode, taker_fee_bps, maker_fee_bps)
    funding_periods = hold_hrs / 8.0
    funding_bps_per_trade = funding_bps * funding_periods
    total_cost_bps = fees["round_trip_fee_bps"] + 2.0 * slip_bps + funding_bps_per_trade

    fee_drag_pct_of_margin = (fees["round_trip_fee_bps"] / 10_000.0) * lev * 100.0
    slippage_drag_pct_of_margin = (2.0 * slip_bps / 10_000.0) * lev * 100.0
    funding_drag_pct_of_margin = (funding_bps_per_trade / 10_000.0) * lev * 100.0
    total_cost_drag_dec = (total_cost_bps / 10_000.0) * lev
    total_cost_drag_pct_of_margin = total_cost_drag_dec * 100.0

    # Exact compounding target identities
    equity_multiple = target_usd / start_usd
    per_trade_net_compounded_growth_pct = (equity_multiple ** (1.0 / num_trades) - 1.0) * 100.0
    daily_compounded_return_pct = (equity_multiple ** (1.0 / days) - 1.0) * 100.0
    continuous_daily_rate = math.log(equity_multiple) / days

    round_trips_to_burn_daily_target = (
        daily_compounded_return_pct / fee_drag_pct_of_margin
        if fee_drag_pct_of_margin > 0.0
        else None
    )
    round_trips_to_wipe_margin_fees_only = (
        100.0 / fee_drag_pct_of_margin
        if fee_drag_pct_of_margin > 0.0
        else None
    )

    pay = _resolve_payoffs(
        leverage=lev,
        maintenance_margin_rate=mmr,
        reward_to_risk=reward_to_risk,
        avg_win_pct=avg_win_pct,
        avg_loss_pct=avg_loss_pct,
        total_cost_drag_dec=total_cost_drag_dec,
    )

    gross_win_m = pay["gross_win_margin"]
    gross_loss_m = pay["gross_loss_margin_capped"]
    net_win_m = pay["net_win_margin"]
    net_loss_m = pay["net_loss_margin"]

    gross_exp_margin_dec = p_win * gross_win_m - (1.0 - p_win) * gross_loss_m
    net_exp_margin_dec = p_win * net_win_m - (1.0 - p_win) * net_loss_m
    net_exp_equity_dec = margin_frac * net_exp_margin_dec

    gross_be_wr = (
        gross_loss_m / (gross_win_m + gross_loss_m)
        if gross_win_m > 0.0 and (gross_win_m + gross_loss_m) > 0.0
        else None
    )
    net_be_wr = (
        net_loss_m / (net_win_m + net_loss_m)
        if net_win_m > 0.0 and (net_win_m + net_loss_m) > 0.0
        else None
    )

    # Reuse repo's portfolio.kelly_criterion / fractional_kelly
    if net_win_m > 0.0 and net_loss_m > 0.0:
        net_b = net_win_m / net_loss_m
        kelly_frac = kelly_criterion(p_win, net_b)
        q_kelly_frac = fractional_kelly(p_win, net_b, 0.25)
        kelly_margin_eq_frac = min(1.0, max(0.0, kelly_frac / net_loss_m))
    elif net_win_m > 0.0 and net_loss_m == 0.0 and p_win > 0.0:
        net_b = None
        kelly_frac = 1.0
        q_kelly_frac = 0.25
        kelly_margin_eq_frac = 1.0
    else:
        net_b = None
        kelly_frac = 0.0
        q_kelly_frac = 0.0
        kelly_margin_eq_frac = 0.0

    # Expected log growth per trade under current sizing
    win_mult = 1.0 + margin_frac * net_win_m
    full_acct_liq = pay["loss_hits_liquidation"] and margin_frac >= 1.0
    loss_mult = 0.0 if full_acct_liq else (1.0 - margin_frac * net_loss_m)

    if win_mult <= 0.0 or (loss_mult <= 0.0 and p_win < 1.0):
        expected_log_growth: Optional[float] = None
        trades_needed_expected: Optional[float] = None
    else:
        g_win = p_win * math.log(win_mult) if p_win > 0.0 else 0.0
        g_loss = (1.0 - p_win) * math.log(loss_mult) if (1.0 - p_win) > 0.0 else 0.0
        expected_log_growth = g_win + g_loss
        trades_needed_expected = (
            math.log(equity_multiple) / expected_log_growth
            if expected_log_growth > 0.0 and equity_multiple > 1.0
            else None
        )

    # Best-case ceiling: winning every single trade in a row
    if win_mult > 0.0:
        try:
            log_max = math.log(start_usd) + num_trades * math.log(win_mult)
            max_possible_equity = math.exp(min(log_max, 700.0))
        except OverflowError:
            max_possible_equity = float("inf")
    else:
        max_possible_equity = 0.0

    mc = simulate_challenge_monte_carlo(
        starting_capital_usd=start_usd,
        target_capital_usd=target_usd,
        num_trades=num_trades,
        leverage=lev,
        maintenance_margin_rate=mmr,
        win_rate=p_win,
        risk_fraction_per_trade=margin_frac,
        reward_to_risk=reward_to_risk,
        avg_win_pct=avg_win_pct,
        avg_loss_pct=avg_loss_pct,
        taker_fee_bps=taker_fee_bps,
        maker_fee_bps=maker_fee_bps,
        slippage_bps=slip_bps,
        execution_mode=execution_mode,
        funding_bps_per_8h=funding_bps,
        holding_hours_per_trade=hold_hrs,
        mc_runs=mc_runs,
        seed=seed,
    )

    verdict_info = _classify_verdict(
        net_expectancy_pct_of_margin=net_exp_margin_dec * 100.0,
        net_win_margin=net_win_m,
        liq_buffer_pct=pay["liq_buffer_pct"],
        loss_hits_liquidation=pay["loss_hits_liquidation"],
        leverage=lev,
        max_possible_equity=max_possible_equity,
        target_capital_usd=target_usd,
        p_hit_target=mc["p_hit_target"],
        p_ruin=mc["p_ruin"],
        fee_drag_pct_of_margin=fee_drag_pct_of_margin,
        gross_expectancy_pct_of_margin=gross_exp_margin_dec * 100.0,
    )

    return {
        "analyzer_version": CHALLENGE_ANALYZER_VERSION,
        "inputs": {
            "starting_capital_usd": round(start_usd, 6),
            "starting_inr": round(start_usd * usd_inr, 2),
            "usd_inr": usd_inr,
            "target_capital_usd": round(target_usd, 2),
            "num_trades": num_trades,
            "num_days": days,
            "leverage": lev,
            "maintenance_margin_rate": mmr,
            "win_rate": p_win,
            "risk_fraction_per_trade": margin_frac,
            "reward_to_risk": _safe_round(pay["gross_reward_to_risk"], 4),
            "avg_win_pct": round(pay["avg_win_underlying_pct"], 6),
            "avg_loss_pct": round(pay["avg_loss_underlying_pct"], 6),
            "payoff_source": pay["payoff_source"],
            "taker_fee_bps": taker_fee_bps,
            "maker_fee_bps": maker_fee_bps,
            "slippage_bps": slip_bps,
            "execution_mode": execution_mode,
            "funding_bps_per_8h": funding_bps,
            "holding_hours_per_trade": round(hold_hrs, 4),
            "mc_runs": mc_runs,
            "seed": seed,
        },
        # Top-level exact analytics (convenience flat keys + structured groups)
        "equity_multiple": round(equity_multiple, 4),
        "per_trade_net_compounded_growth_pct": round(per_trade_net_compounded_growth_pct, 4),
        "daily_compounded_return_pct": round(daily_compounded_return_pct, 4),
        "continuous_daily_rate": round(continuous_daily_rate, 6),
        "trades_per_day_needed": round(num_trades / days, 2),
        "approx_adverse_move_to_liquidation_pct": round(pay["liq_buffer_pct"], 4),
        "effective_adverse_move_to_liquidation_after_costs_pct": round(
            pay["effective_liq_buffer_after_costs_pct"], 4
        ),
        "fee_drag_per_round_trip_pct_of_margin": round(fee_drag_pct_of_margin, 4),
        "slippage_drag_per_round_trip_pct_of_margin": round(slippage_drag_pct_of_margin, 4),
        "funding_drag_per_trade_pct_of_margin": round(funding_drag_pct_of_margin, 4),
        "total_cost_drag_per_round_trip_pct_of_margin": round(total_cost_drag_pct_of_margin, 4),
        "round_trips_to_burn_daily_target": _safe_round(round_trips_to_burn_daily_target, 4),
        "round_trips_to_wipe_margin_fees_only": _safe_round(round_trips_to_wipe_margin_fees_only, 4),
        "gross_expectancy_per_trade_pct_of_margin": round(gross_exp_margin_dec * 100.0, 4),
        "net_expectancy_per_trade_pct_of_margin": round(net_exp_margin_dec * 100.0, 4),
        "net_expectancy_per_trade_pct_of_equity": round(net_exp_equity_dec * 100.0, 4),
        "net_win_pct_of_margin": round(net_win_m * 100.0, 4),
        "net_loss_pct_of_margin": round(net_loss_m * 100.0, 4),
        "loss_hits_liquidation": pay["loss_hits_liquidation"],
        "break_even_win_rate_gross": _safe_round(gross_be_wr, 6),
        "break_even_win_rate_after_fees": _safe_round(net_be_wr, 6),
        "net_reward_to_risk_after_costs": _safe_round(net_b, 4),
        "kelly_fraction": round(kelly_frac, 6),
        "quarter_kelly_fraction": round(q_kelly_frac, 6),
        "kelly_margin_fraction_of_equity": round(kelly_margin_eq_frac, 6),
        "expected_log_growth_per_trade": _safe_round(expected_log_growth, 6),
        "trades_needed_at_expected_log_growth": _safe_round(trades_needed_expected, 1),
        "max_possible_equity_100pct_wr": _safe_round(max_possible_equity, 2),
        "monte_carlo": mc,
        "verdict": verdict_info["verdict"],
        "verdict_explanation": verdict_info["verdict_explanation"],
        "risk_flags": verdict_info["risk_flags"],
        "disclaimer": HONEST_DISCLAIMER,
    }


def run_standard_scenarios(mc_runs: int = 5000, seed: int = 42) -> Dict[str, Any]:
    """Evaluate the standard benchmark high-leverage challenge scenarios honestly."""
    specs = [
        {
            "id": "user_1k_inr_to_1m_optimistic_fixed_stop",
            "title": "INR 1,000 -> $1,000,000 (100 trades, 40x, 75% WR — optimistic fixed stop)",
            "description": (
                "Assumes an unverified 75% win rate with tight 0.15% underlying stop "
                "(3:1 R:R, 0.45% TP) all-in at 40x taker with 1 bps slippage/side."
            ),
            "params": {
                "starting_inr": 1000.0,
                "usd_inr": 90.0,
                "target_capital_usd": 1_000_000.0,
                "num_trades": 100,
                "num_days": 5.0,
                "leverage": 40.0,
                "maintenance_margin_rate": 0.0125,
                "win_rate": 0.75,
                "risk_fraction_per_trade": 1.0,
                "avg_win_pct": 0.45,
                "avg_loss_pct": 0.15,
                "taker_fee_bps": 4.5,
                "maker_fee_bps": 1.5,
                "slippage_bps": 1.0,
                "execution_mode": "taker_taker",
                "funding_bps_per_8h": 1.0,
            },
        },
        {
            "id": "user_1k_inr_to_1m_realistic_liq_drag",
            "title": "INR 1,000 -> $1,000,000 (100 trades, 40x, 75% WR — realistic wick/liquidation drag)",
            "description": (
                "Same 40x challenge with realistic 1.5% adverse move past the 1.25% "
                "liquidation buffer, 5 bps slippage/side, and 1 bps/8h funding."
            ),
            "params": {
                "starting_inr": 1000.0,
                "usd_inr": 90.0,
                "target_capital_usd": 1_000_000.0,
                "num_trades": 100,
                "num_days": 5.0,
                "leverage": 40.0,
                "maintenance_margin_rate": 0.0125,
                "win_rate": 0.75,
                "risk_fraction_per_trade": 1.0,
                "avg_win_pct": 1.0,
                "avg_loss_pct": 1.5,
                "taker_fee_bps": 4.5,
                "maker_fee_bps": 1.5,
                "slippage_bps": 5.0,
                "execution_mode": "taker_taker",
                "funding_bps_per_8h": 1.0,
            },
        },
        {
            "id": "challenge_5k_to_10k_10d_moderate_5x",
            "title": "$5,000 -> $10,000 in 10 days (moderate 5x leverage)",
            "description": (
                "20 trades at 5x leverage (mmr 5%), 25% margin deployed, 55% WR, "
                "2.0% win / 1.25% stop, maker/taker with 1.5 bps slippage/side."
            ),
            "params": {
                "starting_capital_usd": 5000.0,
                "target_capital_usd": 10_000.0,
                "num_trades": 20,
                "num_days": 10.0,
                "leverage": 5.0,
                "maintenance_margin_rate": 0.05,
                "win_rate": 0.55,
                "risk_fraction_per_trade": 0.25,
                "avg_win_pct": 2.0,
                "avg_loss_pct": 1.25,
                "taker_fee_bps": 4.5,
                "maker_fee_bps": 1.5,
                "slippage_bps": 1.5,
                "execution_mode": "maker_taker",
                "funding_bps_per_8h": 1.0,
            },
        },
        {
            "id": "challenge_5k_to_10k_10d_high_40x",
            "title": "$5,000 -> $10,000 in 10 days (high 40x leverage)",
            "description": (
                "Same $5k -> $10k setup escalated to 40x taker with 3 bps slippage/side; "
                "1.25% stop hits liquidation buffer directly."
            ),
            "params": {
                "starting_capital_usd": 5000.0,
                "target_capital_usd": 10_000.0,
                "num_trades": 20,
                "num_days": 10.0,
                "leverage": 40.0,
                "maintenance_margin_rate": 0.0125,
                "win_rate": 0.55,
                "risk_fraction_per_trade": 0.25,
                "avg_win_pct": 2.0,
                "avg_loss_pct": 1.25,
                "taker_fee_bps": 4.5,
                "maker_fee_bps": 1.5,
                "slippage_bps": 3.0,
                "execution_mode": "taker_taker",
                "funding_bps_per_8h": 1.0,
            },
        },
        {
            "id": "extreme_50000pct_5d_40x",
            "title": "50,000% in 5 days ($100 -> $50,100 at 40x leverage)",
            "description": (
                "501x equity multiple in 5 days (246.71%/day), 50 trades at 40x taker, "
                "50% margin deployed, 60% WR, 1.5% win / 1.0% loss, 3 bps slippage/side."
            ),
            "params": {
                "starting_capital_usd": 100.0,
                "target_capital_usd": 50_100.0,
                "num_trades": 50,
                "num_days": 5.0,
                "leverage": 40.0,
                "maintenance_margin_rate": 0.0125,
                "win_rate": 0.60,
                "risk_fraction_per_trade": 0.50,
                "avg_win_pct": 1.5,
                "avg_loss_pct": 1.0,
                "taker_fee_bps": 4.5,
                "maker_fee_bps": 1.5,
                "slippage_bps": 3.0,
                "execution_mode": "taker_taker",
                "funding_bps_per_8h": 1.0,
            },
        },
    ]

    scenarios: List[Dict[str, Any]] = []
    for spec in specs:
        analysis = analyze_challenge(**spec["params"], mc_runs=mc_runs, seed=seed)
        scenarios.append(
            {
                "id": spec["id"],
                "title": spec["title"],
                "description": spec["description"],
                "analysis": analysis,
            }
        )

    return {
        "analyzer_version": CHALLENGE_ANALYZER_VERSION,
        "mc_runs": mc_runs,
        "seed": seed,
        "disclaimer": HONEST_DISCLAIMER,
        "scenarios": scenarios,
    }


__all__ = [
    "CHALLENGE_ANALYZER_VERSION",
    "HONEST_DISCLAIMER",
    "VALID_EXECUTION_MODES",
    "analyze_challenge",
    "simulate_challenge_monte_carlo",
    "run_standard_scenarios",
]
