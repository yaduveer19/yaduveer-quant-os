"""Phase 14.3 — Event-driven order-flow backtest, walk-forward and statistical lab.

Reuses the existing research backtester metrics and validation helpers:
  - ``yq.research.backtest.compute_performance_metrics`` for gross/net metrics
  - ``yq.research.backtest.run_research_backtest`` for candle baselines
  - ``yq.research.validation`` for bootstrap, multiple-testing, DSR, PBO and
    purged walk-forward helpers.

Design rules:
  - Signals generated at an event timestamp execute only at the NEXT bar open.
  - Conservative stop-first intrabar ordering; stop gaps fill at open with extra slippage.
  - Fees (maker/taker), spread, slippage, latency, funding, partial fills, tick/step
    sizing, min notional, rejected executions and time exits are explicit.
  - Historical candle/order-flow data cannot prove L3 fills; execution assumptions are
    labelled in every result. No result is live.
  - No threshold is fitted on the final test window.
"""
from __future__ import annotations

import copy
import hashlib
import math
import random
from dataclasses import asdict, dataclass
from typing import Any, Callable, Mapping, Sequence

from .backtest import BacktestConfig, compute_performance_metrics, run_research_backtest
from .validation import (
    bootstrap_ci, deflated_sharpe_ratio, estimate_pbo, multiple_testing_correction,
)

VALIDATION_ENGINE_VERSION = "of_validation_v1"
BACKTEST_ENGINE_VERSION = "orderflow_event_bt_v1"
WALK_FORWARD_VERSION = "walk_forward_v1"
PROMOTION_FRAMEWORK_VERSION = "phase14_3_promotion_v1"

STRATEGY_IDS = (
    "of_momentum_continuation", "of_cvd_price_divergence", "of_absorption_reversal",
    "of_liquidity_sweep_reclaim", "of_vwap_mean_reversion", "of_volume_profile_auction",
    "of_obi_continuation", "of_oi_price_interaction", "of_funding_basis_dislocation",
    "of_mtf_trend_continuation", "of_volatility_breakout", "of_cross_venue_divergence",
)

PROMOTION_STATUSES = (
    "INSUFFICIENT_DATA", "RESEARCH_ONLY", "REJECTED_NO_EDGE", "OVERFIT_WARNING",
    "VALIDATION_PENDING", "OUT_OF_SAMPLE_REVIEW", "PAPER_ELIGIBLE",
)

# Configurable research defaults (NOT scientifically proven thresholds).
DEFAULT_PROMOTION_GATES: dict[str, Any] = {
    "min_trades": 100,
    "min_independent_observations": 60,
    "min_oos_trades": 50,
    "min_folds": 3,
    "min_expectancy_net_usd": 0.0,
    "min_profit_factor_net": 1.20,
    "max_drawdown_pct": 20.0,
    "min_dsr": 0.95,
    "max_pbo": 0.50,
    "max_oos_degradation_pct": 50.0,
    "require_cost_sensitivity_positive": True,
    "require_oos_positive": True,
    "require_data_quality_ok": True,
    "note": ("Research defaults chosen for conservative paper-review gating, not claimed "
             "as universal laws. All values can be overridden in config."),
}

DEFAULT_COST_GRID: list[dict[str, float | str]] = [
    {"label": "low", "maker_fee_bps": 2.0, "taker_fee_bps": 3.0, "spread_bps": 0.5, "slippage_bps_per_side": 1.0},
    {"label": "base", "maker_fee_bps": 2.0, "taker_fee_bps": 5.0, "spread_bps": 1.0, "slippage_bps_per_side": 2.0},
    {"label": "high", "maker_fee_bps": 3.0, "taker_fee_bps": 7.5, "spread_bps": 2.0, "slippage_bps_per_side": 4.0},
    {"label": "stress", "maker_fee_bps": 5.0, "taker_fee_bps": 10.0, "spread_bps": 4.0, "slippage_bps_per_side": 8.0},
]


@dataclass
class OrderFlowExecutionConfig:
    symbol: str = "BTCUSDT"
    starting_equity: float = 1000.0
    taker_fee_bps: float = 5.0
    maker_fee_bps: float = 2.0
    spread_bps: float = 1.0
    slippage_bps_per_side: float = 2.0
    latency_adverse_bps: float = 0.0
    funding_rate_8h: float = 0.0001
    partial_fill_ratio: float = 1.0
    risk_pct_per_trade: float = 0.5
    max_leverage: float = 2.0
    min_notional: float = 1.0
    tick_size: float = 0.01
    qty_step: float = 0.000001
    allow_short: bool = True
    entry_order_type: str = "market"  # market | limit
    entry_fill_rule: str = "touch"  # touch | strict_penetration
    maker_penetration_bps: float = 2.0
    maker_adverse_selection_bps: float = 0.0
    stop_slippage_mult: float = 1.5
    interval_minutes: int = 60
    warmup_bars: int = 0
    max_concurrent_positions: int = 1
    label: str = "HISTORICAL - NOT LIVE"


def _r(v: Any, n: int = 6) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(x, n) if math.isfinite(x) else None


def _bar_ms(bars: Sequence[dict[str, Any]], default_ms: int) -> int:
    if len(bars) >= 2:
        a = bars[0].get("open_time") or bars[0].get("event_ts_ms")
        b = bars[1].get("open_time") or bars[1].get("event_ts_ms")
        if a is not None and b is not None and int(b) > int(a):
            return int(b) - int(a)
    return default_ms


def _finance_qty(qty: float, qty_step: float) -> float:
    if qty_step <= 0:
        return qty
    return math.floor(qty / qty_step + 1e-12) * qty_step


def _round_tick(price: float, tick: float) -> float:
    if tick <= 0:
        return price
    return round(round(price / tick) * tick, 10)


def _entry_cost_frac(cfg: OrderFlowExecutionConfig) -> float:
    return (cfg.spread_bps / 2.0 + cfg.slippage_bps_per_side + cfg.latency_adverse_bps) / 10_000.0


def _exit_cost_frac(cfg: OrderFlowExecutionConfig, adverse_mult: float = 1.0) -> float:
    return (cfg.spread_bps / 2.0 + cfg.slippage_bps_per_side * adverse_mult + cfg.latency_adverse_bps) / 10_000.0


# ----------------------------------------------------------------- single symbol
def simulate_orderflow_signals(
    signal_events: Sequence[dict[str, Any]],
    bars: Sequence[dict[str, Any]],
    cfg: OrderFlowExecutionConfig | None = None,
) -> dict[str, Any]:
    """Event-signal -> next-bar-open execution backtest for one symbol.

    signal_events fields: strategy_id, ts_ms, side (LONG/SHORT), stop, target,
    optional limit_price, time_exit_minutes, signal_expiry_ms, confidence,
    reason_codes. Bars need open_time, open, high, low, close (close_time optional).
    """
    cfg = cfg or OrderFlowExecutionConfig()
    if not (0.0 < cfg.partial_fill_ratio <= 1.0):
        return {"ok": False, "error": "INVALID_PARTIAL_FILL_RATIO", "label": cfg.label}
    ordered_bars = sorted((b for b in bars if b.get("open_time") is not None), key=lambda b: int(b["open_time"]))
    if not ordered_bars:
        return {
            "ok": True, "engine_version": BACKTEST_ENGINE_VERSION, "label": cfg.label,
            "config": asdict(cfg), "trades": [], "rejected_signals": [], "expired_signals": [],
            "equity_curve": [], "metrics": compute_performance_metrics([], [(0, cfg.starting_equity)],
                                                                        starting_equity=cfg.starting_equity,
                                                                        interval="1h"),
            "note": "No price bars available.",
        }
    bar_ms = _bar_ms(ordered_bars, cfg.interval_minutes * 60_000)
    fee_taker = cfg.taker_fee_bps / 10_000.0
    fee_maker = cfg.maker_fee_bps / 10_000.0

    # sort signals; group by timestamp for causal processing
    sigs = sorted((dict(s) for s in signal_events if s.get("side") in ("LONG", "SHORT")),
                  key=lambda s: (int(s.get("ts_ms") or 0), str(s.get("strategy_id") or "")))
    sig_idx = 0
    pending_limit: list[dict[str, Any]] = []
    limit_signal_count = 0
    limit_fill_count = 0
    rejected: list[dict[str, Any]] = []
    expired: list[dict[str, Any]] = []

    cash = float(cfg.starting_equity)
    pos: dict[str, Any] | None = None
    trades: list[dict[str, Any]] = []
    curve: list[tuple[int, float]] = []
    total_fees = total_funding = total_slip = total_notional = 0.0
    bars_in_market = 0
    last_ts = int(ordered_bars[-1].get("close_time") or ordered_bars[-1]["open_time"])

    def close_position(raw_exit: float, reason: str, bar_i: int, ts: int, adverse: float) -> None:
        nonlocal cash, pos, total_fees, total_slip, total_notional
        assert pos is not None
        sign = 1.0 if pos["side"] == "LONG" else -1.0
        is_target = reason in ("TARGET", "TARGET_GAP")
        exit_cost = _exit_cost_frac(cfg, adverse) if not is_target else 0.0
        fill_exit = raw_exit * (1.0 - sign * exit_cost)
        exit_fee_rate = fee_maker if is_target else fee_taker
        exit_fee = fill_exit * pos["qty"] * exit_fee_rate
        slip_usd = abs(fill_exit - raw_exit) * pos["qty"]
        funding_paid = pos["funding_paid"]
        gross = (raw_exit - pos["raw_entry"]) * pos["qty"] * sign
        net = (fill_exit - pos["entry"]) * pos["qty"] * sign - pos["entry_fee"] - exit_fee - funding_paid
        cash += (fill_exit - pos["entry"]) * pos["qty"] * sign - exit_fee
        total_fees += exit_fee
        total_slip += slip_usd
        total_notional += fill_exit * pos["qty"]
        r_mult = net / pos["risk_amount"] if pos["risk_amount"] > 0 else 0.0
        trades.append({
            "n": len(trades) + 1,
            "strategy_id": pos["strategy_id"],
            "symbol": cfg.symbol,
            "side": pos["side"],
            "entry_ts": pos["entry_ts"],
            "exit_ts": ts,
            "raw_entry": _r(pos["raw_entry"], 8),
            "entry": _r(pos["entry"], 8),
            "raw_exit": _r(raw_exit, 8),
            "exit": _r(fill_exit, 8),
            "qty": _r(pos["qty"], 8),
            "stop": _r(pos["stop"], 8),
            "target": _r(pos["target"], 8),
            "gross_pnl": _r(gross, 6),
            "net_pnl": _r(net, 6),
            "r_multiple": _r(r_mult, 4),
            "fees": _r(pos["entry_fee"] + exit_fee, 6),
            "funding": _r(funding_paid, 6),
            "slippage": _r(pos["entry_slip"] + slip_usd, 6),
            "exit_reason": reason,
            "bars_held": bar_i - pos["entry_bar"],
            "holding_ms": ts - pos["entry_ts"],
            "entry_order_type": pos["entry_order_type"],
            "partial_fill": pos["partial_fill"],
            "confidence": pos.get("confidence"),
            "reason_codes": pos.get("reason_codes") or [],
        })
        pos = None

    def try_open(bar: dict[str, Any], bar_i: int, sig: dict[str, Any], *, limit_fill: bool = False) -> None:
        nonlocal cash, pos, total_fees, total_slip, total_notional, limit_fill_count
        side = str(sig["side"]).upper()
        if side == "SHORT" and not cfg.allow_short:
            rejected.append({"ts_ms": int(bar["open_time"]), "strategy_id": sig.get("strategy_id"),
                             "reason": "SHORT_NOT_ALLOWED"})
            return
        stop, target = sig.get("stop"), sig.get("target")
        if stop is None or target is None:
            rejected.append({"ts_ms": int(bar["open_time"]), "strategy_id": sig.get("strategy_id"),
                             "reason": "MISSING_STOP_OR_TARGET"})
            return
        sign = 1.0 if side == "LONG" else -1.0
        o = float(bar["open"])
        if limit_fill:
            limit_price = float(sig.get("limit_price"))
            if cfg.maker_adverse_selection_bps:
                penalty = cfg.maker_adverse_selection_bps / 10_000.0
                fill = limit_price * (1.0 + sign * penalty)
            else:
                fill = limit_price
            entry_cost = 0.0
            entry_fee_rate = fee_maker
            order_type = "limit"
        else:
            fill = o * (1.0 + sign * _entry_cost_frac(cfg))
            entry_cost = _entry_cost_frac(cfg)
            entry_fee_rate = fee_taker
            order_type = "market"
        stop_val, target_val = float(stop), float(target)
        stop = _round_tick(stop_val, cfg.tick_size)
        target = _round_tick(target_val, cfg.tick_size)
        # Signals are validated at decision time. If the price gaps so that the
        # stop is on the wrong side of the fill, the trade is rejected and never
        # entered (no accidental stop-through entry).
        if sign > 0 and stop >= fill:
            rejected.append({"ts_ms": int(bar["open_time"]), "strategy_id": sig.get("strategy_id"),
                             "reason": "INVALID_LONG_STOP_GEOMETRY", "entry_bar_open": o,
                             "stop": stop, "target": target, "entry": _r(fill, 8)})
            return
        if sign < 0 and stop <= fill:
            rejected.append({"ts_ms": int(bar["open_time"]), "strategy_id": sig.get("strategy_id"),
                             "reason": "INVALID_SHORT_STOP_GEOMETRY", "entry_bar_open": o,
                             "stop": stop, "target": target, "entry": _r(fill, 8)})
            return
        stop_dist = abs(fill - stop)
        if stop_dist <= 0 or cash <= 0:
            rejected.append({"ts_ms": int(bar["open_time"]), "strategy_id": sig.get("strategy_id"),
                             "reason": "ZERO_RISK_OR_CASH"})
            return
        risk_amt = cash * cfg.risk_pct_per_trade / 100.0
        qty = risk_amt / stop_dist
        qty_cap = cash * cfg.max_leverage / fill
        qty = min(qty, qty_cap)
        qty *= cfg.partial_fill_ratio
        qty = _finance_qty(qty, cfg.qty_step)
        if qty <= 0:
            rejected.append({"ts_ms": int(bar["open_time"]), "strategy_id": sig.get("strategy_id"),
                             "reason": "QTY_BELOW_STEP"})
            return
        notional = qty * fill
        if notional < cfg.min_notional:
            rejected.append({"ts_ms": int(bar["open_time"]), "strategy_id": sig.get("strategy_id"),
                             "reason": "BELOW_MIN_NOTIONAL"})
            return
        entry_fee = notional * entry_fee_rate
        entry_slip = abs(fill - o) * qty if not limit_fill else 0.0
        cash -= entry_fee
        total_fees += entry_fee
        total_slip += entry_slip
        total_notional += notional
        time_exit_bars = max(1, int(round(float(sig.get("time_exit_minutes") or 60) / max(1, cfg.interval_minutes))))
        pos = {
            "strategy_id": sig.get("strategy_id") or "unknown",
            "side": side, "qty": qty, "raw_entry": o, "entry": fill,
            "stop": stop, "target": target,
            "entry_ts": int(bar["open_time"]), "entry_bar": bar_i,
            "risk_amount": risk_amt, "entry_fee": entry_fee, "entry_slip": entry_slip,
            "funding_paid": 0.0, "time_exit_bars": time_exit_bars,
            "entry_order_type": order_type, "partial_fill": cfg.partial_fill_ratio < 1.0,
            "confidence": sig.get("confidence"), "reason_codes": sig.get("reason_codes") or [],
        }
        if limit_fill:
            limit_fill_count += 1

    for i, bar in enumerate(ordered_bars):
        ts = int(bar.get("close_time") or bar["open_time"])
        o, h, l, c = (float(bar[k]) for k in ("open", "high", "low", "close"))
        b_open = int(bar["open_time"])
        bars_in_market += 1 if pos is not None else 0

        # 1. Funding charge on open positions (conservative: always a cost)
        if pos is not None:
            rate_bar = cfg.funding_rate_8h * (bar_ms / 28_800_000.0)
            fund_cost = pos["qty"] * c * abs(rate_bar)
            cash -= fund_cost
            pos["funding_paid"] += fund_cost
            total_funding += fund_cost

        # 2. Process new signals that arrived at/before this bar open (next-bar open execution)
        while sig_idx < len(sigs) and int(sigs[sig_idx].get("ts_ms") or 0) <= b_open:
            sig = sigs[sig_idx]
            sig_idx += 1
            expiry = sig.get("signal_expiry_ms")
            if expiry is not None and b_open > int(expiry):
                expired.append({"ts_ms": b_open, "strategy_id": sig.get("strategy_id"), "reason": "SIGNAL_EXPIRED"})
                continue
            if pos is not None and cfg.entry_order_type != "limit":
                rejected.append({"ts_ms": b_open, "strategy_id": sig.get("strategy_id"),
                                 "reason": "POSITION_ALREADY_OPEN"})
                continue
            if cfg.entry_order_type == "limit":
                limit_price = sig.get("limit_price")
                if limit_price is None:
                    # derive a conservative limit from signal entry if provided
                    limit_price = sig.get("entry")
                if limit_price is None:
                    # fallback: use the bar's close as the limit price so maker orders can fill
                    limit_price = bar.get("close")
                if limit_price is not None:
                    pending_limit.append({**sig, "limit_price": float(limit_price), "received_bar": i})
                    limit_signal_count += 1
                else:
                    rejected.append({"ts_ms": b_open, "strategy_id": sig.get("strategy_id"),
                                     "reason": "LIMIT_PRICE_MISSING"})
            else:
                try_open(bar, i, sig)

        # 3. Pending limit orders: fill only when the bar trades through the limit price
        if cfg.entry_order_type == "limit" and pending_limit:
            still: list[dict[str, Any]] = []
            for sig in pending_limit:
                if pos is not None:
                    rejected.append({"ts_ms": b_open, "strategy_id": sig.get("strategy_id"),
                                     "reason": "POSITION_ALREADY_OPEN"})
                    continue
                if sig.get("signal_expiry_ms") is not None and b_open > int(sig["signal_expiry_ms"]):
                    expired.append({"ts_ms": b_open, "strategy_id": sig.get("strategy_id"), "reason": "SIGNAL_EXPIRED"})
                    continue
                side = sig["side"]
                lim = float(sig["limit_price"])
                if cfg.entry_fill_rule == "strict_penetration":
                    pen = cfg.maker_penetration_bps / 10_000.0
                    long_ok = l <= lim * (1.0 - pen)
                    short_ok = h >= lim * (1.0 + pen)
                else:
                    long_ok = l <= lim
                    short_ok = h >= lim
                if side == "LONG" and long_ok:
                    try_open(bar, i, sig, limit_fill=True)
                elif side == "SHORT" and short_ok:
                    try_open(bar, i, sig, limit_fill=True)
                elif i - int(sig.get("received_bar", i)) >= 2:
                    expired.append({"ts_ms": b_open, "strategy_id": sig.get("strategy_id"), "reason": "LIMIT_UNFILLED"})
                else:
                    still.append(sig)
            pending_limit = still

        # 4. Manage open position on this bar (conservative order: STOP -> TARGET -> TIME)
        if pos is not None:
            long = pos["side"] == "LONG"
            stop, target = pos["stop"], pos["target"]
            stop_adverse = _exit_cost_frac(cfg, cfg.stop_slippage_mult)
            if long:
                if o <= stop:
                    close_position(o * (1.0 - stop_adverse), "STOP_GAP", i, ts, cfg.stop_slippage_mult)
                elif l <= stop:
                    close_position(stop * (1.0 - stop_adverse), "STOP", i, ts, cfg.stop_slippage_mult)
                elif o >= target:
                    close_position(o, "TARGET_GAP", i, ts, 0.0)
                elif h >= target:
                    close_position(target, "TARGET", i, ts, 0.0)
            else:
                if o >= stop:
                    close_position(o * (1.0 + stop_adverse), "STOP_GAP", i, ts, cfg.stop_slippage_mult)
                elif h >= stop:
                    close_position(stop * (1.0 + stop_adverse), "STOP", i, ts, cfg.stop_slippage_mult)
                elif o <= target:
                    close_position(o, "TARGET_GAP", i, ts, 0.0)
                elif l <= target:
                    close_position(target, "TARGET", i, ts, 0.0)
            if pos is not None and (i - pos["entry_bar"]) >= pos["time_exit_bars"]:
                close_position(c, "TIME_EXIT", i, ts, 1.0)

        # 5. Mark-to-market equity and last-bar close
        if pos is not None and i == len(ordered_bars) - 1:
            exit_ts = int(bar.get("close_time") or bar["open_time"])
            close_position(c, "END_OF_DATA", i, exit_ts, 1.0)
        mark_eq = cash
        if pos is not None:
            sign = 1.0 if pos["side"] == "LONG" else -1.0
            mark_eq = cash + (c - pos["entry"]) * pos["qty"] * sign
        curve.append((ts, mark_eq))

    # Any signals after last bar open are reported as not executed, never silently dropped
    while sig_idx < len(sigs):
        sig = sigs[sig_idx]
        sig_idx += 1
        rejected.append({"ts_ms": int(sig.get("ts_ms") or 0), "strategy_id": sig.get("strategy_id"),
                         "reason": "NO_SUBSEQUENT_BAR"})
    for sig in pending_limit:
        expired.append({"ts_ms": int(sig.get("ts_ms") or 0), "strategy_id": sig.get("strategy_id"),
                        "reason": "LIMIT_NOT_FILLED_BY_END"})

    # metrics via reused research backtester
    last_close = float(ordered_bars[-1]["close"])
    metrics = compute_performance_metrics(
        trades, curve, starting_equity=cfg.starting_equity,
        interval="1h" if cfg.interval_minutes == 60 else f"{cfg.interval_minutes}m",
        bars_total=max(1, len(ordered_bars)), bars_in_market=bars_in_market,
        total_notional_traded=total_notional, total_fees=total_fees,
        total_funding=total_funding, total_slippage=total_slip,
        risk_pct=cfg.risk_pct_per_trade,
    )
    dd = drawdown_analysis(curve, cfg.starting_equity)
    entry_breakdown: dict[str, int] = {}
    exit_breakdown: dict[str, int] = {}
    for t in trades:
        entry_breakdown[t["entry_order_type"]] = entry_breakdown.get(t["entry_order_type"], 0) + 1
        exit_breakdown[t["exit_reason"]] = exit_breakdown.get(t["exit_reason"], 0) + 1
    return {
        "ok": True,
        "engine_version": BACKTEST_ENGINE_VERSION,
        "label": cfg.label,
        "symbol": cfg.symbol,
        "config": asdict(cfg),
        "bars": len(ordered_bars),
        "period_start_ms": int(ordered_bars[0]["open_time"]),
        "period_end_ms": last_ts,
        "trades": trades,
        "trade_count": len(trades),
        "limit_signals": limit_signal_count,
        "limit_fills": limit_fill_count,
        "fill_rate_pct": (round(limit_fill_count / limit_signal_count * 100.0, 2)
                          if limit_signal_count > 0 else None),
        "rejected_signals": rejected[:100],
        "rejected_count": len(rejected),
        "expired_signals": expired[:100],
        "expired_count": len(expired),
        "entry_breakdown": entry_breakdown,
        "exit_breakdown": exit_breakdown,
        "equity_curve": [{"ts": ts, "equity": _r(eq, 4)} for ts, eq in curve],
        "metrics": metrics,
        "drawdown": dd,
        "total_fees_usd": _r(total_fees),
        "total_funding_usd": _r(total_funding),
        "total_slippage_usd": _r(total_slip),
        "ending_mark_price": last_close,
        "costs": {
            "maker_fee_bps": cfg.maker_fee_bps, "taker_fee_bps": cfg.taker_fee_bps,
            "spread_bps": cfg.spread_bps, "slippage_bps_per_side": cfg.slippage_bps_per_side,
            "latency_adverse_bps": cfg.latency_adverse_bps, "funding_rate_8h": cfg.funding_rate_8h,
            "execution_model": "event signal -> next bar open/limit; OHLC stop-first path",
        },
        "limitations": [
            "Candle/event path uses OHLC approximations; intrabar order path is unknown (stop-first assumed).",
            "Visible historical depth/queue position is unavailable; limit fills assume touch, no queue model.",
            "Funding uses a constant assumed rate for simulation, not historical funding per bar.",
            "Results are historical simulation, not live fills, and do not prove future profitability.",
        ],
        "research_only": True,
        "live_authorized": "UNREACHABLE",
        "order_execution": False,
    }


# --------------------------------------------------------------- drawdown etc.
def drawdown_analysis(equity_curve: Sequence[tuple[int, float] | dict[str, Any]], starting_equity: float | None = None) -> dict[str, Any]:
    """Max drawdown, duration, recovery and top drawdown episodes from an equity curve."""
    points: list[tuple[int, float]] = []
    for item in equity_curve or []:
        if isinstance(item, dict):
            eq = item.get("equity")
            ts = item.get("ts")
        else:
            ts, eq = item
        if eq is not None:
            points.append((int(ts or 0), float(eq)))
    if not points and starting_equity is None:
        return {"ok": False, "reason": "EMPTY_EQUITY_CURVE"}
    if not points:
        return {"ok": True, "max_drawdown_pct": 0.0, "max_drawdown_abs": 0.0,
                "drawdown_duration_ms": 0, "recovered": True, "recovery_factor": None,
                "top_drawdowns": [], "peak_equity": starting_equity, "trough_equity": starting_equity}
    peak = points[0][1] if starting_equity is None else max(float(starting_equity), points[0][1])
    peak_ts = points[0][0]
    max_dd_frac = 0.0
    max_dd_abs = 0.0
    max_peak_ts = points[0][0]
    max_trough_ts = points[0][0]
    max_trough_equity = points[0][1]
    dd_start_idx = 0
    episodes: list[dict[str, Any]] = []
    in_dd = False
    cur_peak = peak
    cur_peak_ts = peak_ts
    cur_trough = peak
    cur_trough_ts = peak_ts
    for idx, (ts, eq) in enumerate(points):
        if eq >= cur_peak:
            if in_dd:
                episodes.append({
                    "peak_ts": cur_peak_ts, "trough_ts": cur_trough_ts,
                    "recovery_ts": ts, "peak_equity": round(cur_peak, 4),
                    "trough_equity": round(cur_trough, 4),
                    "drawdown_pct": round((cur_peak - cur_trough) / cur_peak * 100.0, 4) if cur_peak > 0 else 0.0,
                    "duration_ms": ts - cur_peak_ts, "recovered": True,
                })
                in_dd = False
            cur_peak = eq
            cur_peak_ts = ts
        else:
            if not in_dd:
                in_dd = True
                cur_trough = eq
                cur_trough_ts = ts
            elif eq < cur_trough:
                cur_trough = eq
                cur_trough_ts = ts
        dd = (cur_peak - eq) / cur_peak if cur_peak > 0 else 0.0
        if dd > max_dd_frac:
            max_dd_frac = dd
            max_dd_abs = cur_peak - eq
            max_peak_ts, max_trough_ts = cur_peak_ts, ts
            max_trough_equity = eq
    if in_dd:
        episodes.append({
            "peak_ts": cur_peak_ts, "trough_ts": cur_trough_ts, "recovery_ts": None,
            "peak_equity": round(cur_peak, 4), "trough_equity": round(cur_trough, 4),
            "drawdown_pct": round((cur_peak - cur_trough) / cur_peak * 100.0, 4) if cur_peak > 0 else 0.0,
            "duration_ms": points[-1][0] - cur_peak_ts, "recovered": False,
        })
    final_eq = points[-1][1]
    recovered = any(ts > max_trough_ts and eq >= (peak if peak > 0 else 0) and ts >= max_peak_ts
                    for ts, eq in points) if max_dd_frac > 0 else True
    # recovery: any equity after trough back to the peak that made the max drawdown
    peak_at_max = max((eq for ts, eq in points if ts <= max_peak_ts), default=points[0][1])
    recovered = any(eq >= peak_at_max for ts, eq in points if ts > max_trough_ts) if max_dd_frac > 0 else True
    total_ret = (final_eq - (starting_equity if starting_equity is not None else points[0][1])) / (starting_equity or points[0][1]) if (starting_equity or points[0][1]) else 0.0
    episodes.sort(key=lambda e: e["drawdown_pct"], reverse=True)
    return {
        "ok": True,
        "max_drawdown_pct": round(max_dd_frac * 100.0, 4),
        "max_drawdown_abs": round(max_dd_abs, 4),
        "peak_ts": max_peak_ts, "trough_ts": max_trough_ts,
        "peak_equity": round(peak_at_max, 4), "trough_equity": round(max_trough_equity, 4),
        "drawdown_duration_ms": max(0, max_trough_ts - max_peak_ts),
        "recovered": recovered,
        "recovery_factor": round(total_ret / max_dd_frac, 4) if max_dd_frac > 1e-12 else None,
        "total_return_pct": round(total_ret * 100.0, 4),
        "top_drawdowns": episodes[:5],
    }


# --------------------------------------------------------------- statistics
def block_bootstrap_ci(
    values: Sequence[float],
    *,
    block_size: int = 5,
    n_boot: int = 1000,
    alpha: float = 0.05,
    seed: int = 42,
) -> dict[str, Any]:
    """Deterministic moving-block bootstrap CI for the mean (serial dependence aware)."""
    vs = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    n = len(vs)
    if n < 5:
        return {"ok": False, "reason": "INSUFFICIENT_SAMPLES", "n": n}
    bs = max(1, min(int(block_size), n))
    n_blocks = max(1, int(math.ceil(n / bs)))
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(max(100, int(n_boot))):
        sample: list[float] = []
        for _b in range(n_blocks):
            start = rng.randrange(0, n - bs + 1)
            sample.extend(vs[start:start + bs])
        sample = sample[:n]
        means.append(sum(sample) / len(sample))
    means.sort()
    lo = means[max(0, int((alpha / 2.0) * (len(means) - 1)))]
    hi = means[min(len(means) - 1, int((1.0 - alpha / 2.0) * (len(means) - 1)))]
    return {
        "ok": True, "method": "moving_block_bootstrap", "block_size": bs,
        "n": n, "n_boot": n_boot, "seed": seed,
        "point": round(sum(vs) / n, 6),
        "ci_low": round(lo, 6), "ci_high": round(hi, 6), "alpha": alpha,
        "note": "Bootstrap uncertainty on observed trades; it does not remove selection bias.",
    }


def permutation_test_mean(
    values: Sequence[float],
    *,
    n_perm: int = 2000,
    seed: int = 42,
) -> dict[str, Any]:
    """Sign-flip permutation test for mean > 0 (deterministic)."""
    vs = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    n = len(vs)
    if n < 5:
        return {"ok": False, "reason": "INSUFFICIENT_SAMPLES", "n": n}
    obs = sum(vs) / n
    rng = random.Random(seed)
    ge = 0
    for _ in range(max(100, int(n_perm))):
        s = 0.0
        for v in vs:
            s += v if rng.random() >= 0.5 else -v
        if s / n >= obs - 1e-15:
            ge += 1
    p = (ge + 1) / (int(n_perm) + 1)
    return {
        "ok": True, "test": "sign_flip_permutation_mean_gt_zero", "n": n,
        "observed_mean": round(obs, 6), "n_perm": n_perm, "seed": seed,
        "p_value_one_sided": round(p, 6),
        "significant_05": p < 0.05,
        "note": "Small samples cannot establish statistical reliability.",
    }


def evaluate_statistical_validation(
    trades: Sequence[dict[str, Any]],
    equity_curve: Sequence[tuple[int, float] | dict[str, Any]],
    *,
    n_trials: int = 12,
    trial_returns: Sequence[Sequence[float]] | None = None,
) -> dict[str, Any]:
    """Bootstrap, block bootstrap, permutation, multiple-testing, DSR and PBO."""
    net = [float(t.get("net_pnl") or 0.0) for t in trades]
    r_mults = [float(t.get("r_multiple") or 0.0) for t in trades]
    out: dict[str, Any] = {
        "statistical_validation_version": VALIDATION_ENGINE_VERSION,
        "trades": len(trades),
        "independent_observations_note": ("Trades on overlapping bars/symbols are not independent; "
                                          "sample counts below are trade counts unless stated."),
    }
    if len(trades) < 5:
        out.update({
            "status": "INSUFFICIENT_DATA",
            "reason": "FEWER_THAN_5_TRADES",
            "bootstrap_ci": bootstrap_ci(net) if len(net) >= 5 else {"ok": False, "reason": "INSUFFICIENT_SAMPLES", "n": len(net)},
            "block_bootstrap": block_bootstrap_ci(net),
            "permutation": permutation_test_mean(net),
            "multiple_testing": None,
            "deflated_sharpe": None,
            "pbo": None,
        })
        return out
    simple = bootstrap_ci(net, n_boot=2000, seed=42)
    block = block_bootstrap_ci(net, block_size=max(1, min(5, len(net) // 4 or 1)), n_boot=2000, seed=42)
    perm = permutation_test_mean(net, n_perm=2000, seed=42)
    mt = multiple_testing_correction([perm.get("p_value_one_sided", 1.0)], alpha=0.05)
    # non-annualized Sharpe from equity bar returns for DSR
    points = [(int((x.get("ts") if isinstance(x, dict) else x[0]) or 0),
               float(x.get("equity") if isinstance(x, dict) else x[1])) for x in (equity_curve or [])]
    rets = [points[i][1] / points[i - 1][1] - 1.0 for i in range(1, len(points)) if points[i - 1][1] > 0]
    dsr = None
    if len(rets) >= 10:
        mu = sum(rets) / len(rets)
        var = sum((r - mu) ** 2 for r in rets) / (len(rets) - 1)
        sr_per_bar = mu / math.sqrt(var) if var > 0 else 0.0
        dsr = deflated_sharpe_ratio(sr_per_bar, n_trials, len(rets))
    pbo = estimate_pbo(trial_returns, n_splits=4) if trial_returns else {"ok": False, "reason": "NEED_MULTI_TRIAL_RETURNS"}
    out.update({
        "status": "ESTIMATE_ONLY" if len(trades) < 30 else "EVALUATED",
        "sample_warning": "TRADE_COUNT_BELOW_30_STATISTICALLY_INCONCLUSIVE" if len(trades) < 30 else None,
        "bootstrap_ci": simple,
        "block_bootstrap": block,
        "permutation": perm,
        "multiple_testing": mt,
        "deflated_sharpe": dsr,
        "pbo": pbo,
        "r_multiple_bootstrap": bootstrap_ci(r_mults) if len(r_mults) >= 5 else None,
    })
    return out


# --------------------------------------------------------------- walk-forward
def make_walk_forward_folds(
    n_samples: int,
    timestamps: Sequence[int] | None = None,
    *,
    n_folds: int = 4,
    min_train_obs: int = 40,
    purge: int = 1,
    embargo: int = 1,
    expanding: bool = True,
) -> dict[str, Any]:
    """Chronological purged/embargoed folds; never shuffles; no train/test overlap."""
    from .validation import purged_walk_forward_splits

    p = max(0, int(purge))
    e = max(0, int(embargo))
    folds_raw = purged_walk_forward_splits(int(n_samples), n_folds=n_folds,
                                            min_train_bars=min_train_obs, purge_bars=p,
                                            embargo_bars=e, expanding=expanding)
    if not folds_raw:
        return {
            "ok": False, "reason": "INSUFFICIENT_OBSERVATIONS_FOR_WALK_FORWARD",
            "n_samples": n_samples, "n_folds_requested": n_folds,
            "min_train_obs": min_train_obs, "purge": p, "embargo": e, "folds": [],
        }
    folds: list[dict[str, Any]] = []
    for f in folds_raw:
        tr = f["train_idx"]
        te = f["test_idx"]
        fold = {
            "fold": f["fold"], "mode": f["mode"],
            "purge_bars": p, "embargo_bars": e,
            "train_start_idx": tr[0], "train_end_idx": tr[-1],
            "test_start_idx": te[0], "test_end_idx": te[-1],
            "train_observations": len(tr), "test_observations": len(te),
            "gap_between_train_and_test": te[0] - tr[-1] - 1,
        }
        if timestamps is not None and len(timestamps) >= n_samples:
            ts = list(timestamps[:n_samples])
            fold.update({
                "train_start_ms": int(ts[tr[0]]), "train_end_ms": int(ts[tr[-1]]),
                "test_start_ms": int(ts[te[0]]), "test_end_ms": int(ts[te[-1]]),
            })
        folds.append(fold)
    return {
        "ok": True, "mode": "expanding" if expanding else "rolling",
        "n_samples": n_samples, "n_folds": len(folds),
        "min_train_obs": min_train_obs, "purge": p, "embargo": e,
        "folds": folds,
        "note": "Chronological folds only; purge and embargo separate train and test windows.",
    }


def evaluate_walk_forward_strategy(
    snapshots: Sequence[dict[str, Any]],
    strategy_id: str,
    *,
    n_folds: int = 4,
    min_train_obs: int = 20,
    purge: int = 1,
    embargo: int = 1,
) -> dict[str, Any]:
    """Evaluate candidate occurrence per PIT snapshot across chronological folds."""
    ts = [int(s.get("ts_ms") or 0) for s in snapshots]
    split = make_walk_forward_folds(len(snapshots), ts, n_folds=n_folds, min_train_obs=min_train_obs,
                                    purge=purge, embargo=embargo)
    if not split["ok"]:
        return {**split, "strategy_id": strategy_id, "fold_results": []}
    rows: list[dict[str, Any]] = []
    for f in split["folds"]:
        tr = [snapshots[i] for i in range(f["train_start_idx"], f["train_end_idx"] + 1)]
        te = [snapshots[i] for i in range(f["test_start_idx"], f["test_end_idx"] + 1)]

        def _count(snaps: Sequence[dict[str, Any]]) -> dict[str, Any]:
            evals = 0
            cands = 0
            for s in snaps:
                for sig in s.get("signals") or []:
                    if sig.get("strategy_id") == strategy_id:
                        evals += 1
                        if sig.get("status") == "CANDIDATE":
                            cands += 1
            return {"evaluations": evals, "candidate_signals": cands,
                    "candidate_rate": round(cands / evals, 4) if evals else None}

        rows.append({
            "fold": f["fold"],
            "train": _count(tr), "test_oos": _count(te),
            "test_start_ms": f.get("test_start_ms"), "test_end_ms": f.get("test_end_ms"),
        })
    return {
        "ok": True, "strategy_id": strategy_id, "splits": split,
        "fold_results": rows,
        "note": "Snapshots are rare in the captured MCP sample; fold candidate counts are not statistical proof.",
    }


# ----------------------------------------------------------------- baselines
def _atr_from_closed(candles: Sequence[dict[str, Any]], period: int = 14) -> float | None:
    if len(candles) < 2:
        return None
    trs: list[float] = []
    for i in range(max(1, len(candles) - period), len(candles)):
        h, l, pc = float(candles[i]["high"]), float(candles[i]["low"]), float(candles[i - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return (sum(trs) / len(trs)) if trs else None


def _sma(vals: Sequence[float], n: int) -> float | None:
    if len(vals) < n or n <= 0:
        return None
    return sum(vals[-n:]) / n


def baseline_signal_fn(name: str, *, warmup: int = 30, seed: int = 42) -> Callable[[Sequence[dict[str, Any]]], dict[str, Any] | None]:
    """Return a deterministic signal_fn for research baselines (no order-flow claim)."""
    name = name.lower()

    def fn(candles: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
        n = len(candles)
        if n < max(3, warmup):
            return None
        closes = [float(c["close"]) for c in candles]
        c = closes[-1]
        atr = _atr_from_closed(candles, 14)
        if atr is None or atr <= 0:
            atr = c * 0.005
        if name == "buy_and_hold":
            if n == warmup:
                return {"side": "LONG", "stop": c - atr * 100.0, "target": c + atr * 200.0,
                        "time_exit_bars": 10_000, "confidence": 0.5, "reasons": ["BASELINE_BUY_HOLD"]}
            return None
        if name == "flat":
            return None
        if name == "momentum":
            sma20 = _sma(closes, 20)
            ret5 = (closes[-1] / closes[-6] - 1.0) if n >= 6 and closes[-6] > 0 else 0.0
            if sma20 is None:
                return None
            if c > sma20 and ret5 > 0:
                return {"side": "LONG", "stop": c - 2.0 * atr, "target": c + 3.0 * atr,
                        "time_exit_bars": 24, "confidence": 0.5, "reasons": ["BASELINE_MOMENTUM_LONG"]}
            if c < sma20 and ret5 < 0:
                return {"side": "SHORT", "stop": c + 2.0 * atr, "target": c - 3.0 * atr,
                        "time_exit_bars": 24, "confidence": 0.5, "reasons": ["BASELINE_MOMENTUM_SHORT"]}
            return None
        if name == "mean_reversion":
            if n < 21:
                return None
            window = closes[-21:-1]
            mean = sum(window) / len(window)
            var = sum((x - mean) ** 2 for x in window) / max(1, len(window) - 1)
            sd = math.sqrt(var)
            if sd <= 0:
                return None
            if c <= mean - 2.0 * sd:
                return {"side": "LONG", "stop": c - 2.0 * atr, "target": c + 1.5 * atr,
                        "time_exit_bars": 12, "confidence": 0.5, "reasons": ["BASELINE_MEANREV_LONG"]}
            if c >= mean + 2.0 * sd:
                return {"side": "SHORT", "stop": c + 2.0 * atr, "target": c - 1.5 * atr,
                        "time_exit_bars": 12, "confidence": 0.5, "reasons": ["BASELINE_MEANREV_SHORT"]}
            return None
        if name == "random_entry":
            ts = int(candles[-1].get("close_time") or candles[-1].get("open_time") or n)
            h = hashlib.sha256(f"{seed}:{ts}".encode("utf-8")).digest()
            u = int.from_bytes(h[:4], "big") / 2 ** 32
            if u >= 0.08:
                return None
            side = "LONG" if (h[4] % 2 == 0) else "SHORT"
            if side == "LONG":
                return {"side": "LONG", "stop": c - 2.0 * atr, "target": c + 3.0 * atr,
                        "time_exit_bars": 24, "confidence": 0.5, "reasons": ["BASELINE_RANDOM_LONG"]}
            return {"side": "SHORT", "stop": c + 2.0 * atr, "target": c - 3.0 * atr,
                    "time_exit_bars": 24, "confidence": 0.5, "reasons": ["BASELINE_RANDOM_SHORT"]}
        raise ValueError(f"Unknown baseline: {name}")

    return fn


def run_baseline_backtest(
    name: str,
    candles: Sequence[dict[str, Any]],
    *,
    symbol: str = "BTCUSDT",
    interval: str = "1h",
    costs: Mapping[str, float] | None = None,
    warmup: int = 30,
    seed: int = 42,
    starting_equity: float = 1000.0,
) -> dict[str, Any]:
    """Run one simple baseline through the existing Phase 4 causal backtester."""
    costs = dict(costs or {})
    btcfg = BacktestConfig(
        symbol=symbol, interval=interval, starting_equity=starting_equity,
        fees_bps_per_side=float(costs.get("taker_fee_bps", 5.0)),
        spread_bps=float(costs.get("spread_bps", 1.0)),
        slippage_bps_per_side=float(costs.get("slippage_bps_per_side", 2.0)),
        funding_rate_8h=0.0001, partial_fill_ratio=1.0, latency_adverse_bps=0.0,
        risk_pct_per_trade=0.5, max_leverage=2.0, time_exit_bars=24,
        allow_short=True, warmup=warmup, min_conclusive_trades=30,
        data_mode="HISTORICAL",
    )
    fn = baseline_signal_fn(name, warmup=warmup, seed=seed)
    res = run_research_backtest(candles, fn, btcfg)
    return {
        **res,
        "baseline": name,
        "symbol": symbol,
        "interval": interval,
        "dataset_note": "Same historical candles and cost assumptions as the strategy comparison.",
    }


def baseline_cost_sensitivity(
    name: str,
    candles: Sequence[dict[str, Any]],
    *,
    symbol: str = "BTCUSDT",
    interval: str = "1h",
    cost_grid: Sequence[dict[str, Any]] | None = None,
    warmup: int = 30,
) -> dict[str, Any]:
    grid = list(cost_grid or DEFAULT_COST_GRID)
    rows: list[dict[str, Any]] = []
    for c in grid:
        res = run_baseline_backtest(name, candles, symbol=symbol, interval=interval, costs=c, warmup=warmup)
        m = res.get("metrics") or {}
        rows.append({
            "label": c.get("label"), "maker_fee_bps": c.get("maker_fee_bps"),
            "taker_fee_bps": c.get("taker_fee_bps"), "spread_bps": c.get("spread_bps"),
            "slippage_bps_per_side": c.get("slippage_bps_per_side"),
            "ok": res.get("ok"), "trades": m.get("trades"),
            "gross_return_pct": m.get("gross_return_pct"),
            "net_return_pct": m.get("total_net_return_pct"),
            "expectancy_net_usd": m.get("expectancy_net_usd"),
            "profit_factor_net": m.get("profit_factor_net"),
            "max_drawdown_pct": m.get("max_drawdown_pct"),
            "total_fees_usd": m.get("total_fees_usd"),
            "total_funding_usd": m.get("total_funding_usd"),
            "total_slippage_usd": m.get("total_slippage_usd"),
        })
    return {
        "baseline": name, "symbol": symbol, "interval": interval,
        "cost_grid": grid, "rows": rows,
        "positive_net_across_all_costs": all((r["net_return_pct"] or 0) > 0 for r in rows) if rows else None,
    }


def baseline_walk_forward(
    name: str,
    candles: Sequence[dict[str, Any]],
    *,
    symbol: str = "BTCUSDT",
    interval: str = "1h",
    n_folds: int = 4,
    min_train_bars: int = 120,
    purge_bars: int = 2,
    embargo_bars: int = 2,
    warmup: int = 20,
) -> dict[str, Any]:
    """Chronological walk-forward for a baseline; final fold test is never trimmed."""
    from .validation import purged_walk_forward_splits

    n = len(candles)
    splits = purged_walk_forward_splits(n, n_folds=n_folds, min_train_bars=min_train_bars,
                                        purge_bars=purge_bars, embargo_bars=embargo_bars, expanding=True)
    if not splits:
        return {"ok": False, "baseline": name, "reason": "INSUFFICIENT_BARS_FOR_FOLDS", "folds": []}
    folds: list[dict[str, Any]] = []
    for sp in splits:
        tr = candles[sp["train_idx"][0]: sp["train_idx"][-1] + 1]
        te = candles[sp["test_idx"][0]: sp["test_idx"][-1] + 1]
        tr_res = run_baseline_backtest(name, tr, symbol=symbol, interval=interval, warmup=warmup)
        te_res = run_baseline_backtest(name, te, symbol=symbol, interval=interval, warmup=warmup)
        tm, om = tr_res.get("metrics") or {}, te_res.get("metrics") or {}
        folds.append({
            "fold": sp["fold"],
            "train_start_ms": tr[0]["open_time"], "train_end_ms": tr[-1].get("close_time"),
            "test_start_ms": te[0]["open_time"], "test_end_ms": te[-1].get("close_time"),
            "train_obs": len(tr), "test_obs": len(te),
            "purge_bars": purge_bars, "embargo_bars": embargo_bars,
            "gap_bars": sp["test_idx"][0] - sp["train_idx"][-1] - 1,
            "train": {"ok": tr_res.get("ok"), "trades": tm.get("trades"),
                      "net_return_pct": tm.get("total_net_return_pct"),
                      "expectancy_net_usd": tm.get("expectancy_net_usd"),
                      "profit_factor_net": tm.get("profit_factor_net")},
            "test_oos": {"ok": te_res.get("ok"), "trades": om.get("trades"),
                         "net_return_pct": om.get("total_net_return_pct"),
                         "expectancy_net_usd": om.get("expectancy_net_usd"),
                         "profit_factor_net": om.get("profit_factor_net"),
                         "max_drawdown_pct": om.get("max_drawdown_pct")},
        })
    oos_trades = sum((f["test_oos"]["trades"] or 0) for f in folds)
    oos_positive = sum(1 for f in folds if (f["test_oos"]["net_return_pct"] or 0) > 0)
    train_pos = sum(1 for f in folds if (f["train"]["net_return_pct"] or 0) > 0)
    return {
        "ok": True, "baseline": name, "symbol": symbol, "fold_count": len(folds),
        "folds": folds, "oos_trades": oos_trades,
        "oos_positive_folds": oos_positive, "train_positive_folds": train_pos,
        "robust_across_folds": bool(len(folds) >= 3 and oos_positive == len(folds)),
        "note": "Purged/embargoed chronological folds; final test segment was never used for tuning.",
    }


# ----------------------------------------------------------- order-flow costs
def orderflow_cost_sensitivity(
    signal_events: Sequence[dict[str, Any]],
    bars: Sequence[dict[str, Any]],
    *,
    base_cfg: OrderFlowExecutionConfig | None = None,
    cost_grid: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    base = base_cfg or OrderFlowExecutionConfig()
    grid = list(cost_grid or DEFAULT_COST_GRID)
    rows: list[dict[str, Any]] = []
    for c in grid:
        cfg = copy.deepcopy(base)
        cfg.maker_fee_bps = float(c.get("maker_fee_bps", cfg.maker_fee_bps))
        cfg.taker_fee_bps = float(c.get("taker_fee_bps", cfg.taker_fee_bps))
        cfg.spread_bps = float(c.get("spread_bps", cfg.spread_bps))
        cfg.slippage_bps_per_side = float(c.get("slippage_bps_per_side", cfg.slippage_bps_per_side))
        res = simulate_orderflow_signals(signal_events, bars, cfg)
        m = res.get("metrics") or {}
        rows.append({
            "label": c.get("label"), "maker_fee_bps": cfg.maker_fee_bps,
            "taker_fee_bps": cfg.taker_fee_bps, "spread_bps": cfg.spread_bps,
            "slippage_bps_per_side": cfg.slippage_bps_per_side,
            "ok": res.get("ok"), "trades": res.get("trade_count", 0),
            "gross_return_pct": m.get("gross_return_pct"),
            "net_return_pct": m.get("total_net_return_pct"),
            "expectancy_net_usd": m.get("expectancy_net_usd"),
            "profit_factor_net": m.get("profit_factor_net"),
            "max_drawdown_pct": m.get("max_drawdown_pct"),
            "total_fees_usd": res.get("total_fees_usd"),
            "total_funding_usd": res.get("total_funding_usd"),
            "total_slippage_usd": res.get("total_slippage_usd"),
        })
    evaluated = [r for r in rows if (r.get("trades") or 0) > 0]
    return {
        "cost_grid": grid, "rows": rows,
        "trades_total": sum((r.get("trades") or 0) for r in rows),
        "positive_net_across_all_costs": all((r["net_return_pct"] or 0) > 0 for r in evaluated) if evaluated else None,
        "note": "If there are no trades, cost sensitivity is INSUFFICIENT_DATA and never treated as profitable.",
    }


# ----------------------------------------------------------- portfolio level
def simulate_portfolio_signals(
    signals_by_symbol: Mapping[str, Sequence[dict[str, Any]]],
    bars_by_symbol: Mapping[str, Sequence[dict[str, Any]]],
    cfg: OrderFlowExecutionConfig | None = None,
) -> dict[str, Any]:
    """Synchronized multi-symbol portfolio simulation with shared capital.

    Rules: one position per symbol, max concurrent positions, risk-based sizing,
    shared cash, no martingale/leverage escalation. Signals execute at the next
    synchronized bar open for that symbol.
    """
    cfg = cfg or OrderFlowExecutionConfig(max_concurrent_positions=3, max_leverage=1.0,
                                          risk_pct_per_trade=0.25, entry_order_type="market")
    symbols = sorted(set(signals_by_symbol) | set(bars_by_symbol))
    # Build synchronized bar timeline keyed by open_time
    by_ts: dict[int, dict[str, dict[str, Any]]] = {}
    last_close: dict[str, float] = {}
    for sym in symbols:
        for b in bars_by_symbol.get(sym) or []:
            b_open = b.get("open_time")
            if b_open is None:
                continue
            ts = int(b_open)
            by_ts.setdefault(ts, {})[sym] = b
    if not by_ts:
        return {"ok": False, "reason": "NO_BARS", "label": cfg.label}
    sig_lists = {sym: sorted((dict(s) for s in (signals_by_symbol.get(sym) or [])),
                             key=lambda s: int(s.get("ts_ms") or 0)) for sym in symbols}
    sig_idx = {sym: 0 for sym in symbols}
    cash = float(cfg.starting_equity)
    positions: dict[str, dict[str, Any]] = {}
    trades: list[dict[str, Any]] = []
    curve: list[tuple[int, float]] = []
    rejected: list[dict[str, Any]] = []
    total_fees = total_funding = total_slip = total_notional = 0.0
    concurrent_counts: list[int] = []
    gross_exposure_series: list[float] = []
    stop_events_by_ts: dict[int, int] = {}
    symbol_realized: dict[str, float] = {}
    fee_taker = cfg.taker_fee_bps / 10_000.0
    fee_maker = cfg.maker_fee_bps / 10_000.0

    def close_sym(sym: str, pos: dict[str, Any], raw_exit: float, reason: str, ts: int) -> None:
        nonlocal cash, total_fees, total_slip, total_notional
        sign = 1.0 if pos["side"] == "LONG" else -1.0
        is_target = reason in ("TARGET", "TARGET_GAP")
        exit_cost = 0.0 if is_target else _exit_cost_frac(cfg, cfg.stop_slippage_mult if "STOP" in reason else 1.0)
        fill_exit = raw_exit * (1.0 - sign * exit_cost)
        exit_fee = fill_exit * pos["qty"] * (fee_maker if is_target else fee_taker)
        slip_usd = abs(fill_exit - raw_exit) * pos["qty"]
        net = (fill_exit - pos["entry"]) * pos["qty"] * sign - pos["entry_fee"] - exit_fee - pos["funding_paid"]
        gross = (raw_exit - pos["raw_entry"]) * pos["qty"] * sign
        cash += (fill_exit - pos["entry"]) * pos["qty"] * sign - exit_fee
        total_fees += exit_fee
        total_slip += slip_usd
        total_notional += fill_exit * pos["qty"]
        symbol_realized[sym] = symbol_realized.get(sym, 0.0) + net
        trades.append({
            "n": len(trades) + 1, "symbol": sym, "strategy_id": pos["strategy_id"],
            "side": pos["side"], "entry_ts": pos["entry_ts"], "exit_ts": ts,
            "raw_entry": _r(pos["raw_entry"], 8), "entry": _r(pos["entry"], 8),
            "raw_exit": _r(raw_exit, 8), "exit": _r(fill_exit, 8), "qty": _r(pos["qty"], 8),
            "gross_pnl": _r(gross, 6), "net_pnl": _r(net, 6),
            "r_multiple": _r(net / pos["risk_amount"], 4) if pos["risk_amount"] > 0 else 0.0,
            "fees": _r(pos["entry_fee"] + exit_fee, 6), "funding": _r(pos["funding_paid"], 6),
            "slippage": _r(pos["entry_slip"] + slip_usd, 6), "exit_reason": reason,
            "bars_held": pos["bars_held"], "holding_ms": ts - pos["entry_ts"],
        })
        if "STOP" in reason:
            stop_events_by_ts[ts] = stop_events_by_ts.get(ts, 0) + 1
        positions.pop(sym, None)

    bar_ms_default = 3_600_000
    for ts in sorted(by_ts):
        bars_here = by_ts[ts]
        # funding + manage open positions on their bars
        for sym, bar in bars_here.items():
            o, h, l, c = (float(bar[k]) for k in ("open", "high", "low", "close"))
            last_close[sym] = c
            if sym in positions:
                pos = positions[sym]
                pos["bars_held"] += 1
                bar_ms = cfg.interval_minutes * 60_000 or bar_ms_default
                fund_cost = pos["qty"] * c * abs(cfg.funding_rate_8h * (bar_ms / 28_800_000.0))
                cash -= fund_cost
                pos["funding_paid"] += fund_cost
                total_funding += fund_cost
                long = pos["side"] == "LONG"
                stop, target = pos["stop"], pos["target"]
                if long:
                    if o <= stop:
                        close_sym(sym, pos, o, "STOP_GAP", int(bar.get("close_time") or ts))
                    elif l <= stop:
                        close_sym(sym, pos, stop, "STOP", int(bar.get("close_time") or ts))
                    elif o >= target:
                        close_sym(sym, pos, o, "TARGET_GAP", int(bar.get("close_time") or ts))
                    elif h >= target:
                        close_sym(sym, pos, target, "TARGET", int(bar.get("close_time") or ts))
                else:
                    if o >= stop:
                        close_sym(sym, pos, o, "STOP_GAP", int(bar.get("close_time") or ts))
                    elif h >= stop:
                        close_sym(sym, pos, stop, "STOP", int(bar.get("close_time") or ts))
                    elif o <= target:
                        close_sym(sym, pos, o, "TARGET_GAP", int(bar.get("close_time") or ts))
                    elif l <= target:
                        close_sym(sym, pos, target, "TARGET", int(bar.get("close_time") or ts))
                if sym in positions and (positions[sym]["bars_held"] >= positions[sym]["time_exit_bars"]):
                    close_sym(sym, positions[sym], c, "TIME_EXIT", int(bar.get("close_time") or ts))
        # entries: process pending signals for bars at this timestamp
        for sym, bar in bars_here.items():
            sigs = sig_lists.get(sym) or []
            while sig_idx[sym] < len(sigs) and int(sigs[sig_idx[sym]].get("ts_ms") or 0) <= ts:
                sig = sigs[sig_idx[sym]]
                sig_idx[sym] += 1
                if sym in positions:
                    rejected.append({"ts_ms": ts, "symbol": sym, "reason": "SYMBOL_POSITION_OPEN"})
                    continue
                if len(positions) >= cfg.max_concurrent_positions:
                    rejected.append({"ts_ms": ts, "symbol": sym, "reason": "MAX_CONCURRENT_POSITIONS"})
                    continue
                side = str(sig.get("side") or "").upper()
                if side not in ("LONG", "SHORT") or (side == "SHORT" and not cfg.allow_short):
                    rejected.append({"ts_ms": ts, "symbol": sym, "reason": "SIDE_NOT_ALLOWED"})
                    continue
                stop, target = sig.get("stop"), sig.get("target")
                if stop is None or target is None:
                    rejected.append({"ts_ms": ts, "symbol": sym, "reason": "MISSING_STOP_TARGET"})
                    continue
                sign = 1.0 if side == "LONG" else -1.0
                o = float(bar["open"])
                fill = o * (1.0 + sign * _entry_cost_frac(cfg))
                stop, target = float(stop), float(target)
                if (sign > 0 and not (stop < target)) or (sign < 0 and not (target < stop)):
                    rejected.append({"ts_ms": ts, "symbol": sym, "reason": "INVALID_STOP_TARGET_ORDER",
                                    "stop": stop, "target": target})
                    continue
                if sign > 0 and stop >= fill:
                    rejected.append({"ts_ms": ts, "symbol": sym, "reason": "INVALID_LONG_STOP_GEOMETRY",
                                    "entry_bar_open": o, "stop": stop, "target": target, "entry": _r(fill, 8)})
                    continue
                if sign < 0 and stop <= fill:
                    rejected.append({"ts_ms": ts, "symbol": sym, "reason": "INVALID_SHORT_STOP_GEOMETRY",
                                    "entry_bar_open": o, "stop": stop, "target": target, "entry": _r(fill, 8)})
                    continue
                # mark-to-market equity before entry for risk sizing
                eq_now = cash + sum((last_close.get(s, p["entry"]) - p["entry"]) * p["qty"] *
                                    (1.0 if p["side"] == "LONG" else -1.0) for s, p in positions.items())
                if eq_now <= 0:
                    rejected.append({"ts_ms": ts, "symbol": sym, "reason": "NON_POSITIVE_EQUITY"})
                    continue
                # Do not add gross exposure beyond equity * max_leverage
                gross_now = sum(abs(last_close.get(s, p["entry"]) * p["qty"]) for s, p in positions.items())
                risk_amt = eq_now * cfg.risk_pct_per_trade / 100.0
                stop_dist = abs(fill - stop)
                qty = min(risk_amt / stop_dist if stop_dist > 0 else 0.0, eq_now * cfg.max_leverage / fill)
                qty = _finance_qty(qty * cfg.partial_fill_ratio, cfg.qty_step)
                if qty <= 0 or qty * fill < cfg.min_notional:
                    rejected.append({"ts_ms": ts, "symbol": sym, "reason": "SIZE_BELOW_MIN"})
                    continue
                if gross_now + qty * fill > eq_now * cfg.max_leverage * 1.0001:
                    rejected.append({"ts_ms": ts, "symbol": sym, "reason": "PORTFOLIO_EXPOSURE_LIMIT"})
                    continue
                entry_fee = qty * fill * fee_taker
                entry_slip = abs(fill - o) * qty
                cash -= entry_fee
                total_fees += entry_fee
                total_slip += entry_slip
                total_notional += qty * fill
                positions[sym] = {
                    "strategy_id": sig.get("strategy_id") or "portfolio", "side": side, "qty": qty,
                    "raw_entry": o, "entry": fill, "stop": stop, "target": target,
                    "entry_ts": ts, "risk_amount": risk_amt, "entry_fee": entry_fee,
                    "entry_slip": entry_slip, "funding_paid": 0.0, "bars_held": 0,
                    "time_exit_bars": max(1, int(round(float(sig.get("time_exit_minutes") or 60) /
                                                       max(1, cfg.interval_minutes)))),
                }
        # mark-to-market after bar close
        equity = cash
        gross_exp = 0.0
        for s, p in positions.items():
            px = last_close.get(s, p["entry"])
            sign = 1.0 if p["side"] == "LONG" else -1.0
            equity += (px - p["entry"]) * p["qty"] * sign
            gross_exp += abs(px * p["qty"])
        curve.append((ts, equity))
        concurrent_counts.append(len(positions))
        gross_exposure_series.append(gross_exp)

    # Close remaining positions at last known close
    if positions:
        last_ts = max(by_ts)
        for sym in list(positions.keys()):
            close_sym(sym, positions[sym], last_close.get(sym, positions[sym]["entry"]), "END_OF_DATA", last_ts)
        if curve:
            curve[-1] = (last_ts, cash)
    metrics = compute_performance_metrics(
        trades, curve, starting_equity=cfg.starting_equity, interval="1h",
        bars_total=max(1, len(curve)), bars_in_market=sum(concurrent_counts),
        total_notional_traded=total_notional, total_fees=total_fees,
        total_funding=total_funding, total_slippage=total_slip, risk_pct=cfg.risk_pct_per_trade,
    )
    dd = drawdown_analysis(curve, cfg.starting_equity)
    # symbol concentration HHI of realised net PnL absolute contribution
    abs_pnl = [abs(v) for v in symbol_realized.values() if abs(v) > 0]
    hhi = (sum((v / sum(abs_pnl)) ** 2 for v in abs_pnl)) if abs_pnl else None
    # per-symbol return correlation from portfolio equity is not enough; compute aligned bar returns
    corr = _symbol_return_correlation(bars_by_symbol, symbols)
    simultaneous_stops = {str(k): v for k, v in stop_events_by_ts.items() if v >= 2}
    return {
        "ok": True, "engine_version": BACKTEST_ENGINE_VERSION, "label": cfg.label,
        "portfolio_version": "portfolio_validation_v1", "symbols": symbols,
        "config": asdict(cfg),
        "trades": trades, "trade_count": len(trades),
        "rejected_count": len(rejected), "rejected_sample": rejected[:50],
        "equity_curve": [{"ts": ts, "equity": _r(e, 4)} for ts, e in curve],
        "metrics": metrics, "drawdown": dd,
        "exposure": {
            "max_concurrent_positions": max(concurrent_counts) if concurrent_counts else 0,
            "avg_concurrent_positions": round(sum(concurrent_counts) / len(concurrent_counts), 3) if concurrent_counts else 0.0,
            "max_gross_exposure_usd": _r(max(gross_exposure_series) if gross_exposure_series else 0.0, 4),
            "avg_gross_exposure_usd": _r(sum(gross_exposure_series) / len(gross_exposure_series), 4) if gross_exposure_series else 0.0,
            "max_gross_exposure_pct_equity": _r(max((g / max(1e-9, e)) for g, (_, e) in zip(gross_exposure_series, curve)) * 100.0, 4) if curve else None,
            "concentration_hhi_pnl": _r(hhi, 4),
            "symbol_net_pnl": {k: _r(v, 6) for k, v in symbol_realized.items()},
        },
        "simultaneous_stops": {"timestamp_count": len(simultaneous_stops), "events_by_ts": simultaneous_stops,
                               "note": "Counts timestamps with >=2 STOP exits across symbols; correlated risk event."},
        "return_correlation": corr,
        "limitations": [
            "Synchronized bar simulation with shared capital and hard exposure cap; no martingale or leverage escalation.",
            "Crypto pairs are correlated; max concurrent positions limits concentration but does not remove correlation risk.",
            "Execution uses bar OHLC stop-first approximation; no queue or partial book depth model.",
            "Historical simulation only; not live and not a prediction.",
        ],
        "research_only": True, "live_authorized": "UNREACHABLE", "order_execution": False,
    }


def _symbol_return_correlation(bars_by_symbol: Mapping[str, Sequence[dict[str, Any]]],
                               symbols: Sequence[str]) -> dict[str, Any]:
    """Pearson correlation matrix of aligned bar close-to-close returns."""
    by_ts: dict[int, dict[str, float]] = {}
    for sym in symbols:
        for b in bars_by_symbol.get(sym) or []:
            t = b.get("open_time")
            if t is None:
                continue
            by_ts.setdefault(int(t), {})[sym] = float(b.get("close") or 0.0)
    common = sorted(t for t, row in by_ts.items() if sum(1 for s in symbols if s in row) >= 2)
    rets: dict[str, list[float]] = {s: [] for s in symbols}
    prev: dict[str, float] | None = None
    for t in common:
        row = by_ts[t]
        if prev is not None:
            for s in symbols:
                if s in row and s in prev and prev[s] > 0 and row[s] > 0:
                    rets[s].append(row[s] / prev[s] - 1.0)
                else:
                    rets[s].append(float("nan"))
        prev = row
    matrix: dict[str, dict[str, float | None]] = {}
    for i, a in enumerate(symbols):
        matrix[a] = {}
        for b in symbols:
            pairs = [(x, y) for x, y in zip(rets[a], rets[b]) if math.isfinite(x) and math.isfinite(y)]
            if len(pairs) < 5:
                matrix[a][b] = None
                continue
            mx = sum(p[0] for p in pairs) / len(pairs)
            my = sum(p[1] for p in pairs) / len(pairs)
            cov = sum((x - mx) * (y - my) for x, y in pairs)
            vx = math.sqrt(sum((x - mx) ** 2 for x, _ in pairs))
            vy = math.sqrt(sum((y - my) ** 2 for _, y in pairs))
            matrix[a][b] = _r(cov / (vx * vy), 4) if vx > 0 and vy > 0 else None
    off_diag = [matrix[a][b] for i, a in enumerate(symbols) for b in symbols[i + 1:]
                if matrix[a].get(b) is not None]
    return {"symbols": list(symbols), "observations": max(0, len(common) - 1),
            "matrix": matrix,
            "avg_pairwise_correlation": _r(sum(off_diag) / len(off_diag), 4) if off_diag else None}


# ----------------------------------------------------------- selection/promotion
def classify_strategy_status(evidence: Mapping[str, Any], gates: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Transparent status decision with explicit reasons. PAPER_ELIGIBLE != live authorized."""
    g = {**DEFAULT_PROMOTION_GATES, **dict(gates or {})}
    reasons: list[str] = []
    trades = int(evidence.get("trades") or 0)
    obs = int(evidence.get("independent_observations") or trades)
    oos_trades = int(evidence.get("oos_trades") or 0)
    folds = int(evidence.get("folds") or 0)
    net_pos = evidence.get("net_positive")
    pf = float(evidence.get("profit_factor_net") or 0.0)
    exp = float(evidence.get("net_expectancy_usd") or 0.0)
    dd = float(evidence.get("max_drawdown_pct") or 0.0)
    dsr = evidence.get("dsr")
    pbo = evidence.get("pbo")
    oos_pos = evidence.get("oos_positive")
    oos_degradation = evidence.get("oos_degradation_pct")
    cost_pos = evidence.get("cost_sensitivity_positive")
    dq_ok = evidence.get("data_quality_ok", True)
    missing_data = bool(evidence.get("missing_required_data"))
    required_cov = float(evidence.get("required_feature_coverage") or 0.0)
    data_ok = bool(evidence.get("sufficient_data", True))
    min_cov = float(evidence.get("min_required_feature_coverage", 0.0))

    if missing_data or not data_ok or required_cov < min_cov:
        reasons.append("REQUIRED_FEATURES_OR_DATA_UNAVAILABLE")
    if trades < int(g["min_trades"]):
        reasons.append(f"TRADES_BELOW_MIN:{trades}<{g['min_trades']}")
    if obs < int(g["min_independent_observations"]):
        reasons.append(f"INDEPENDENT_OBSERVATIONS_BELOW_MIN:{obs}<{g['min_independent_observations']}")
    if folds < int(g["min_folds"]):
        reasons.append(f"WALK_FORWARD_FOLDS_BELOW_MIN:{folds}<{g['min_folds']}")
    if oos_trades < int(g["min_oos_trades"]):
        reasons.append(f"OOS_TRADES_BELOW_MIN:{oos_trades}<{g['min_oos_trades']}")

    # Data/evidence gate failed -> INSUFFICIENT_DATA
    if any(r.startswith(("REQUIRED_FEATURES", "TRADES_BELOW", "INDEPENDENT_OBS", "WALK_FORWARD_FOLDS", "OOS_TRADES")) for r in reasons):
        return {"status": "INSUFFICIENT_DATA", "reasons": sorted(set(reasons)), "gates": dict(g),
                "promotion_framework_version": PROMOTION_FRAMEWORK_VERSION,
                "paper_eligible": False, "live_authorized": "UNREACHABLE"}

    # Enough sample: test edge and robustness
    if net_pos is not True or exp <= float(g["min_expectancy_net_usd"]):
        reasons.append(f"NET_EXPECTANCY_NOT_POSITIVE:{exp}")
    if pf < float(g["min_profit_factor_net"]):
        reasons.append(f"PROFIT_FACTOR_NET_BELOW_MIN:{pf}<{g['min_profit_factor_net']}")
    if dd > float(g["max_drawdown_pct"]):
        reasons.append(f"MAX_DRAWDOWN_ABOVE_LIMIT:{dd}>{g['max_drawdown_pct']}")
    if g["require_cost_sensitivity_positive"] and cost_pos is not True:
        reasons.append("COST_SENSITIVITY_NOT_POSITIVE")
    if not dq_ok or evidence.get("data_quality_status") not in (None, "OK"):
        reasons.append("DATA_QUALITY_NOT_OK")

    if any(r.startswith(("NET_EXPECTANCY", "PROFIT_FACTOR_NET", "MAX_DRAWDOWN", "COST_SENSITIVITY")) for r in reasons):
        return {"status": "REJECTED_NO_EDGE", "reasons": sorted(set(reasons)), "gates": dict(g),
                "promotion_framework_version": PROMOTION_FRAMEWORK_VERSION,
                "paper_eligible": False, "live_authorized": "UNREACHABLE"}

    if g["require_oos_positive"] and oos_pos is not True:
        reasons.append("OOS_NOT_POSITIVE")
    if dsr is None:
        reasons.append("DEFLATED_SHARPE_UNAVAILABLE")
    elif float(dsr) < float(g["min_dsr"]):
        reasons.append(f"DEFLATED_SHARPE_BELOW_MIN:{dsr}<{g['min_dsr']}")
    if pbo is not None and float(pbo) > float(g["max_pbo"]):
        reasons.append(f"PBO_ABOVE_MAX:{pbo}>{g['max_pbo']}")
    if oos_degradation is not None and float(oos_degradation) > float(g["max_oos_degradation_pct"]):
        reasons.append(f"OOS_DEGRADATION_ABOVE_MAX:{oos_degradation}>{g['max_oos_degradation_pct']}")

    if any(r.startswith(("DEFLATED_SHARPE", "PBO", "OOS_DEGRADATION")) for r in reasons):
        return {"status": "OVERFIT_WARNING" if pbo is not None or dsr is not None else "VALIDATION_PENDING",
                "reasons": sorted(set(reasons)), "gates": dict(g),
                "promotion_framework_version": PROMOTION_FRAMEWORK_VERSION,
                "paper_eligible": False, "live_authorized": "UNREACHABLE"}
    if "OOS_NOT_POSITIVE" in reasons:
        return {"status": "OUT_OF_SAMPLE_REVIEW", "reasons": sorted(set(reasons)), "gates": dict(g),
                "promotion_framework_version": PROMOTION_FRAMEWORK_VERSION,
                "paper_eligible": False, "live_authorized": "UNREACHABLE"}
    if reasons:
        return {"status": "RESEARCH_ONLY", "reasons": sorted(set(reasons)), "gates": dict(g),
                "promotion_framework_version": PROMOTION_FRAMEWORK_VERSION,
                "paper_eligible": False, "live_authorized": "UNREACHABLE"}
    return {"status": "PAPER_ELIGIBLE", "reasons": ["ALL_EVIDENCE_GATES_PASSED"], "gates": dict(g),
            "promotion_framework_version": PROMOTION_FRAMEWORK_VERSION,
            "paper_eligible": True, "live_authorized": "UNREACHABLE",
            "note": "PAPER_ELIGIBLE is research eligibility only; no real-money authorization exists."}


def rank_strategies(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rank strategies with enough evidence; insufficient-data rows are listed, not ranked as winners."""
    eligible = [r for r in rows if r.get("status") not in ("INSUFFICIENT_DATA",) and (r.get("trades") or 0) > 0]
    eligible.sort(key=lambda r: (float(r.get("net_expectancy_usd") or -1e18), float(r.get("profit_factor_net") or 0)), reverse=True)
    ranks = {r.get("strategy_id"): i + 1 for i, r in enumerate(eligible)}
    out = []
    for r in rows:
        out.append({**r, "rank": ranks.get(r.get("strategy_id")),
                    "rank_note": "NOT_RANKED_INSUFFICIENT_DATA" if r.get("status") == "INSUFFICIENT_DATA" else None})
    return out
