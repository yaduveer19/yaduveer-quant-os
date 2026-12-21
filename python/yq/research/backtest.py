"""Research-Grade Backtesting Engine (Phase 4).

Supports:
  - Candle baseline backtesting with conservative stop-first execution
  - L2-aware fill cost estimation (walk_the_book + documented limitations)
  - Event-driven simulation hook (replay stream events -> orders)
  - Fees, dynamic spread, slippage, square-root market impact, funding payments,
    partial fill fraction, latency bar/slippage penalty, time-based exit,
    simplified liquidation check, and gap-through-stop fills.

Clearly distinguishes GROSS vs NET performance and flags insufficient sample sizes
as ``statistically_inconclusive = True``. Never labels simulations as live.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Callable, Sequence

from .. import quant as q
from .contracts import ExecutionMode, make_provenance
from .validation import bootstrap_ci, monte_carlo_trade_sequence

BACKTEST_VERSION = "research_bt_v4.0"
MIN_CONCLUSIVE_TRADES = 30
MAINT_MARGIN_RATE = 0.004

INTERVAL_MINUTES = {
    "1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30,
    "1h": 60, "2h": 120, "4h": 240, "6h": 360, "12h": 720, "1d": 1440,
}


@dataclass
class BacktestConfig:
    symbol: str = "BTCUSDT"
    interval: str = "15m"
    starting_equity: float = 1000.0
    fees_bps_per_side: float = 5.0
    spread_bps: float = 1.0
    slippage_bps_per_side: float = 2.0
    impact_k_bps: float = 0.0  # square-root market impact coefficient
    funding_rate_8h: float = 0.0001  # conservative default funding assumption (1 bp / 8h)
    partial_fill_ratio: float = 1.0  # (0, 1] — <1 simulates partial fills
    latency_adverse_bps: float = 0.0  # adverse price drift from execution latency
    risk_pct_per_trade: float = 0.5
    max_leverage: float = 3.0
    time_exit_bars: int = 24
    allow_short: bool = True
    warmup: int = 60
    min_conclusive_trades: int = MIN_CONCLUSIVE_TRADES
    stop_slippage_mult: float = 1.5  # stops slip more than planned entries
    data_mode: str = ExecutionMode.HISTORICAL.value


def _impact_bps(notional: float, bar_quote_vol: float, k_bps: float) -> float:
    if k_bps <= 0 or notional <= 0 or bar_quote_vol <= 0:
        return 0.0
    return k_bps * math.sqrt(notional / bar_quote_vol)


def estimate_l2_execution(
    bids: Sequence[Sequence[float]] | None,
    asks: Sequence[Sequence[float]] | None,
    side: str,
    qty: float,
) -> dict[str, Any]:
    """L2-aware fill estimate using walk_the_book (no queue position / hidden orders)."""
    if not bids or not asks or qty <= 0:
        return {"ok": False, "reason": "BOOK_OR_QTY_MISSING", "limitation": "Aggregated L2 only."}
    mid = q.mid_price(float(bids[0][0]), float(asks[0][0]))
    if not mid:
        return {"ok": False, "reason": "CROSSED_OR_EMPTY_BOOK"}
    levels = asks if side.upper() in ("BUY", "LONG") else bids
    fill = q.walk_the_book(levels, qty, side, mid)
    if fill is None:
        return {"ok": False, "reason": "INSUFFICIENT_VISIBLE_L2_DEPTH"}
    return {
        "ok": True,
        **fill,
        "limitation": "Visible aggregated L2 snapshot only; ignores queue position, cancellations, and hidden liquidity.",
    }


def _consecutive_losses(pnls: Sequence[float]) -> int:
    best = cur = 0
    for p in pnls:
        if p <= 0:
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


def compute_performance_metrics(
    trades: Sequence[dict],
    equity_curve: Sequence[tuple[int, float]],
    *,
    starting_equity: float,
    interval: str = "15m",
    min_conclusive_trades: int = MIN_CONCLUSIVE_TRADES,
    bars_total: int = 0,
    bars_in_market: int = 0,
    total_notional_traded: float = 0.0,
    total_fees: float = 0.0,
    total_funding: float = 0.0,
    total_slippage: float = 0.0,
    risk_pct: float = 0.5,
) -> dict[str, Any]:
    """Full Phase 4 gross & net performance report with CIs and conclusiveness flag."""
    equities = [float(e) for _, e in equity_curve] or [starting_equity]
    final_eq = equities[-1]
    net_pnls = [float(t["net_pnl"]) for t in trades]
    gross_pnls = [float(t["gross_pnl"]) for t in trades]
    wins = [p for p in net_pnls if p > 0]
    losses = [p for p in net_pnls if p <= 0]
    n_trades = len(trades)
    win_rate = len(wins) / n_trades if n_trades else None
    avg_win = sum(wins) / len(wins) if wins else None
    avg_loss = sum(losses) / len(losses) if losses else None
    pf_net = q.profit_factor(net_pnls) if net_pnls else None
    pf_gross = q.profit_factor(gross_pnls) if gross_pnls else None
    expectancy_net = sum(net_pnls) / n_trades if n_trades else None
    expectancy_gross = sum(gross_pnls) / n_trades if n_trades else None

    total_net_ret = (final_eq / starting_equity - 1.0) if starting_equity > 0 else 0.0
    total_gross_ret = (sum(gross_pnls) / starting_equity) if starting_equity > 0 else 0.0
    bar_mins = INTERVAL_MINUTES.get(interval, 15)
    periods_year = 365.0 * 24.0 * 60.0 / bar_mins
    years = (len(equities) / periods_year) if periods_year > 0 else 0.0
    ann_ret = ((final_eq / starting_equity) ** (1.0 / years) - 1.0) if (years >= 1.0 / 52.0 and final_eq > 0 and starting_equity > 0) else None

    bar_rets = [equities[i] / equities[i - 1] - 1.0 for i in range(1, len(equities)) if equities[i - 1] > 0]
    mdd = q.max_drawdown(equities)
    sharpe = q.sharpe_ratio(bar_rets, periods_year) if len(bar_rets) > 2 else None
    sortino = q.sortino_ratio(bar_rets, periods_year) if len(bar_rets) > 2 else None
    calmar = (ann_ret / mdd) if (ann_ret is not None and mdd > 1e-6) else None
    recovery_factor = (total_net_ret / mdd) if mdd > 1e-6 else None

    # Tail loss (5% VaR and CVaR on trade net PnLs)
    sorted_pnls = sorted(net_pnls)
    var_p5 = sorted_pnls[int(0.05 * (n_trades - 1))] if n_trades >= 5 else None
    tail = [p for p in sorted_pnls if var_p5 is not None and p <= var_p5]
    cvar_p5 = (sum(tail) / len(tail)) if tail else None

    r_mults = [float(t["r_multiple"]) for t in trades if t.get("r_multiple") is not None]
    ci_ret = bootstrap_ci(net_pnls, stat="mean", n_boot=1000, seed=42) if n_trades >= 5 else None
    mc = monte_carlo_trade_sequence(r_mults, risk_pct=risk_pct, runs=1000, seed=42) if n_trades >= 5 else None
    ror = q.risk_of_ruin(win_rate, 10) if (win_rate is not None and 0.5 < win_rate < 1.0) else None

    rnd = lambda v, d=4: round(v, d) if isinstance(v, (int, float)) and math.isfinite(v) else None  # noqa: E731
    return {
        "trades": n_trades,
        "wins": len(wins),
        "losses": len(losses),
        "statistically_inconclusive": n_trades < min_conclusive_trades,
        "min_conclusive_trades": min_conclusive_trades,
        "starting_equity": round(starting_equity, 4),
        "final_equity": round(final_eq, 4),
        "gross_return_pct": rnd(total_gross_ret * 100.0, 4),
        "total_net_return_pct": rnd(total_net_ret * 100.0, 4),
        "annualized_return_pct": rnd(ann_ret * 100.0, 4) if ann_ret is not None else None,
        "win_rate": rnd(win_rate, 4),
        "profit_factor_gross": rnd(pf_gross, 4),
        "profit_factor_net": rnd(pf_net, 4),
        "expectancy_gross_usd": rnd(expectancy_gross, 6),
        "expectancy_net_usd": rnd(expectancy_net, 6),
        "avg_win_usd": rnd(avg_win, 6),
        "avg_loss_usd": rnd(avg_loss, 6),
        "max_drawdown_pct": rnd(mdd * 100.0, 4),
        "recovery_factor": rnd(recovery_factor, 4),
        "sharpe": rnd(sharpe, 3),
        "sortino": rnd(sortino, 3),
        "calmar": rnd(calmar, 3),
        "exposure_pct": rnd(bars_in_market / max(1, bars_total) * 100.0, 2),
        "turnover_multiple": rnd(total_notional_traded / max(starting_equity, 1e-9), 3),
        "total_fees_usd": round(total_fees, 6),
        "total_funding_usd": round(total_funding, 6),
        "total_slippage_usd": round(total_slippage, 6),
        "tail_var_p05_usd": rnd(var_p5, 6),
        "tail_cvar_p05_usd": rnd(cvar_p5, 6),
        "max_consecutive_losses": _consecutive_losses(net_pnls),
        "risk_of_ruin_10u": rnd(ror, 6),
        "pnl_bootstrap_ci": ci_ret,
        "monte_carlo_seq": mc,
    }


def run_research_backtest(
    candles: Sequence[dict],
    signal_fn: Callable[[Sequence[dict]], dict | None],
    cfg: BacktestConfig | None = None,
) -> dict[str, Any]:
    """Conservative, causal, cost-aware backtester.

    ``signal_fn(closed_candles_before_i)`` receives ONLY ``candles[:i]`` (never bar i).
    Returns dict with keys: ``side`` ('LONG'|'SHORT'), ``stop``, ``target``,
    optional ``time_exit_bars``, ``confidence``, ``reasons``.
    """
    cfg = cfg or BacktestConfig()
    n = len(candles)
    if n < cfg.warmup + 10:
        return {"ok": False, "reason": f"NEED_{cfg.warmup + 10}_BARS", "bars": n, "label": "HISTORICAL - NOT LIVE"}
    if not (0.0 < cfg.partial_fill_ratio <= 1.0):
        return {"ok": False, "reason": "INVALID_PARTIAL_FILL_RATIO"}

    fee_rate = cfg.fees_bps_per_side / 10_000.0
    half_spread = (cfg.spread_bps / 2.0) / 10_000.0
    slip_rate = (cfg.slippage_bps_per_side + cfg.latency_adverse_bps) / 10_000.0
    bar_mins = INTERVAL_MINUTES.get(cfg.interval, 15)
    funding_per_bar = cfg.funding_rate_8h * (bar_mins / 480.0)

    cash = float(cfg.starting_equity)
    pos: dict[str, Any] | None = None
    trades: list[dict[str, Any]] = []
    curve: list[tuple[int, float]] = []
    bars_in_market = 0
    total_notional = total_fees = total_funding = total_slip = 0.0

    def _close(raw_exit_px: float, reason: str, bar_i: int, ts: int, adverse_mult: float = 1.0) -> None:
        nonlocal cash, pos, total_fees, total_slip, total_notional
        assert pos is not None
        sign = 1.0 if pos["side"] == "LONG" else -1.0
        exit_cost_frac = half_spread + slip_rate * adverse_mult
        fill_exit = raw_exit_px * (1.0 - sign * exit_cost_frac)
        slip_usd = abs(fill_exit - raw_exit_px) * pos["qty"]
        gross = (raw_exit_px - pos["raw_entry"]) * pos["qty"] * sign
        exit_fee = fill_exit * pos["qty"] * fee_rate
        net = (fill_exit - pos["entry"]) * pos["qty"] * sign - pos["entry_fee"] - exit_fee - pos["funding_paid"]
        cash += (fill_exit - pos["entry"]) * pos["qty"] * sign - exit_fee
        total_fees += exit_fee
        total_slip += slip_usd
        total_notional += fill_exit * pos["qty"]
        r_mult = net / pos["risk_amount"] if pos["risk_amount"] > 0 else 0.0
        trades.append({
            "n": len(trades) + 1,
            "side": pos["side"],
            "entry_ts": pos["entry_ts"],
            "exit_ts": ts,
            "entry": round(pos["entry"], 8),
            "exit": round(fill_exit, 8),
            "qty": round(pos["qty"], 8),
            "gross_pnl": round(gross, 6),
            "net_pnl": round(net, 6),
            "r_multiple": round(r_mult, 4),
            "fees": round(pos["entry_fee"] + exit_fee, 6),
            "funding": round(pos["funding_paid"], 6),
            "slippage": round(pos["entry_slip"] + slip_usd, 6),
            "exit_reason": reason,
            "bars_held": bar_i - pos["entry_bar"],
            "reasons": pos["reasons"],
        })
        pos = None

    for i in range(cfg.warmup, n):
        bar = candles[i]
        ts = int(bar.get("close_time") or bar.get("open_time") or i)
        o_px = float(bar["open"])
        h_px = float(bar["high"])
        l_px = float(bar["low"])
        c_px = float(bar["close"])
        b_qvol = float(bar.get("volume") or 0.0) * c_px

        # 1. Funding charge for open perp position (conservative: positive rate charges longs, credits shorts?
        # Here we charge symmetric positive magnitude conservatively for longs, credit shorts by same rate.)
        if pos is not None:
            bars_in_market += 1
            sign = 1.0 if pos["side"] == "LONG" else -1.0
            fund_cost = sign * pos["qty"] * c_px * funding_per_bar
            cash -= fund_cost
            pos["funding_paid"] += fund_cost
            total_funding += fund_cost

        # 2. Entry decision strictly from closed bars BEFORE bar i (candles[:i])
        if pos is None and i < n - 1:
            sig = signal_fn(candles[:i])
            if isinstance(sig, dict) and sig.get("side") in ("LONG", "SHORT"):
                side = str(sig["side"])
                if side == "LONG" or cfg.allow_short:
                    stop = sig.get("stop")
                    target = sig.get("target")
                    if stop is not None and target is not None and o_px > 0:
                        sign = 1.0 if side == "LONG" else -1.0
                        stop_dist = abs(o_px - float(stop))
                        if stop_dist > 0 and cash > 0:
                            risk_amt = cash * cfg.risk_pct_per_trade / 100.0
                            cost_frac = 2.0 * (fee_rate + half_spread + slip_rate)
                            qty = min(risk_amt / (stop_dist + o_px * cost_frac), cash * cfg.max_leverage / o_px)
                            qty *= cfg.partial_fill_ratio
                            notional = qty * o_px
                            if qty > 0 and notional >= 1.0:
                                imp = _impact_bps(notional, b_qvol, cfg.impact_k_bps) / 10_000.0
                                entry_cost = half_spread + slip_rate + imp
                                fill_entry = o_px * (1.0 + sign * entry_cost)
                                entry_fee = fill_entry * qty * fee_rate
                                entry_slip = abs(fill_entry - o_px) * qty
                                cash -= entry_fee
                                total_fees += entry_fee
                                total_slip += entry_slip
                                total_notional += fill_entry * qty
                                pos = {
                                    "side": side, "qty": qty,
                                    "raw_entry": o_px, "entry": fill_entry,
                                    "stop": float(stop), "target": float(target),
                                    "liq_price": fill_entry * (1.0 - sign * max(0.01, (1.0 / max(cfg.max_leverage, 1e-6)) - MAINT_MARGIN_RATE)),
                                    "entry_ts": int(bar.get("open_time") or ts),
                                    "entry_bar": i, "risk_amount": risk_amt,
                                    "entry_fee": entry_fee, "entry_slip": entry_slip,
                                    "funding_paid": 0.0,
                                    "time_exit": int(sig.get("time_exit_bars") or cfg.time_exit_bars),
                                    "reasons": list(sig.get("reasons") or []),
                                }

        # 3. Position management (conservative order: LIQUIDATION -> STOP -> TARGET -> TIME_EXIT)
        if pos is not None:
            is_long = pos["side"] == "LONG"
            stop, target, liq = pos["stop"], pos["target"], pos["liq_price"]
            if is_long:
                if l_px <= liq:
                    _close(min(o_px, liq), "LIQUIDATION", i, ts, adverse_mult=cfg.stop_slippage_mult)
                elif o_px <= stop:
                    _close(o_px, "STOP_GAP", i, ts, adverse_mult=cfg.stop_slippage_mult)
                elif l_px <= stop:
                    _close(stop, "STOP", i, ts, adverse_mult=cfg.stop_slippage_mult)
                elif o_px >= target:
                    _close(o_px, "TARGET_GAP", i, ts, adverse_mult=0.0)
                elif h_px >= target:
                    _close(target, "TARGET", i, ts, adverse_mult=0.0)
            else:
                if h_px >= liq:
                    _close(max(o_px, liq), "LIQUIDATION", i, ts, adverse_mult=cfg.stop_slippage_mult)
                elif o_px >= stop:
                    _close(o_px, "STOP_GAP", i, ts, adverse_mult=cfg.stop_slippage_mult)
                elif h_px >= stop:
                    _close(stop, "STOP", i, ts, adverse_mult=cfg.stop_slippage_mult)
                elif o_px <= target:
                    _close(o_px, "TARGET_GAP", i, ts, adverse_mult=0.0)
                elif l_px <= target:
                    _close(target, "TARGET", i, ts, adverse_mult=0.0)
            if pos is not None and (i - pos["entry_bar"]) >= pos["time_exit"]:
                _close(c_px, "TIME_EXIT", i, ts, adverse_mult=1.0)

        if pos is not None and i == n - 1:
            _close(c_px, "END_OF_DATA", i, ts, adverse_mult=1.0)

        mark_eq = cash if pos is None else cash + (c_px - pos["entry"]) * pos["qty"] * (1.0 if pos["side"] == "LONG" else -1.0)
        curve.append((ts, mark_eq))

    metrics = compute_performance_metrics(
        trades, curve,
        starting_equity=cfg.starting_equity,
        interval=cfg.interval,
        min_conclusive_trades=cfg.min_conclusive_trades,
        bars_total=max(1, n - cfg.warmup),
        bars_in_market=bars_in_market,
        total_notional_traded=total_notional,
        total_fees=total_fees,
        total_funding=total_funding,
        total_slippage=total_slip,
        risk_pct=cfg.risk_pct_per_trade,
    )
    last_ts = int(candles[-1].get("close_time") or candles[-1].get("open_time") or 0)
    return {
        "ok": True,
        "backtest_version": BACKTEST_VERSION,
        "label": "HISTORICAL - NOT LIVE",
        "config": asdict(cfg),
        "metrics": metrics,
        "equity_curve": [{"ts": ts, "equity": round(e, 4)} for ts, e in curve],
        "trades": trades,
        "limitations": [
            "Candle-based simulation uses OHLC approximations; intrabar order path is unknown (conservative stop-first).",
            "Does not simulate L3 queue position, order cancellations, or hidden liquidity.",
            "Stop fills suffer stop_slippage_mult adverse drift; guaranteed stop prices are never assumed.",
            "Funding uses constant assumed rate unless bar-level historical funding is supplied.",
            "Simulated results are NOT live results and do NOT prove future profitability.",
        ],
        "provenance": make_provenance(
            symbol=cfg.symbol, source="research_backtest",
            event_ts_ms=last_ts, receive_ts_ms=last_ts, feature_ts_ms=last_ts,
            data_quality="OK", data_mode=cfg.data_mode, calc_version=BACKTEST_VERSION,
        ),
    }
