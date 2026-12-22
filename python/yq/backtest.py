"""Event-loop backtester on closed candles with next-bar-open execution.

Rules:
- Signals use only bars closed before the entry bar (no look-ahead).
- Entry at next bar open with adverse slippage; fees charged both sides.
- Intrabar exit: if both stop and target are touched in one bar, STOP is assumed first
  (conservative). Gaps through the stop fill at the open.
- Backtest results are never live results. No strategy parameters are fitted here.
"""
from __future__ import annotations

import copy
import math
from typing import Any

from . import quant as q
from .quant_agents import candle_features, council_decision, evaluate_strategies
from .core import now_ms

INTERVAL_MINUTES = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "2h": 120, "4h": 240, "6h": 360, "12h": 720, "1d": 1440}


def _empty_result(error: str) -> dict:
    return {"ok": False, "error": error, "run_at_ms": now_ms(), "label": "BACKTEST - NOT LIVE"}


def run_backtest(
    candles: list[dict],
    cfg: dict,
    *,
    symbol: str = "BTCUSDT",
    interval: str = "5m",
    fees_bps: float | None = None,
    slippage_bps: float | None = None,
    risk_pct: float | None = None,
    starting_equity: float = 1000.0,
    allow_short: bool = True,
    warmup: int = 60,
) -> dict:
    bt_cfg = cfg.get("backtest", {})
    fees_bps = float(bt_cfg.get("fees_bps", 5.0) if fees_bps is None else fees_bps)
    slippage_bps = float(bt_cfg.get("slippage_bps", 2.0) if slippage_bps is None else slippage_bps)
    risk_pct = float(bt_cfg.get("risk_per_trade_pct", 1.0) if risk_pct is None else risk_pct)
    if len(candles) < warmup + 20:
        return _empty_result(f"need at least {warmup + 20} candles, got {len(candles)}")
    local_cfg = copy.deepcopy(cfg)
    local_cfg.setdefault("risk", {})["taker_fee_bps"] = fees_bps
    local_cfg["risk"]["slippage_bps"] = slippage_bps
    min_notional = float(cfg.get("risk", {}).get("min_notional_usd", 1.0))
    max_lev = float(cfg.get("risk", {}).get("max_leverage", 3.0))
    lot = float(cfg.get("paper", {}).get("lot_step", 0.000001))
    fee_rate = fees_bps / 10_000.0
    slip_rate = slippage_bps / 10_000.0

    cash = starting_equity
    pos: dict | None = None
    trades: list[dict] = []
    curve: list[tuple[int, float]] = []
    n = len(candles)

    def equity_now(mark: float | None = None) -> float:
        if pos is None:
            return cash
        mk = mark if mark is not None else pos["mark"]
        sign = 1.0 if pos["side"] == "LONG" else -1.0
        return cash + (mk - pos["entry"]) * pos["qty"] * sign

    def close_pos(exit_px: float, raw_reason: str, bar_i: int, ts: int) -> None:
        nonlocal cash, pos
        sign = 1.0 if pos["side"] == "LONG" else -1.0
        gross = (exit_px - pos["entry"]) * pos["qty"] * sign
        exit_fee = exit_px * pos["qty"] * fee_rate
        net = gross - exit_fee
        cash += net
        fees_total = pos["entry_fee"] + exit_fee
        r_mult = net / pos["risk_amount"] if pos["risk_amount"] else 0.0
        trades.append({
            "n": len(trades) + 1, "symbol": symbol, "side": pos["side"],
            "entry_ts": pos["entry_ts"], "exit_ts": ts,
            "entry": round(pos["entry"], 8), "exit": round(exit_px, 8),
            "stop": round(pos["stop"], 8), "target": round(pos["target"], 8),
            "qty": round(pos["qty"], 8), "pnl": round(net, 6),
            "pnl_pct": round(net / (pos["entry"] * pos["qty"]) * 100.0, 4) if pos["entry"] * pos["qty"] else 0.0,
            "r_multiple": round(r_mult, 4), "fees": round(fees_total, 6),
            "exit_reason": raw_reason, "bars_held": bar_i - pos["entry_bar"],
            "confidence": pos["confidence"], "rationale_codes": pos["rationale_codes"],
        })
        pos = None

    for i in range(warmup, n):
        bar = candles[i]
        ts = bar.get("close_time", bar["open_time"])
        # ---- 1. signal on bars closed strictly before bar i (bars[:i])
        if pos is None and i < n - 1:
            feats = candle_features(candles[max(0, i - 128):i], local_cfg)
            if feats.get("ok"):
                proposals = evaluate_strategies(feats)
                dec = council_decision(feats, local_cfg, proposals, gate_dq=False)
                if dec["side"] in ("BUY", "SELL") and (allow_short or dec["side"] == "BUY"):
                    side = dec["side"]
                    sign = 1.0 if side == "BUY" else -1.0
                    entry = bar["open"] * (1.0 + sign * slip_rate)
                    stop_dist = dec.get("stop_distance")
                    target_dist = dec.get("target_distance")
                    if entry and stop_dist and target_dist and stop_dist > 0:
                        equity = cash
                        risk_amount = equity * risk_pct / 100.0
                        qty = risk_amount / stop_dist
                        qty = min(qty, equity * max_lev / entry)
                        if lot > 0:
                            qty = math.floor(qty / lot) * lot
                        notional = qty * entry
                        if qty > 0 and notional >= min_notional:
                            stop = entry - sign * stop_dist
                            target = entry + sign * target_dist
                            entry_fee = notional * fee_rate
                            cash -= entry_fee
                            pos = {
                                "side": "LONG" if side == "BUY" else "SHORT", "qty": qty,
                                "entry": entry, "stop": stop, "target": target,
                                "entry_ts": bar["open_time"], "entry_bar": i, "mark": entry,
                                "risk_amount": risk_amount, "entry_fee": entry_fee,
                                "confidence": dec["confidence"], "rationale_codes": dec["rationale_codes"],
                            }
        # ---- 2. manage position on bar i (entered now or earlier)
        if pos is not None:
            long = pos["side"] == "LONG"
            stop, target = pos["stop"], pos["target"]
            open_px, high, low = bar["open"], bar["high"], bar["low"]
            if long:
                if open_px <= stop:
                    close_pos(open_px * (1.0 - slip_rate), "STOP", i, ts)
                elif low <= stop:
                    close_pos(stop * (1.0 - slip_rate), "STOP", i, ts)
                elif open_px >= target:
                    close_pos(open_px, "TARGET", i, ts)
                elif high >= target:
                    close_pos(target, "TARGET", i, ts)
            else:
                if open_px >= stop:
                    close_pos(open_px * (1.0 + slip_rate), "STOP", i, ts)
                elif high >= stop:
                    close_pos(stop * (1.0 + slip_rate), "STOP", i, ts)
                elif open_px <= target:
                    close_pos(open_px, "TARGET", i, ts)
                elif low <= target:
                    close_pos(target, "TARGET", i, ts)
            if pos is not None:
                pos["mark"] = bar["close"]
        if i == n - 1 and pos is not None:
            close_pos(bar["close"] * (1.0 - slip_rate) if pos["side"] == "LONG" else bar["close"] * (1.0 + slip_rate), "END_OF_DATA", i, ts)
        curve.append((ts, equity_now(bar["close"])))

    return _summarize(trades, curve, candles, starting_equity, symbol, interval, fees_bps, slippage_bps,
                      risk_pct, allow_short, cfg)


def _summarize(trades, curve, candles, starting_equity, symbol, interval, fees_bps, slippage_bps,
               risk_pct, allow_short, cfg) -> dict:
    equities = [e for _, e in curve]
    final_eq = equities[-1] if equities else starting_equity
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gross_w = sum(t["pnl"] for t in wins)
    gross_l = -sum(t["pnl"] for t in losses)
    win_rate = len(wins) / len(trades) if trades else None
    pf = (gross_w / gross_l) if gross_l > 0 else (None if gross_w == 0 else 999.0)
    avg_r = sum(t["r_multiple"] for t in trades) / len(trades) if trades else None
    bar_mins = INTERVAL_MINUTES.get(interval, 5)
    periods_year = 365.0 * 24.0 * 60.0 / bar_mins
    bar_rets = []
    for j in range(1, len(equities)):
        if equities[j - 1] > 0:
            bar_rets.append(equities[j] / equities[j - 1] - 1.0)
    first_close = candles[0]["close"] if candles else None
    last_close = candles[-1]["close"] if candles else None
    buy_hold = ((last_close / first_close - 1.0) * 100.0) if first_close else None
    exits: dict[str, int] = {}
    for t in trades:
        exits[t["exit_reason"]] = exits.get(t["exit_reason"], 0) + 1
    eq_curve = _downsample(curve, 400)
    # Monte Carlo from observed trade R multiples resampled with replacement (bootstrap)
    mc = None
    if trades:
        r_mults = [t["r_multiple"] for t in trades]
        mc = _bootstrap_mc(r_mults, risk_pct, trades=100, target_multiple=90000.0,
                           runs=int(cfg.get("backtest", {}).get("monte_carlo_runs", 5000)))
    rnd = lambda v, n=4: round(v, n) if isinstance(v, (int, float)) and math.isfinite(v) else None  # noqa: E731
    return {
        "ok": True,
        "label": "BACKTEST - NOT LIVE",
        "run_at_ms": now_ms(),
        "symbol": symbol, "interval": interval,
        "bars": len(candles),
        "period_start_ms": candles[0]["open_time"] if candles else None,
        "period_end_ms": candles[-1].get("close_time") if candles else None,
        "starting_equity": starting_equity,
        "final_equity": round(final_eq, 4),
        "total_return_pct": round((final_eq / starting_equity - 1.0) * 100.0, 4),
        "buy_hold_return_pct": round(buy_hold, 4) if buy_hold is not None else None,
        "trades": len(trades),
        "wins": len(wins), "losses": len(losses),
        "win_rate": round(win_rate, 4) if win_rate is not None else None,
        "profit_factor": round(pf, 4) if pf not in (None, 999.0) else pf,
        "avg_r_multiple": round(avg_r, 4) if avg_r is not None else None,
        "expectancy_usd": round(sum(t["pnl"] for t in trades) / len(trades), 4) if trades else None,
        "total_fees_usd": round(sum(t["fees"] for t in trades), 4),
        "max_drawdown_pct": round(q.max_drawdown(equities) * 100.0, 4),
        "sharpe": rnd(q.sharpe_ratio(bar_rets, periods_year), 3) if len(bar_rets) > 2 else None,
        "sortino": rnd(q.sortino_ratio(bar_rets, periods_year), 3) if len(bar_rets) > 2 else None,
        "avg_bars_held": round(sum(t["bars_held"] for t in trades) / len(trades), 2) if trades else None,
        "long_trades": sum(1 for t in trades if t["side"] == "LONG"),
        "short_trades": sum(1 for t in trades if t["side"] == "SHORT"),
        "exit_breakdown": exits,
        "costs": {"fees_bps_per_side": fees_bps, "slippage_bps_per_side": slippage_bps,
                  "risk_pct_per_trade": risk_pct, "allow_short": allow_short},
        "equity_curve": [{"ts": ts, "equity": round(e, 4)} for ts, e in eq_curve],
        "trades_list": trades[-200:],
        "monte_carlo": mc,
        "walk_forward": walk_forward(candles, cfg, symbol=symbol, interval=interval, fees_bps=fees_bps,
                                     slippage_bps=slippage_bps, risk_pct=risk_pct,
                                     starting_equity=starting_equity, allow_short=allow_short),
        "disclaimer": ("Historical simulation with assumed fees/slippage and conservative stop-first exits. "
                       "It uses price-based agents only (no book/funding data in candles). "
                       "It is not a prediction and not a live result."),
    }


def _downsample(curve: list[tuple[int, float]], max_points: int) -> list[tuple[int, float]]:
    if len(curve) <= max_points:
        return curve
    step = len(curve) / max_points
    out = [curve[int(i * step)] for i in range(max_points)]
    if out[-1] != curve[-1]:
        out.append(curve[-1])
    return out


def walk_forward(candles: list[dict], cfg: dict, *, segments: int = 4, **kwargs) -> list[dict]:
    """Split the history into sequential out-of-sample segments (no fitted parameters)."""
    n = len(candles)
    seg_len = n // segments
    if seg_len < 80:
        return []
    out = []
    for k in range(segments):
        seg = candles[k * seg_len: (k + 1) * seg_len if k < segments - 1 else n]
        r = run_backtest(seg, cfg, **kwargs)
        out.append({
            "fold": k + 1,
            "start_ms": seg[0]["open_time"], "end_ms": seg[-1].get("close_time"),
            "trades": r.get("trades"), "return_pct": r.get("total_return_pct"),
            "win_rate": r.get("win_rate"), "max_drawdown_pct": r.get("max_drawdown_pct"),
            "profit_factor": r.get("profit_factor"), "ok": r.get("ok"),
            "error": r.get("error"),
        })
    return out


def _bootstrap_mc(r_mults: list[float], risk_pct: float, trades: int, target_multiple: float,
                  runs: int = 5000, seed: int = 42) -> dict:
    """Bootstrap Monte Carlo over observed trade R multiples. Deterministic seed."""
    import random
    rng = random.Random(seed)
    finals: list[float] = []
    hits = 0
    ruins = 0
    for _ in range(runs):
        eq = 1.0
        for _t in range(trades):
            r = r_mults[rng.randrange(len(r_mults))] if r_mults else 0.0
            eq *= max(1e-6, 1.0 + (r * risk_pct / 100.0))
            if eq < 0.01:
                break
        finals.append(eq)
        if eq >= target_multiple:
            hits += 1
        if eq < 0.01:
            ruins += 1
    finals.sort()
    pct = lambda p: finals[min(len(finals) - 1, max(0, int(p * (len(finals) - 1))))]  # noqa: E731
    return {
        "method": "bootstrap of observed backtest R multiples", "runs": runs, "trades": trades,
        "p_reach_target": round(hits / runs, 6), "p_ruin": round(ruins / runs, 6),
        "median_final": round(pct(0.5), 4), "p05_final": round(pct(0.05), 4),
        "p95_final": round(pct(0.95), 4), "max_final": round(finals[-1], 4),
        "note": "Resampling past trades does not predict the future.",
    }
