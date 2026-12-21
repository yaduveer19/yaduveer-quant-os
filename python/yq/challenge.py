"""Challenge tracker and honest compounding math (Phase 16 logic, started in Phase 1).

Target: INR 1,000 -> USD 1,000,000 in 100 trades / 5 days. This is an aspirational
research objective, not a promise. Paper equity is simulated and never withdrawable.
"""
from __future__ import annotations

import math

from . import quant as q


def challenge_math(cfg: dict) -> dict:
    ch = cfg.get("challenge", {})
    start_inr = float(ch.get("start_inr", 1000.0))
    usd_inr = float(ch.get("usd_inr", 90.0))
    goal_usd = float(ch.get("goal_usd", 1_000_000.0))
    target_trades = int(ch.get("target_trades", 100))
    target_days = int(ch.get("target_days", 5))
    start_usd = start_inr / usd_inr
    multiple = q.challenge_multiple(start_usd, goal_usd)
    net_per_trade = q.required_growth_per_trade(multiple, target_trades)
    return {
        "start_inr": start_inr, "usd_inr": usd_inr, "start_usd": round(start_usd, 6),
        "goal_usd": goal_usd, "multiple_required": round(multiple, 2),
        "target_trades": target_trades, "target_days": target_days,
        "required_net_growth_per_trade": net_per_trade,
        "required_net_growth_per_trade_pct": round(net_per_trade * 100.0, 4) if net_per_trade else None,
        "gross_at_10bps_pct": round(q.gross_up(net_per_trade, 0.001) * 100.0, 4) if net_per_trade else None,
        "gross_at_20bps_pct": round(q.gross_up(net_per_trade, 0.002) * 100.0, 4) if net_per_trade else None,
        "trades_per_day_needed": round(target_trades / target_days, 1),
    }


def required_win_table(cfg: dict) -> list[dict]:
    """Required net average win per trade at fixed 2% average loss."""
    m = challenge_math(cfg)
    g_req = q.required_growth_per_trade(m["multiple_required"], m["target_trades"])
    rows = []
    for p in (0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95):
        need = ((1.0 + g_req) ** (1.0 / p)) * (1.0 / (1.0 - 0.02) ** ((1.0 - p) / p)) - 1.0
        rows.append({"win_rate": p, "avg_loss_pct": 2.0, "required_avg_win_pct": round(need * 100.0, 2)})
    return rows


def growth_table(cfg: dict) -> list[dict]:
    """Expected log-growth at 1% risk per trade and approximate trades to 90,000x."""
    m = challenge_math(cfg)
    target = m["multiple_required"]
    rows = []
    for p in (0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95):
        row = {"win_rate": p, "cells": []}
        for rr in (1, 2, 3, 4):
            r = q.trades_to_target(p, 0.01, float(rr), target)
            if r is None or r["trades_needed"] is None:
                row["cells"].append({"rr": rr, "growth_pct": None, "trades_needed": None})
            else:
                row["cells"].append({
                    "rr": rr,
                    "growth_pct": round(r["growth_per_trade"] * 100.0, 2),
                    "trades_needed": round(r["trades_needed"]),
                })
        rows.append(row)
    return rows


def monte_carlo_preview(cfg: dict) -> dict:
    m = challenge_math(cfg)
    # 75% win rate, average win 12.09%, average loss 2% (the Phase 0 illustration)
    ill = q.monte_carlo_challenge(0.75, 0.1209, 0.02, m["target_trades"], m["multiple_required"], 5000, 42)
    # conservative realistic scenario: 55% WR, RR 1.5, 1% risk over 100 trades
    real = q.monte_carlo_challenge(0.55, 0.015, 0.01, m["target_trades"], m["multiple_required"], 5000, 42)
    fmt = lambda d: {**d, "p_reach_target": round(d["p_reach_target"], 6), "p_ruin": round(d["p_ruin"], 6),  # noqa: E731
                     "median_final": round(d["median_final"], 4), "p05_final": round(d["p05_final"], 4),
                     "p95_final": round(d["p95_final"], 4), "mean_final": round(d["mean_final"], 4),
                     "max_final": round(d["max_final"], 4)}
    return {
        "illustrative_75wr": fmt(ill),
        "conservative_55wr_rr1_5_1pct": fmt(real),
        "note": "Fixed-seed simulations. Past-style assumptions do not predict future results.",
    }


def tracker(account: dict, cfg: dict, trades: list[dict] | None = None) -> dict:
    m = challenge_math(cfg)
    start = float(account.get("starting_equity") or m["start_usd"])
    eq = float(account.get("equity") or start)
    goal = m["goal_usd"]
    multiple_now = eq / start if start > 0 else 0.0
    remaining_trades = max(0, m["target_trades"] - int(account.get("closed_trades") or 0))
    need_per_trade = None
    if remaining_trades > 0 and eq > 0:
        need_per_trade = (goal / eq) ** (1.0 / remaining_trades) - 1.0
    log_progress = 0.0
    if eq >= goal:
        log_progress = 100.0
    elif eq > start > 0:
        log_progress = (math.log(eq / start) / math.log(goal / start)) * 100.0
    return {
        "mode": "PAPER - SIMULATED, NOT WITHDRAWABLE",
        "start_inr": m["start_inr"], "start_usd": m["start_usd"], "usd_inr": m["usd_inr"],
        "paper_equity_usd": round(eq, 6),
        "withdrawable_usd": 0.0,
        "goal_usd": goal,
        "multiple_now": round(multiple_now, 4),
        "multiple_required": m["multiple_required"],
        "goal_progress_pct_log_scale": round(min(100.0, max(0.0, log_progress)), 4),
        "trades_done": int(account.get("closed_trades") or 0),
        "target_trades": m["target_trades"],
        "trades_remaining": remaining_trades,
        "required_growth_per_remaining_trade_pct": round(need_per_trade * 100.0, 4) if need_per_trade is not None else None,
        "target_days": m["target_days"],
        "win_rate": account.get("win_rate"),
        "paper_pnl_usd": account.get("realized_pnl"),
        "paper_unrealized_usd": account.get("unrealized_pnl"),
        "note": ("The 100-trade target needs about 12.08% net account growth per trade, 100 times in a row. "
                 "No strategy here is shown to achieve that. Paper results are simulations."),
    }


def full_payload(cfg: dict, account: dict) -> dict:
    return {
        "math": challenge_math(cfg),
        "required_win_table": required_win_table(cfg),
        "growth_table": growth_table(cfg),
        "monte_carlo": monte_carlo_preview(cfg),
        "tracker": tracker(account, cfg),
        "honesty": ("This is a research tracker. INR 1,000 -> USD 1,000,000 in 5 days needs 90,000x growth. "
                    "That is extremely unlikely with normal risk settings. There is no guaranteed profit, "
                    "no 99.99% accuracy claim, and no martingale or leverage escalation."),
    }
