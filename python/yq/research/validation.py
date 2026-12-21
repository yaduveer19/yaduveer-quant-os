"""Statistical Validation, Purged/Embargoed Walk-Forward, Leakage Detection & PBO (Phase 4).

Never randomly shuffles time-series data. Every split preserves chronology and
applies purge + embargo when labels span multiple future bars.
"""
from __future__ import annotations

import math
import random
from typing import Any, Callable, Sequence


def chronological_split(
    n_samples: int,
    *,
    train_frac: float = 0.60,
    val_frac: float = 0.20,
    purge_bars: int = 0,
    embargo_bars: int = 0,
) -> dict[str, list[int]]:
    """Chronological train/val/test index split with optional purge & embargo gaps."""
    if n_samples < 10 or train_frac <= 0 or val_frac < 0 or (train_frac + val_frac) >= 1.0:
        raise ValueError("Invalid chronological split parameters")
    p = max(0, int(purge_bars))
    e = max(0, int(embargo_bars))
    t_end = int(n_samples * train_frac)
    v_start = min(n_samples, t_end + p + e)
    v_end = min(n_samples, max(v_start, int(n_samples * (train_frac + val_frac))))
    te_start = min(n_samples, v_end + p + e)
    return {
        "train": list(range(0, t_end)),
        "val": list(range(v_start, v_end)),
        "test": list(range(te_start, n_samples)),
    }


def purged_walk_forward_splits(
    n_samples: int,
    *,
    n_folds: int = 4,
    min_train_bars: int = 40,
    purge_bars: int = 0,
    embargo_bars: int = 0,
    expanding: bool = True,
) -> list[dict[str, Any]]:
    """Generate sequential purged + embargoed walk-forward (train, test) folds."""
    if n_folds < 2 or n_samples < min_train_bars + n_folds * 10:
        return []
    usable = n_samples - min_train_bars
    test_len = usable // n_folds
    if test_len < 5:
        return []
    p = max(0, int(purge_bars))
    e = max(0, int(embargo_bars))
    folds: list[dict[str, Any]] = []
    for k in range(n_folds):
        te_start = min_train_bars + k * test_len
        te_end = n_samples if k == n_folds - 1 else (te_start + test_len)
        tr_end = max(0, te_start - p - e)
        tr_start = 0 if expanding else max(0, tr_end - min_train_bars)
        if tr_end - tr_start < 10 or te_end - te_start < 5:
            continue
        folds.append({
            "fold": k + 1,
            "train_idx": list(range(tr_start, tr_end)),
            "test_idx": list(range(te_start, te_end)),
            "purge_bars": p,
            "embargo_bars": e,
            "mode": "expanding" if expanding else "rolling",
        })
    return folds


def detect_lookahead_leakage(
    feature_fn: Callable[[Sequence[dict]], Any],
    candles: Sequence[dict],
    *,
    probe_indices: Sequence[int] | None = None,
    shock_mult: float = 5.0,
) -> dict[str, Any]:
    """Perturb strictly future candles and verify feature_fn output at index t is unchanged.

    Any change when candles[t+1:] are shocked indicates look-ahead leakage.
    """
    n = len(candles)
    if n < 30:
        return {"ok": False, "reason": "INSUFFICIENT_CANDLES"}
    probes = list(probe_indices) if probe_indices is not None else [n // 3, n // 2, (2 * n) // 3]
    probes = [i for i in probes if 10 <= i < n - 1]
    leaked: list[int] = []
    for idx in probes:
        base_out = feature_fn(candles[: idx + 1])
        # Build full mutated copy where ONLY strictly future bars (> idx) are shocked
        shocked = [dict(c) for c in candles]
        for j in range(idx + 1, n):
            shocked[j]["open"] = float(shocked[j]["open"]) * shock_mult
            shocked[j]["high"] = float(shocked[j]["high"]) * shock_mult
            shocked[j]["low"] = float(shocked[j]["low"]) * shock_mult
            shocked[j]["close"] = float(shocked[j]["close"]) * shock_mult
            shocked[j]["volume"] = float(shocked[j].get("volume") or 1.0) * shock_mult
        test_out = feature_fn(shocked[: idx + 1])
        if base_out != test_out:
            leaked.append(idx)
    return {
        "ok": len(leaked) == 0,
        "leakage_detected": len(leaked) > 0,
        "leaked_indices": leaked,
        "probes_checked": len(probes),
    }


def detect_label_overlap(label_end_indices: Sequence[int], train_idx: Sequence[int], test_idx: Sequence[int]) -> dict[str, Any]:
    """Detect whether any training label interval overlaps a test interval."""
    if not test_idx:
        return {"ok": True, "overlapping_train_samples": []}
    te_min = min(test_idx)
    overlapping = [i for i in train_idx if i < len(label_end_indices) and int(label_end_indices[i]) >= te_min]
    return {
        "ok": len(overlapping) == 0,
        "overlap_detected": len(overlapping) > 0,
        "overlapping_count": len(overlapping),
        "overlapping_train_samples": overlapping[:50],
    }


def bootstrap_ci(
    values: Sequence[float],
    *,
    stat: str = "mean",
    n_boot: int = 2000,
    alpha: float = 0.05,
    seed: int = 42,
) -> dict[str, Any]:
    """Deterministic percentile bootstrap confidence interval."""
    vs = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    n = len(vs)
    if n < 5:
        return {"ok": False, "reason": "INSUFFICIENT_SAMPLES", "n": n}
    rng = random.Random(seed)
    stats: list[float] = []
    for _ in range(max(100, int(n_boot))):
        sample = [vs[rng.randrange(n)] for _ in range(n)]
        if stat == "median":
            sample.sort()
            m = n // 2
            stats.append(sample[m] if n % 2 else 0.5 * (sample[m - 1] + sample[m]))
        else:
            stats.append(sum(sample) / n)
    stats.sort()
    lo_i = max(0, int((alpha / 2.0) * (len(stats) - 1)))
    hi_i = min(len(stats) - 1, int((1.0 - alpha / 2.0) * (len(stats) - 1)))
    point = sum(vs) / n if stat != "median" else sorted(vs)[n // 2]
    return {
        "ok": True,
        "stat": stat,
        "n": n,
        "point": round(point, 6),
        "ci_low": round(stats[lo_i], 6),
        "ci_high": round(stats[hi_i], 6),
        "alpha": alpha,
        "n_boot": n_boot,
        "seed": seed,
    }


def monte_carlo_trade_sequence(
    r_multiples: Sequence[float],
    *,
    risk_pct: float = 1.0,
    runs: int = 2000,
    seed: int = 42,
    ruin_dd_frac: float = 0.50,
) -> dict[str, Any]:
    """Reshuffle/bootstrap observed trade R-multiples to estimate DD and final-equity spread."""
    rs = [float(r) for r in r_multiples if r is not None and math.isfinite(float(r))]
    if len(rs) < 5:
        return {"ok": False, "reason": "INSUFFICIENT_TRADES", "trades": len(rs)}
    rng = random.Random(seed)
    finals: list[float] = []
    max_dds: list[float] = []
    ruins = 0
    for _ in range(runs):
        eq = peak = 1.0
        mdd = 0.0
        for _t in range(len(rs)):
            r = rs[rng.randrange(len(rs))]
            eq *= max(1e-6, 1.0 + r * risk_pct / 100.0)
            peak = max(peak, eq)
            mdd = max(mdd, (peak - eq) / peak)
            if mdd >= ruin_dd_frac:
                ruins += 1
                break
        finals.append(eq)
        max_dds.append(mdd)
    finals.sort()
    max_dds.sort()
    idx = lambda arr, p: arr[min(len(arr) - 1, max(0, int(p * (len(arr) - 1))))]  # noqa: E731
    return {
        "ok": True,
        "runs": runs,
        "trades": len(rs),
        "seed": seed,
        "p_ruin": round(ruins / runs, 4),
        "final_multiple_p05": round(idx(finals, 0.05), 4),
        "final_multiple_median": round(idx(finals, 0.50), 4),
        "final_multiple_p95": round(idx(finals, 0.95), 4),
        "max_dd_median_pct": round(idx(max_dds, 0.50) * 100.0, 2),
        "max_dd_p95_pct": round(idx(max_dds, 0.95) * 100.0, 2),
        "note": "Resampling past trades does not predict future sequences.",
    }


def multiple_testing_correction(p_values: Sequence[float], *, alpha: float = 0.05) -> dict[str, Any]:
    """Bonferroni and Benjamini-Hochberg FDR adjustments for strategy/feature sweeps."""
    ps = [max(0.0, min(1.0, float(p))) for p in p_values]
    m = len(ps)
    if m == 0:
        return {"ok": False, "reason": "EMPTY_P_VALUES"}
    bonf = [min(1.0, p * m) for p in ps]
    order = sorted(range(m), key=lambda i: ps[i])
    bh = [0.0] * m
    prev = 1.0
    for rank in range(m, 0, -1):
        idx = order[rank - 1]
        val = min(prev, ps[idx] * m / rank)
        bh[idx] = min(1.0, val)
        prev = val
    return {
        "ok": True,
        "m_tests": m,
        "alpha": alpha,
        "bonferroni_adjusted": [round(x, 6) for x in bonf],
        "bonferroni_reject": [x < alpha for x in bonf],
        "bh_fdr_adjusted": [round(x, 6) for x in bh],
        "bh_fdr_reject": [x < alpha for x in bh],
    }


def deflated_sharpe_ratio(
    observed_sharpe: float,
    n_trials: int,
    n_obs: int,
    *,
    skew: float = 0.0,
    kurtosis: float = 3.0,
) -> dict[str, Any]:
    """Bailey & Lopez de Prado Deflated Sharpe Ratio (DSR) approximation.

    Penalizes the best Sharpe ratio selected across ``n_trials`` strategies/configs.
    """
    if n_obs < 10 or n_trials < 1:
        return {"ok": False, "reason": "INVALID_INPUTS"}
    # Expected max Sharpe under null (Euler-Mascheroni approximation)
    gamma = 0.5772156649
    if n_trials == 1:
        sr_star = 0.0
    else:
        from scipy.stats import norm
        z1 = float(norm.ppf(1.0 - 1.0 / n_trials))
        z2 = float(norm.ppf(1.0 - 1.0 / (n_trials * math.e)))
        sr_star = (1.0 - gamma) * z1 + gamma * z2
        sr_star *= 1.0 / math.sqrt(max(1.0, n_obs - 1.0))
    denom_sq = 1.0 - skew * observed_sharpe + ((kurtosis - 1.0) / 4.0) * (observed_sharpe ** 2)
    if denom_sq <= 0:
        return {"ok": False, "reason": "NON_POSITIVE_VARIANCE"}
    z = (observed_sharpe - sr_star) * math.sqrt(n_obs - 1.0) / math.sqrt(denom_sq)
    dsr = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
    return {
        "ok": True,
        "observed_sharpe": round(observed_sharpe, 4),
        "expected_max_null_sharpe": round(sr_star, 4),
        "dsr": round(dsr, 4),
        "n_trials": n_trials,
        "n_obs": n_obs,
        "significant_95": dsr >= 0.95,
    }


def estimate_pbo(trial_returns: Sequence[Sequence[float]], *, n_splits: int = 4) -> dict[str, Any]:
    """Simplified Combinatorially Symmetric Cross-Validation (CSCV) PBO estimate.

    Estimates the probability that the in-sample best strategy ranks below the
    median out-of-sample across chronological half-splits. Requires >= 2 strategies
    and >= 40 observations per strategy.
    """
    m = len(trial_returns)
    if m < 2:
        return {"ok": False, "reason": "NEED_AT_LEAST_2_TRIALS"}
    t_len = min(len(r) for r in trial_returns)
    if t_len < 40 or n_splits < 2 or n_splits % 2 != 0:
        return {"ok": False, "reason": "INSUFFICIENT_OBSERVATIONS_OR_BAD_SPLITS"}
    from itertools import combinations
    blk = t_len // n_splits
    blocks = [
        [[float(trial_returns[s][b * blk + i]) for i in range(blk)] for s in range(m)]
        for b in range(n_splits)
    ]

    def _sr(vals: list[float]) -> float:
        n = len(vals)
        if n < 2:
            return 0.0
        mu = sum(vals) / n
        var = sum((x - mu) ** 2 for x in vals) / (n - 1)
        return mu / math.sqrt(var) if var > 0 else 0.0

    overfit = 0
    total = 0
    half = n_splits // 2
    for is_idx in combinations(range(n_splits), half):
        oos_idx = [k for k in range(n_splits) if k not in is_idx]
        is_srs = [_sr([x for b in is_idx for x in blocks[b][s]]) for s in range(m)]
        oos_srs = [_sr([x for b in oos_idx for x in blocks[b][s]]) for s in range(m)]
        best_is = max(range(m), key=lambda s: is_srs[s])
        med_oos = sorted(oos_srs)[m // 2]
        if oos_srs[best_is] <= med_oos:
            overfit += 1
        total += 1
    pbo = overfit / total if total else None
    return {
        "ok": True,
        "pbo": round(pbo, 4) if pbo is not None else None,
        "combinations": total,
        "trials": m,
        "obs_per_trial": blk * n_splits,
        "note": "Simplified CSCV PBO; values near/above 0.5 indicate high overfitting risk.",
    }


def parameter_sensitivity(
    param_values: Sequence[Any],
    eval_fn: Callable[[Any], dict[str, Any]],
    *,
    metric_key: str = "total_return_pct",
) -> dict[str, Any]:
    """Evaluate a parameter grid and report spread/stability (not just the best point)."""
    rows: list[dict[str, Any]] = []
    vals: list[float] = []
    for p in param_values:
        res = eval_fn(p)
        mv = res.get(metric_key)
        rows.append({"param": p, metric_key: mv, "trades": res.get("trades"), "max_dd_pct": res.get("max_drawdown_pct")})
        if isinstance(mv, (int, float)) and math.isfinite(float(mv)):
            vals.append(float(mv))
    if not vals:
        return {"ok": False, "rows": rows, "reason": "NO_VALID_METRICS"}
    mean = sum(vals) / len(vals)
    std = math.sqrt(sum((x - mean) ** 2 for x in vals) / max(1, len(vals) - 1)) if len(vals) > 1 else 0.0
    pos_frac = sum(1 for x in vals if x > 0) / len(vals)
    return {
        "ok": True,
        "metric": metric_key,
        "rows": rows,
        "min": round(min(vals), 4),
        "max": round(max(vals), 4),
        "mean": round(mean, 4),
        "std": round(std, 4),
        "positive_fraction": round(pos_frac, 4),
        "note": "A robust strategy stays positive across neighbors, not only at one tuned peak.",
    }
