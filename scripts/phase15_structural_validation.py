#!/usr/bin/env python
"""Phase 15 structural validation runner."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

from yq import paths  # noqa: E402
from yq.data.binance_vision import VISION_ROOT, load_vision_bars  # noqa: E402
from yq.research.orderflow_backtest import (  # noqa: E402
    OrderFlowExecutionConfig,
    block_bootstrap_ci,
    deflated_sharpe_ratio,
    make_walk_forward_folds,
    multiple_testing_correction,
    orderflow_cost_sensitivity,
    permutation_test_mean,
    simulate_orderflow_signals,
)
from yq.research.structural_edge_lab import (  # noqa: E402
    STRATEGY_IDS,
    generate_all_signals,
    generate_signals_cs_relative_strength_rebal,
)
from yq.research.vision_redesign import (  # noqa: E402
    build_v2_config,
    resample_orderflow_bars,
    split_holdout,
    summarize_trade_pnls,
)
from yq.research.vision_resampler import resample_orderflow_bars as _resample  # noqa: E402

PHASE = "phase15"


def _fmt_tf(tm):
    return "4h" if int(tm) == 240 else f"{int(tm)}m" if int(tm) < 60 else "1h"


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def _load_data(sym, root):
    bars_1h = load_vision_bars(sym, "klines_1h", root=root)
    premium_1h = load_vision_bars(sym, "premium_index_1h", root=root)
    funding = load_vision_bars(sym, "funding", root=root)
    if not funding:
        from pathlib import Path as P
        fpath = root / "funding_1h" / sym / "latest.parquet"
        if fpath.exists():
            import pyarrow.parquet as pq
            funding = pq.read_table(str(fpath)).to_pylist()
    return bars_1h, premium_1h, funding


def _funding_rate_avg(funding):
    if not funding:
        return 0.0001
    rates = [float(r.get("funding_rate") or r.get("last_funding_rate") or 0.0) for r in funding]
    return _mean(rates) if rates else 0.0001


def run_validation(symbols, vision_root, timeframes=(60, 240), holdout_frac=0.30,
                   n_folds=5, purge=6, embargo=6, warmup=50, starting_equity=1000.0,
                   bootstrap_n=1000, seed=42):
    root = Path(vision_root)
    syms = [s.upper() for s in symbols]
    # Load all data
    data = {}
    for sym in syms:
        b1, p1, f = _load_data(sym, root)
        data[sym] = {"bars_1h": b1, "premium_1h": p1, "funding": f}

    # Timeframe mapping: 60=1h, 240=4h
    tf_minutes = {60: 60, 240: 240}
    # For 4h, resample 1h bars
    bars_by_sym_tf = {}
    for sym in syms:
        bars_1h = data[sym]["bars_1h"]
        bars_by_sym_tf[(sym, 60)] = bars_1h
        # Resample 1h -> 4h
        bars_4h = resample_orderflow_bars(bars_1h, 240, symbol=sym)
        bars_by_sym_tf[(sym, 240)] = bars_4h

    EXEC_MODES = ("taker", "maker_strict")
    COST_GRID = [
        {"label": "0.5x", "maker_fee_bps": 1.0, "taker_fee_bps": 2.5, "spread_bps": 0.5, "slippage_bps_per_side": 1.0},
        {"label": "1.0x", "maker_fee_bps": 2.0, "taker_fee_bps": 5.0, "spread_bps": 1.0, "slippage_bps_per_side": 2.0},
        {"label": "1.5x", "maker_fee_bps": 3.0, "taker_fee_bps": 7.5, "spread_bps": 1.5, "slippage_bps_per_side": 3.0},
        {"label": "2.0x", "maker_fee_bps": 4.0, "taker_fee_bps": 10.0, "spread_bps": 2.0, "slippage_bps_per_side": 4.0},
    ]

    agg = {}
    for tm in timeframes:
        for exec_name in EXEC_MODES:
            for sid in STRATEGY_IDS:
                agg[(tm, exec_name, sid)] = {
                    "wf_pnls": [], "hold_pnls": [], "per_symbol": {},
                    "wf_cost_maps": [], "hold_cost_maps": [],
                    "candidate_signals": 0, "status_counts": {},
                    "wf_fold_returns": [], "limit_signals": 0, "limit_fills": 0,
                }

    per_symbol_summary = {}
    baseline_accum = {}
    dataset_summary = {}

    for sym in syms:
        per_symbol_summary[sym] = {}
        for tm in timeframes:
            tf_label = _fmt_tf(tm)
            bars_tf = bars_by_sym_tf[(sym, tm)]
            if len(bars_tf) < warmup + 50:
                per_symbol_summary[sym][tf_label] = {"status": "INSUFFICIENT_DATA", "bars": len(bars_tf)}
                continue
            sp = split_holdout(bars_tf, holdout_frac)
            wf_bars = sp["walkforward_bars"]
            hold_bars = sp["holdout_bars"]
            split_idx = int(sp["split_idx"])
            ts_wf = [int(b["open_time"]) for b in wf_bars]
            folds_info = make_walk_forward_folds(
                len(wf_bars), ts_wf, n_folds=n_folds,
                min_train_obs=max(warmup, len(wf_bars) // 4),
                purge=purge, embargo=embargo, expanding=True,
            )
            folds = folds_info.get("folds") or []

            # Generate signals for this symbol
            bars_1h = data[sym]["bars_1h"]
            premium_1h = data[sym]["premium_1h"]
            funding = data[sym]["funding"]
            avg_fr = _funding_rate_avg(funding)

            # For 1h strategies, use 1h bars; for 4h, use 4h bars
            if tm == 60:
                strat_bars = bars_tf
                strat_premium = premium_1h
            else:
                # Resample premium to 4h too
                strat_bars = bars_tf
                strat_premium = resample_orderflow_bars(premium_1h, 240, symbol=sym) if premium_1h else []

            # Multi-symbol data for CS strategy
            bars_by_sym_tf_all = {s: bars_by_sym_tf[(s, tm)] for s in syms if (s, tm) in bars_by_sym_tf}

            sigs_by_strat = generate_all_signals(
                strat_bars, bars_4h=None, premium_1h=strat_premium,
                funding_rates=funding, bars_by_symbol_1h=bars_by_sym_tf_all,
            )
            # Tag signals with bar_idx
            ts_to_idx = {}
            for bi, bar in enumerate(bars_tf):
                ts_to_idx[int(bar.get("close_time") or bar.get("open_time") or 0)] = bi
            for sid in STRATEGY_IDS:
                for s in sigs_by_strat.get(sid, []):
                    s_ts = int(s.get("ts_ms") or 0)
                    # Find nearest bar index
                    if s_ts in ts_to_idx:
                        s["bar_idx"] = ts_to_idx[s_ts]
                    else:
                        # Find closest
                        best = None
                        for bi, bar in enumerate(bars_tf):
                            bt = int(bar.get("close_time") or bar.get("open_time") or 0)
                            if bt >= s_ts:
                                best = bi
                                break
                        s["bar_idx"] = best if best is not None else len(bars_tf) - 1

            # Baselines on holdout
            from yq.research.orderflow_backtest import run_baseline_backtest
            sym_baselines = {}
            for bname in ("buy_and_hold", "flat", "momentum", "mean_reversion", "random_entry"):
                res = run_baseline_backtest(bname, hold_bars, symbol=sym, interval=_fmt_tf(tm), starting_equity=starting_equity)
                m = res.get("metrics") or {}
                net_ret = m.get("total_net_return_pct")
                if net_ret is None:
                    net_ret = m.get("net_return_pct")
                sym_baselines[bname] = {
                    "trades": len(res.get("trades") or []),
                    "net_return_pct": net_ret,
                    "max_drawdown_pct": m.get("max_drawdown_pct"),
                }
            baseline_accum.setdefault(_fmt_tf(tm), {}).setdefault(sym, {}).update(sym_baselines)
            agg_b = baseline_accum.setdefault(_fmt_tf(tm), {}).setdefault("_agg", {})
            for bname, br in sym_baselines.items():
                acc = agg_b.setdefault(bname, {"trades": [], "net_return_pct": [], "max_drawdown_pct": []})
                acc["trades"].append(int(br.get("trades") or 0))
                if br.get("net_return_pct") is not None:
                    acc["net_return_pct"].append(float(br["net_return_pct"]))
                if br.get("max_drawdown_pct") is not None:
                    acc["max_drawdown_pct"].append(float(br["max_drawdown_pct"]))

            per_symbol_summary[sym][tf_label] = {
                "status": "EVALUATED", "bars": len(bars_tf),
                "walkforward_bars": len(wf_bars), "holdout_bars": len(hold_bars),
                "split_idx": split_idx, "folds": len(folds),
                "candidate_signals": sum(len(v) for v in sigs_by_strat.values()),
            }

            dataset_summary.setdefault(sym, {})[f"bars_{tf_label}"] = len(bars_tf)

            for sid in STRATEGY_IDS:
                sigs = sigs_by_strat.get(sid) or []
                for exec_name in EXEC_MODES:
                    key = (tm, exec_name, sid)
                    bucket = agg[key]
                    bucket["candidate_signals"] += len(sigs)

                    if exec_name == "taker":
                        cfg = OrderFlowExecutionConfig(
                            symbol=sym, starting_equity=starting_equity,
                            interval_minutes=tm, entry_order_type="market",
                            funding_rate_8h=avg_fr,
                            label=f"PHASE15_{tf_label}_taker",
                        )
                    else:
                        cfg = OrderFlowExecutionConfig(
                            symbol=sym, starting_equity=starting_equity,
                            interval_minutes=tm, entry_order_type="limit",
                            entry_fill_rule="strict_penetration",
                            maker_penetration_bps=2.0,
                            maker_adverse_selection_bps=1.5,
                            funding_rate_8h=avg_fr,
                            label=f"PHASE15_{tf_label}_maker_strict",
                        )

                    # Walk-forward folds
                    sym_wf_trades = 0
                    fold_ranges = [(int(f["test_start_idx"]), int(f["test_end_idx"])) for f in folds]
                    for f in folds:
                        a, b = int(f["test_start_idx"]), int(f["test_end_idx"])
                        fold_bars = wf_bars[a:b + 1]
                        fold_sigs = [s for s in sigs if a <= int(s.get("bar_idx", -1)) <= b]
                        bt = simulate_orderflow_signals(fold_sigs, fold_bars, cfg)
                        for t in (bt.get("trades") or []):
                            bucket["wf_pnls"].append((int(t.get("exit_ts") or 0), float(t.get("net_pnl") or 0.0)))
                        sym_wf_trades += len(bt.get("trades") or [])
                        mf = bt.get("metrics") or {}
                        fr_ret = mf.get("total_net_return_pct")
                        if fr_ret is None:
                            fr_ret = mf.get("net_return_pct")
                        bucket["wf_fold_returns"].append(round(float(fr_ret or 0.0), 4))

                    if folds:
                        first_oos = int(folds[0]["test_start_idx"])
                        oos_bars = wf_bars[first_oos:]
                        oos_sigs = [s for s in sigs if int(s.get("bar_idx", -1)) >= first_oos]
                        cs_wf = orderflow_cost_sensitivity(oos_sigs, oos_bars, base_cfg=cfg, cost_grid=COST_GRID)
                        bucket["wf_cost_maps"].append(_compact_cost_map(cs_wf, COST_GRID))

                    # Holdout
                    hold_sigs = [s for s in sigs if int(s.get("bar_idx", -1)) >= split_idx]
                    bt_h = simulate_orderflow_signals(hold_sigs, hold_bars, cfg)
                    for t in (bt_h.get("trades") or []):
                        bucket["hold_pnls"].append((int(t.get("exit_ts") or 0), float(t.get("net_pnl") or 0.0)))
                    cs_h = orderflow_cost_sensitivity(hold_sigs, hold_bars, base_cfg=cfg, cost_grid=COST_GRID)
                    hold_cost_map = _compact_cost_map(cs_h, COST_GRID)
                    bucket["hold_cost_maps"].append(hold_cost_map)
                    bucket["limit_signals"] += int(bt_h.get("limit_signals") or 0)
                    bucket["limit_fills"] += int(bt_h.get("limit_fills") or 0)

                    mh = bt_h.get("metrics") or {}
                    hold_net_ret = mh.get("total_net_return_pct")
                    if hold_net_ret is None:
                        hold_net_ret = mh.get("net_return_pct")

                    bucket["per_symbol"][sym] = {
                        "wf_trades": sym_wf_trades,
                        "holdout_signals": len(hold_sigs),
                        "holdout_trades": len(bt_h.get("trades") or []),
                        "holdout_net_pnl_usd": round(sum(float(t.get("net_pnl") or 0.0) for t in (bt_h.get("trades") or [])), 4),
                        "holdout_net_return_pct": hold_net_ret,
                        "holdout_cost_grid": hold_cost_map,
                        "fill_rate_pct": bt_h.get("fill_rate_pct"),
                    }

    # Finalize baselines
    baselines_out = {}
    for tf in timeframes:
        tf_label = _fmt_tf(tf)
        agg_b = baseline_accum.get(tf_label, {}).get("_agg", {})
        fin = {}
        for bname, acc in agg_b.items():
            fin[bname] = {
                "trades_total": int(sum(acc["trades"])),
                "net_return_pct_avg": round(_mean(acc["net_return_pct"]), 4) if acc["net_return_pct"] else None,
                "max_drawdown_pct_avg": round(_mean(acc["max_drawdown_pct"]), 4) if acc["max_drawdown_pct"] else None,
                "symbols_with_data": len(acc["net_return_pct"]),
            }
        baselines_out[tf_label] = fin

    # Build leaderboard
    leaderboard = []
    p_values = []
    for tm in timeframes:
        tf_label = _fmt_tf(tm)
        for exec_name in EXEC_MODES:
            exec_label = "taker" if exec_name == "taker" else "maker_strict"
            for sid in STRATEGY_IDS:
                bucket = agg[(tm, exec_name, sid)]
                wf_sum = summarize_trade_pnls(bucket["wf_pnls"], starting_equity=starting_equity)
                hold_sum = summarize_trade_pnls(bucket["hold_pnls"], starting_equity=starting_equity)
                wf_cost = _mean_cost_grid(bucket["wf_cost_maps"], COST_GRID)
                hold_cost = _mean_cost_grid(bucket["hold_cost_maps"], COST_GRID)
                wf_base_ret = (wf_cost.get("1.0x") or {}).get("avg_net_return_pct")
                hold_base_ret = (hold_cost.get("1.0x") or {}).get("avg_net_return_pct")

                wf_trades = int(wf_sum.get("trades") or 0)
                hold_trades = int(hold_sum.get("trades") or 0)

                sym_pos = sum(1 for ps in (bucket["per_symbol"] or {}).values() if (ps.get("holdout_net_return_pct") or 0) > 0)

                wf_vals = [p for _, p in bucket["wf_pnls"]]
                hold_vals = [p for _, p in bucket["hold_pnls"]]
                wf_ci = block_bootstrap_ci(wf_vals, n_boot=bootstrap_n, seed=seed) if len(wf_vals) >= 5 else {"ok": False, "reason": "INSUFFICIENT_SAMPLES", "n": len(wf_vals)}
                hold_ci = block_bootstrap_ci(hold_vals, n_boot=bootstrap_n, seed=seed) if len(hold_vals) >= 5 else {"ok": False, "reason": "INSUFFICIENT_SAMPLES", "n": len(hold_vals)}

                dsr = None
                if len(hold_vals) >= 5:
                    mu = _mean(hold_vals)
                    sd = (sum((x - mu) ** 2 for x in hold_vals) / (len(hold_vals) - 1)) ** 0.5 if len(hold_vals) > 1 else 0.0
                    sr = (mu / sd) if sd > 0 else 0.0
                    dsr = deflated_sharpe_ratio(sr, len(STRATEGY_IDS) * len(timeframes) * len(EXEC_MODES), len(hold_vals))

                perm = permutation_test_mean(hold_vals, n_perm=bootstrap_n, seed=seed) if len(hold_vals) >= 5 else {"ok": False, "p_value_one_sided": 1.0}
                p_values.append(float(perm.get("p_value_one_sided", 1.0)))

                ls = bucket.get("limit_signals", 0)
                lf = bucket.get("limit_fills", 0)
                fill_rate = round(lf / ls * 100.0, 2) if ls > 0 else None

                bh_base = (baselines_out.get(tf_label, {}).get("buy_and_hold") or {}).get("net_return_pct_avg")
                rand_base = (baselines_out.get(tf_label, {}).get("random_entry") or {}).get("net_return_pct_avg")

                wf_pf = wf_sum.get("profit_factor")
                hold_pf = hold_sum.get("profit_factor")
                wf_pf_ok = (wf_pf is not None and float(wf_pf) >= 1.05) or bool(wf_sum.get("profit_factor_is_infinite"))
                hold_pf_ok = (hold_pf is not None and float(hold_pf) >= 1.15) or bool(hold_sum.get("profit_factor_is_infinite"))

                eligible = (
                    wf_base_ret is not None and float(wf_base_ret) > 0 and
                    hold_base_ret is not None and float(hold_base_ret) > 0 and
                    (wf_trades + hold_trades) >= 60 and hold_trades >= 20 and
                    wf_pf_ok and hold_pf_ok and
                    sym_pos >= 4 and
                    (bh_base is None or float(hold_base_ret) > float(bh_base)) and
                    (rand_base is None or float(hold_base_ret) > float(rand_base))
                )

                row = {
                    "timeframe": tf_label,
                    "timeframe_minutes": tm,
                    "execution": exec_label,
                    "strategy_id": sid,
                    "candidate_signals": bucket["candidate_signals"],
                    "status_counts": bucket["status_counts"],
                    "wf": wf_sum,
                    "holdout": hold_sum,
                    "wf_trades": wf_trades,
                    "holdout_trades": hold_trades,
                    "wf_profit_factor": wf_pf,
                    "holdout_profit_factor": hold_pf,
                    "wf_net_return_pct": wf_base_ret,
                    "holdout_net_return_pct": hold_base_ret,
                    "max_drawdown_pct_wf": wf_sum.get("max_drawdown_pct"),
                    "max_drawdown_pct_holdout": hold_sum.get("max_drawdown_pct"),
                    "win_rate_wf_pct": wf_sum.get("win_rate_pct"),
                    "win_rate_holdout_pct": hold_sum.get("win_rate_pct"),
                    "wf_expectancy_net_usd": wf_sum.get("expectancy_net_usd"),
                    "holdout_expectancy_net_usd": hold_sum.get("expectancy_net_usd"),
                    "cost_grid_wf_avg": wf_cost,
                    "cost_grid_holdout_avg": hold_cost,
                    "cost_base_wf_avg_return_pct": wf_base_ret,
                    "cost_base_holdout_avg_return_pct": hold_base_ret,
                    "cost_stress_holdout_avg_return_pct": (hold_cost.get("2.0x") or {}).get("avg_net_return_pct"),
                    "wf_bootstrap_ci": wf_ci,
                    "holdout_bootstrap_ci": hold_ci,
                    "dsr": dsr,
                    "permutation_p_value": perm.get("p_value_one_sided"),
                    "symbols_positive_of_6": sym_pos,
                    "fill_rate_pct": fill_rate,
                    "per_symbol": bucket["per_symbol"],
                    "wf_fold_returns_pct": bucket["wf_fold_returns"],
                    "paper_eligible": bool(eligible),
                }
                leaderboard.append(row)
                p_values.append(float(perm.get("p_value_one_sided", 1.0)))

    mt = multiple_testing_correction(p_values, alpha=0.05)
    adj = mt.get("adjusted_p_values") or mt.get("p_values_adjusted") or []
    if isinstance(adj, list) and len(adj) == len(leaderboard):
        for i, r in enumerate(leaderboard):
            r["adjusted_p_value"] = adj[i]
    else:
        for r in leaderboard:
            r["adjusted_p_value"] = None

    leaderboard.sort(key=lambda r: (
        1 if r.get("paper_eligible") else 0,
        float(r.get("holdout_expectancy_net_usd") or -1e9),
    ), reverse=True)

    eligible_rows = [r for r in leaderboard if r.get("paper_eligible")]
    verdict = "PAPER_ELIGIBLE" if eligible_rows else "NO_PAPER_ELIGIBLE_STRATEGY"

    result = {
        "phase": PHASE,
        "engine_version": "phase15_structural_validation_v1",
        "generated_at_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "live_authorized": "UNREACHABLE",
        "research_only": True,
        "order_execution": False,
        "data_mode": "HISTORICAL_BINANCE_VISION",
        "symbols": syms,
        "protocol": {
            "timeframes": [_fmt_tf(t) for t in timeframes],
            "split": f"chronological: first {round((1.0 - holdout_frac) * 100)}% walk-forward, final {round(holdout_frac * 100)}% untouched holdout",
            "holdout_frac_requested": holdout_frac,
            "walk_forward": {"n_folds": n_folds, "purge_bars": purge, "embargo_bars": embargo, "expanding": True},
            "warmup_bars": warmup,
            "execution_models": ["taker", "maker_strict"],
            "cost_grid": COST_GRID,
            "bootstrap_n": bootstrap_n,
            "maker_strict": {"penetration_bps": 2.0, "adverse_selection_bps": 1.5},
        },
        "dataset": {"vision_root": str(root), "per_symbol": dataset_summary},
        "per_symbol": per_symbol_summary,
        "baselines_holdout": baselines_out,
        "leaderboard": leaderboard,
        "eligible_rows": eligible_rows,
        "summary": {
            "total_rows": len(leaderboard),
            "eligible_count": len(eligible_rows),
            "verdict": verdict,
            "live_authorized": "UNREACHABLE",
        },
    }
    return result


def _compact_cost_map(cs, grid):
    out = {}
    for row in cs.get("rows", []):
        lbl = str(row.get("label") or "")
        if not lbl:
            continue
        out[lbl] = {
            "trades": int(row.get("trades") or 0),
            "net_return_pct": row.get("net_return_pct"),
            "profit_factor_net": row.get("profit_factor_net"),
            "expectancy_net_usd": row.get("expectancy_net_usd"),
            "max_drawdown_pct": row.get("max_drawdown_pct"),
        }
    return out


def _mean_cost_grid(cost_maps, grid):
    labels = [str(g["label"]) for g in grid]
    out = {}
    for lbl in labels:
        vals = []
        for m in cost_maps:
            row = m.get(lbl)
            if row and int(row.get("trades") or 0) > 0 and row.get("net_return_pct") is not None:
                vals.append(float(row["net_return_pct"]))
        out[lbl] = {
            "symbols_with_trades": len(vals),
            "avg_net_return_pct": round(_mean(vals), 4) if vals else None,
        }
    return out


def render_markdown(result):
    s = result.get("summary") or {}
    lines = [
        "# Phase 15 — 180-Day Structural Edge Validation",
        "",
        f"Generated: `{result.get('generated_at_utc')}`",
        f"Safety: `LIVE_AUTHORIZED = {result.get('live_authorized')}`",
        "",
        f"Verdict: **{s.get('verdict')}**",
        "",
        "| TF | Exec | Strategy | WF Trades | WF PF | Holdout Trades | Holdout PF | Holdout Net % | CI Low | CI High | Syms+/6 | Paper Eligible |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for r in result.get("leaderboard") or []:
        ci = r.get("holdout_bootstrap_ci") or {}
        lines.append(
            f"| {r['timeframe']} | {r['execution']} | `{r['strategy_id']}` | "
            f"{r.get('wf_trades', 0)} | {r.get('wf_profit_factor')} | "
            f"{r.get('holdout_trades', 0)} | {r.get('holdout_profit_factor')} | "
            f"{r.get('holdout_net_return_pct')} | {ci.get('ci_low')} | {ci.get('ci_high')} | "
            f"{r.get('symbols_positive_of_6')}/6 | {r.get('paper_eligible')} |"
        )
    lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="+", default=None)
    ap.add_argument("--timeframes", default="1h,4h")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--purge", type=int, default=6)
    ap.add_argument("--embargo", type=int, default=6)
    ap.add_argument("--holdout-frac", type=float, default=0.30)
    ap.add_argument("--vision-root", default=str(VISION_ROOT))
    ap.add_argument("--out-dir", default=str(paths.REPORTS_ROOT / "phase15"))
    args = ap.parse_args()

    from yq import paths as _paths
    symbols = [s.upper() for s in (args.symbols or _paths.resolve_symbols())]
    tf_map = {"1h": 60, "4h": 240}
    timeframes = []
    for tok in args.timeframes.split(","):
        key = tok.strip().lower()
        if key not in tf_map:
            raise SystemExit(f"Unsupported timeframe '{tok}'")
        timeframes.append(tf_map[key])

    t0 = time.monotonic()
    result = run_validation(
        symbols, Path(args.vision_root), timeframes=tuple(timeframes),
        holdout_frac=args.holdout_frac, n_folds=args.folds,
        purge=args.purge, embargo=args.embargo,
    )
    elapsed = round(time.monotonic() - t0, 2)
    result["elapsed_seconds"] = elapsed

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(out_dir / "STRATEGY_VALIDATION_180D.json", result)
    md = render_markdown(result)
    _atomic_write_json_text = None
    (out_dir / "STRATEGY_VALIDATION_180D.md").write_text(md, encoding="utf-8")
    (out_dir / "PHASE15_STATUS.json").write_text(json.dumps({
        "phase": PHASE, "verdict": result["summary"]["verdict"],
        "elapsed_seconds": elapsed, "live_authorized": "UNREACHABLE",
    }, indent=2), encoding="utf-8")
    (out_dir / "PHASE15_REPORT.md").write_text(md, encoding="utf-8")

    print(f"[phase15] done in {elapsed}s -> {out_dir}")
    print(f"[phase15] verdict={result['summary']['verdict']}")
    return 0


def _atomic_write_json(path, obj):
    import json as _j
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            _j.dump(obj, f, indent=2, default=str)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


if __name__ == "__main__":
    raise SystemExit(main())