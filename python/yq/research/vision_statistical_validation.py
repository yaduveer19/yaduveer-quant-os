"""Phase 14.7 — 60-day statistical validation with realistic maker stress testing."""
from __future__ import annotations

import copy
import json
import math
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from yq.data.binance_vision import VISION_ROOT, load_vision_bars
from yq.research.orderflow_backtest import (
    OrderFlowExecutionConfig,
    block_bootstrap_ci,
    deflated_sharpe_ratio,
    make_walk_forward_folds,
    multiple_testing_correction,
    orderflow_cost_sensitivity,
    permutation_test_mean,
    simulate_orderflow_signals,
)
from yq.research.vision_redesign import (
    V2_STOP_TARGET,
    build_pit_fused_snapshot_v2,
    build_v2_config,
    classify_orderflow_regime_v2,
    generate_symbol_signals_v2,
    htf_trend_series,
    render_leaderboard_v2_markdown,
    resample_orderflow_bars,
    split_holdout,
    summarize_trade_pnls,
)
from yq.research.vision_resampler import RESAMPLER_VERSION, resample_orderflow_bars as _resample

PHASE14_7_VERSION = "phase14_7_statistical_validation_v1"
PHASE14_7_COST_GRID: list[dict[str, Any]] = []
_base = {"maker_fee_bps": 2.0, "taker_fee_bps": 5.0, "spread_bps": 1.0, "slippage_bps_per_side": 2.0}
for _mult, _label in ((0.5, "0.5x"), (1.0, "1.0x"), (1.5, "1.5x"), (2.0, "2.0x")):
    PHASE14_7_COST_GRID.append({
        "label": _label,
        "maker_fee_bps": round(_base["maker_fee_bps"] * _mult, 4),
        "taker_fee_bps": round(_base["taker_fee_bps"] * _mult, 4),
        "spread_bps": round(_base["spread_bps"] * _mult, 4),
        "slippage_bps_per_side": round(_base["slippage_bps_per_side"] * _mult, 4),
    })

EXECUTION_MODES = ("taker", "maker_touch", "maker_strict")
BASELINE_NAMES = ("buy_and_hold", "flat", "momentum", "mean_reversion", "random_entry")


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _load_baselines_holdout(hold_bars, symbol, tf_label, starting_equity):
    from yq.research.orderflow_backtest import run_baseline_backtest

    out = {}
    for name in BASELINE_NAMES:
        res = run_baseline_backtest(name, hold_bars, symbol=symbol, interval=tf_label, starting_equity=starting_equity)
        m = res.get("metrics") or {}
        net_ret = m.get("total_net_return_pct")
        if net_ret is None:
            net_ret = m.get("net_return_pct")
        out[name] = {
            "trades": len(res.get("trades") or []),
            "net_return_pct": net_ret,
            "max_drawdown_pct": m.get("max_drawdown_pct"),
        }
    return out


def run_phase14_7_statistical_validation(
    symbols=None,
    *,
    vision_root=None,
    timeframes=(15, 60),
    holdout_frac=0.30,
    n_folds=5,
    purge_bars=6,
    embargo_bars=6,
    warmup_bars=50,
    starting_equity=1000.0,
    cost_grid=None,
    bootstrap_n=1000,
    seed=42,
):
    from yq import paths

    root = Path(vision_root) if vision_root is not None else VISION_ROOT
    syms = [str(s).upper() for s in (symbols or paths.resolve_symbols())]
    grid = list(cost_grid or PHASE14_7_COST_GRID)

    agg = {}
    for tm in timeframes:
        for exec_name in EXECUTION_MODES:
            for sid in __import__("yq.research.orderflow_backtest", fromlist=["STRATEGY_IDS"]).STRATEGY_IDS:
                agg[(tm, exec_name, sid)] = {
                    "wf_pnls": [], "hold_pnls": [], "per_symbol": {},
                    "wf_cost_maps": [], "hold_cost_maps": [], "candidate_signals": 0,
                    "status_counts": {}, "wf_fold_returns": [], "limit_signals": 0,
                    "limit_fills": 0, "fill_rate_pct": None,
                }

    per_symbol_summary = {}
    regime_counts_by_tf = {_fmt_tf(t): {} for t in timeframes}
    baseline_accum = {_fmt_tf(t): {} for t in timeframes}
    dataset_summary = {}
    load_errors = []

    for sym in syms:
        bars_5m = load_vision_bars(sym, "klines_5m", root=root)
        metrics = load_vision_bars(sym, "metrics_5m", root=root)
        premium = load_vision_bars(sym, "premium_index_5m", root=root)
        funding = load_vision_bars(sym, "funding", root=root)
        if not funding:
            try:
                from yq.research.dataset_engine import load_funding as _lf

                funding = _lf(sym).get("records") or []
            except Exception as exc:
                funding = []
                load_errors.append(f"funding[{sym}]: {type(exc).__name__}: {exc}")

        sym_ds = {"bars_5m": len(bars_5m), "metrics_rows": len(metrics),
                  "premium_index_rows": len(premium), "funding_rows": len(funding)}
        per_symbol_summary.setdefault(sym, {})
        if len(bars_5m) < 100:
            per_symbol_summary[sym]["status"] = "INSUFFICIENT_DATA"
            dataset_summary[sym] = sym_ds
            continue

        for tm in timeframes:
            tf_label = _fmt_tf(tm)
            bars_tf = resample_orderflow_bars(bars_5m, tm, symbol=sym)
            htf_minutes = {15: 60, 60: 240}.get(tm, tm * 4)
            htf_bars = resample_orderflow_bars(bars_5m, htf_minutes, symbol=sym)
            htf_trend = htf_trend_series(bars_tf, htf_bars, sma_period=12)
            sym_ds[f"bars_{tf_label}"] = len(bars_tf)

            if len(bars_tf) < warmup_bars + 100:
                per_symbol_summary[sym][tf_label] = {"status": "INSUFFICIENT_DATA", "bars": len(bars_tf)}
                continue

            sp = split_holdout(bars_tf, holdout_frac)
            wf_bars = sp["walkforward_bars"]
            hold_bars = sp["holdout_bars"]
            split_idx = int(sp["split_idx"])
            ts_wf = [int(b["open_time"]) for b in wf_bars]
            folds_info = make_walk_forward_folds(
                len(wf_bars), ts_wf, n_folds=n_folds,
                min_train_obs=max(warmup_bars, len(wf_bars) // 4),
                purge=purge_bars, embargo=embargo_bars, expanding=True,
            )
            folds = folds_info.get("folds") or []

            cfg_base = build_v2_config(tm)
            gen = generate_symbol_signals_v2(
                sym, bars_tf, interval_minutes=tm, metrics=metrics, funding=funding,
                premium_index=premium, warmup_bars=warmup_bars, htf_trend=htf_trend, config=cfg_base,
            )
            for rname, cnt in (gen.get("regime_counts") or {}).items():
                rc = regime_counts_by_tf[tf_label]
                rc[rname] = rc.get(rname, 0) + int(cnt)

            # baselines on holdout
            sym_baselines = _load_baselines_holdout(hold_bars, sym, tf_label, starting_equity)
            ba = baseline_accum[tf_label].setdefault(sym, {})
            ba.update(sym_baselines)
            # aggregate baselines across symbols
            for bname, br in sym_baselines.items():
                acc = baseline_accum[tf_label].setdefault("_agg", {}).setdefault(bname, {"trades": [], "net_return_pct": [], "max_drawdown_pct": []})
                acc["trades"].append(int(br.get("trades") or 0))
                if br.get("net_return_pct") is not None:
                    acc["net_return_pct"].append(float(br["net_return_pct"]))
                if br.get("max_drawdown_pct") is not None:
                    acc["max_drawdown_pct"].append(float(br["max_drawdown_pct"]))

            per_symbol_summary[sym][tf_label] = {
                "status": "EVALUATED", "bars": len(bars_tf),
                "walkforward_bars": len(wf_bars), "holdout_bars": len(hold_bars),
                "split_idx": split_idx, "folds": len(folds),
                "candidate_signals": sum(len(v) for v in gen["signals_by_strategy"].values()),
            }

            for sid in __import__("yq.research.orderflow_backtest", fromlist=["STRATEGY_IDS"]).STRATEGY_IDS:
                sigs = gen["signals_by_strategy"].get(sid) or []
                for exec_name in EXECUTION_MODES:
                    key = (tm, exec_name, sid)
                    bucket = agg[key]
                    bucket["candidate_signals"] += len(sigs)
                    sc = bucket["status_counts"]
                    sc_this = (gen.get("status_counts") or {}).get(sid) or {}
                    for st, cnt in sc_this.items():
                        sc[st] = sc.get(st, 0) + int(cnt)

                    if exec_name == "taker":
                        cfg = OrderFlowExecutionConfig(symbol=sym, starting_equity=starting_equity,
                                                     interval_minutes=tm, entry_order_type="market",
                                                     label=f"PHASE14_7_{tf_label}_taker")
                    elif exec_name == "maker_touch":
                        cfg = OrderFlowExecutionConfig(symbol=sym, starting_equity=starting_equity,
                                                     interval_minutes=tm, entry_order_type="limit",
                                                     entry_fill_rule="touch", maker_adverse_selection_bps=0.0,
                                                     label=f"PHASE14_7_{tf_label}_maker_touch")
                    else:
                        cfg = OrderFlowExecutionConfig(symbol=sym, starting_equity=starting_equity,
                                                     interval_minutes=tm, entry_order_type="limit",
                                                     entry_fill_rule="strict_penetration",
                                                     maker_penetration_bps=2.0,
                                                     maker_adverse_selection_bps=1.5,
                                                     label=f"PHASE14_7_{tf_label}_maker_strict")

                    # walk-forward folds
                    sym_wf_trade_count = 0
                    sym_wf_sigs = []
                    fold_ranges = [(int(f["test_start_idx"]), int(f["test_end_idx"])) for f in folds]
                    for f in folds:
                        a, b = int(f["test_start_idx"]), int(f["test_end_idx"])
                        fold_bars = wf_bars[a:b + 1]
                        fold_sigs = [s for s in sigs if a <= int(s["bar_idx"]) <= b]
                        sym_wf_sigs.extend(fold_sigs)
                        bt = simulate_orderflow_signals(fold_sigs, fold_bars, cfg)
                        for t in (bt.get("trades") or []):
                            bucket["wf_pnls"].append((int(t.get("exit_ts") or 0), float(t.get("net_pnl") or 0.0)))
                        sym_wf_trade_count += len(bt.get("trades") or [])
                        mf = bt.get("metrics") or {}
                        fr = mf.get("total_net_return_pct")
                        if fr is None:
                            fr = mf.get("net_return_pct")
                        bucket["wf_fold_returns"].append(round(float(fr or 0.0), 4))

                    if folds:
                        first_oos = int(folds[0]["test_start_idx"])
                        oos_bars = wf_bars[first_oos:]
                        oos_sigs = [s for s in sigs if any(a <= int(s["bar_idx"]) <= b for a, b in fold_ranges)]
                        cs_wf = orderflow_cost_sensitivity(oos_sigs, oos_bars, base_cfg=cfg, cost_grid=grid)
                        bucket["wf_cost_maps"].append(_compact_cost_map(cs_wf, grid))

                    # holdout
                    hold_sigs = [s for s in sigs if int(s["bar_idx"]) >= split_idx]
                    bt_h = simulate_orderflow_signals(hold_sigs, hold_bars, cfg)
                    for t in (bt_h.get("trades") or []):
                        bucket["hold_pnls"].append((int(t.get("exit_ts") or 0), float(t.get("net_pnl") or 0.0)))
                    cs_h = orderflow_cost_sensitivity(hold_sigs, hold_bars, base_cfg=cfg, cost_grid=grid)
                    hold_cost_map = _compact_cost_map(cs_h, grid)
                    bucket["hold_cost_maps"].append(hold_cost_map)
                    bucket["limit_signals"] += int(bt_h.get("limit_signals") or 0)
                    bucket["limit_fills"] += int(bt_h.get("limit_fills") or 0)

                    mh = bt_h.get("metrics") or {}
                    hold_net_ret = mh.get("total_net_return_pct")
                    if hold_net_ret is None:
                        hold_net_ret = mh.get("net_return_pct")

                    bucket["per_symbol"][sym] = {
                        "wf_trades": sym_wf_trade_count,
                        "holdout_signals": len(hold_sigs),
                        "holdout_trades": len(bt_h.get("trades") or []),
                        "holdout_net_pnl_usd": round(sum(float(t.get("net_pnl") or 0.0) for t in (bt_h.get("trades") or [])), 4),
                        "holdout_net_return_pct": hold_net_ret,
                        "holdout_cost_grid": hold_cost_map,
                        "wf_cost_grid": bucket["wf_cost_maps"][-1] if bucket["wf_cost_maps"] else {},
                        "fill_rate_pct": bt_h.get("fill_rate_pct"),
                    }

        dataset_summary[sym] = sym_ds

    # finalize baselines aggregation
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

    # build leaderboard rows
    from yq.research.orderflow_backtest import STRATEGY_IDS as SIDS

    leaderboard = []
    p_values = []
    for tm in timeframes:
        tf_label = _fmt_tf(tm)
        for exec_name in EXECUTION_MODES:
            exec_label = "taker" if exec_name == "taker" else ("maker_touch" if exec_name == "maker_touch" else "maker_strict")
            for sid in SIDS:
                bucket = agg[(tm, exec_name, sid)]
                wf_sum = summarize_trade_pnls(bucket["wf_pnls"], starting_equity=starting_equity)
                hold_sum = summarize_trade_pnls(bucket["hold_pnls"], starting_equity=starting_equity)
                wf_cost = _mean_cost_grid(bucket["wf_cost_maps"], grid)
                hold_cost = _mean_cost_grid(bucket["hold_cost_maps"], grid)
                wf_base_ret = (wf_cost.get("1.0x") or {}).get("avg_net_return_pct")
                hold_base_ret = (hold_cost.get("1.0x") or {}).get("avg_net_return_pct")

                wf_trades = int(wf_sum.get("trades") or 0)
                hold_trades = int(hold_sum.get("trades") or 0)

                # per-symbol positive count on holdout
                sym_pos = 0
                for sym, ps in (bucket["per_symbol"] or {}).items():
                    if (ps.get("holdout_net_return_pct") or 0) > 0:
                        sym_pos += 1

                # bootstrap CI
                wf_vals = [p for _, p in bucket["wf_pnls"]]
                hold_vals = [p for _, p in bucket["hold_pnls"]]
                wf_ci = block_bootstrap_ci(wf_vals, n_boot=bootstrap_n, seed=seed) if len(wf_vals) >= 5 else {"ok": False, "reason": "INSUFFICIENT_SAMPLES", "n": len(wf_vals)}
                hold_ci = block_bootstrap_ci(hold_vals, n_boot=bootstrap_n, seed=seed) if len(hold_vals) >= 5 else {"ok": False, "reason": "INSUFFICIENT_SAMPLES", "n": len(hold_vals)}

                # expectancy bps
                def _exp_bps(pnls):
                    vals = []
                    for ts, p in pnls:
                        # approximate: cannot recover notional here; use pnl/starting_equity proxy
                        vals.append(p)
                    return None

                # DSR
                dsr = None
                if len(hold_vals) >= 5:
                    mu = _mean(hold_vals)
                    sd = math.sqrt(sum((x - mu) ** 2 for x in hold_vals) / (len(hold_vals) - 1)) if len(hold_vals) > 1 else 0.0
                    sr = (mu / sd) if sd > 0 else 0.0
                    dsr = deflated_sharpe_ratio(sr, len(SIDS) * len(timeframes) * len(EXECUTION_MODES), len(hold_vals))

                perm = permutation_test_mean(hold_vals, n_perm=bootstrap_n, seed=seed) if len(hold_vals) >= 5 else {"ok": False, "p_value_one_sided": 1.0}
                p_values.append(float(perm.get("p_value_one_sided", 1.0)))

                # fill rate
                ls = bucket.get("limit_signals", 0)
                lf = bucket.get("limit_fills", 0)
                fill_rate = round(lf / ls * 100.0, 2) if ls > 0 else None

                row = {
                    "timeframe": tf_label,
                    "timeframe_minutes": tm,
                    "execution": exec_label,
                    "entry_order_type": "market" if exec_name == "taker" else "limit",
                    "strategy_id": sid,
                    "status": "EVALUATED",
                    "candidate_signals": bucket["candidate_signals"],
                    "status_counts": bucket["status_counts"],
                    "wf": wf_sum,
                    "holdout": hold_sum,
                    "wf_trades": wf_trades,
                    "holdout_trades": hold_trades,
                    "wf_profit_factor": wf_sum.get("profit_factor"),
                    "holdout_profit_factor": hold_sum.get("profit_factor"),
                    "wf_expectancy_net_usd": wf_sum.get("expectancy_net_usd"),
                    "holdout_expectancy_net_usd": hold_sum.get("expectancy_net_usd"),
                    "wf_net_return_pct": wf_base_ret,
                    "holdout_net_return_pct": hold_base_ret,
                    "max_drawdown_pct_wf": wf_sum.get("max_drawdown_pct"),
                    "max_drawdown_pct_holdout": hold_sum.get("max_drawdown_pct"),
                    "win_rate_wf_pct": wf_sum.get("win_rate_pct"),
                    "win_rate_holdout_pct": hold_sum.get("win_rate_pct"),
                    "cost_grid_wf_avg": wf_cost,
                    "cost_grid_holdout_avg": hold_cost,
                    "cost_base_wf_avg_return_pct": wf_base_ret,
                    "cost_base_holdout_avg_return_pct": hold_base_ret,
                    "cost_stress_holdout_avg_return_pct": (hold_cost.get("2.0x") or {}).get("avg_net_return_pct"),
                    "wf_bootstrap_ci": wf_ci,
                    "holdout_bootstrap_ci": hold_ci,
                    "dsr": dsr,
                    "permutation_p_value": perm.get("p_value_one_sided"),
                    "per_symbol_positive_holdout": sym_pos,
                    "symbols_positive_of_6": sym_pos,
                    "fill_rate_pct": fill_rate,
                    "per_symbol": bucket["per_symbol"],
                    "wf_fold_returns_pct": bucket["wf_fold_returns"],
                }

                # paper eligible
                bh_base = (baselines_out.get(tf_label, {}).get("buy_and_hold") or {}).get("net_return_pct_avg")
                rand_base = (baselines_out.get(tf_label, {}).get("random_entry") or {}).get("net_return_pct_avg")
                wf_pf = wf_sum.get("profit_factor")
                hold_pf = hold_sum.get("profit_factor")
                wf_pf_ok = (wf_pf is not None and float(wf_pf) >= 1.05) or bool(wf_sum.get("profit_factor_is_infinite"))
                hold_pf_ok = (hold_pf is not None and float(hold_pf) >= 1.15) or bool(hold_sum.get("profit_factor_is_infinite"))
                eligible = (
                    wf_base_ret is not None and float(wf_base_ret) > 0 and
                    hold_base_ret is not None and float(hold_base_ret) > 0 and
                    (wf_trades + hold_trades) >= 100 and hold_trades >= 40 and
                    wf_pf_ok and hold_pf_ok and
                    sym_pos >= 4 and
                    (bh_base is None or float(hold_base_ret) > float(bh_base)) and
                    (rand_base is None or float(hold_base_ret) > float(rand_base))
                )
                row["paper_eligible"] = bool(eligible)
                leaderboard.append(row)

    # multiple testing adjusted p-values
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
        1 if r.get("holdout_net_return_pct") not in (None, 0) else 0,
        float(r.get("holdout_expectancy_net_usd") or -1e9),
    ), reverse=True)

    eligible_rows = [r for r in leaderboard if r.get("paper_eligible")]
    verdict = "PAPER_ELIGIBLE" if eligible_rows else "NO_PAPER_ELIGIBLE_STRATEGY"

    result = {
        "phase": "phase14_7",
        "engine_version": PHASE14_7_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "live_authorized": "UNREACHABLE",
        "research_only": True,
        "order_execution": False,
        "data_mode": "HISTORICAL_BINANCE_VISION",
        "symbols": syms,
        "protocol": {
            "timeframes": [_fmt_tf(t) for t in timeframes],
            "split": f"chronological: first {round((1.0 - holdout_frac) * 100)}% walk-forward, final {round(holdout_frac * 100)}% untouched holdout",
            "holdout_frac_requested": holdout_frac,
            "walk_forward": {"n_folds": n_folds, "purge_bars": purge_bars, "embargo_bars": embargo_bars, "expanding": True},
            "warmup_bars": warmup_bars,
            "execution_models": ["taker", "maker_touch", "maker_strict"],
            "cost_grid": grid,
            "bootstrap_n": bootstrap_n,
            "maker_strict": {"penetration_bps": 2.0, "adverse_selection_bps": 1.5},
        },
        "dataset": {"vision_root": str(root), "per_symbol": dataset_summary, "load_errors": load_errors},
        "per_symbol": per_symbol_summary,
        "baselines_holdout": baselines_out,
        "regime_counts_by_timeframe": regime_counts_by_tf,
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


def _fmt_tf(tm):
    return "1h" if int(tm) == 60 else f"{int(tm)}m"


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


def render_phase14_7_markdown(result):
    s = result.get("summary") or {}
    lines = [
        "# Phase 14.7 — 60-Day Statistical Validation",
        "",
        f"Generated: `{result.get('generated_at_utc')}`",
        f"Safety: `LIVE_AUTHORIZED = {result.get('live_authorized')}`",
        "",
        f"Verdict: **{s.get('verdict')}**",
        "",
        "| TF | Exec | Strategy | WF Trades | WF PF | Holdout Trades | Holdout PF | Holdout Net % | CI Low | CI High | Symbols+/6 | Paper Eligible |",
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