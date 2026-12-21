"""Python ML Research Pipeline, Calibration, Drift Detection & Model Registry (Phase 4).

Uses only already-installed numpy, scipy and scikit-learn (no PyTorch/XGBoost/LightGBM
required on Windows). Starts with simple baselines (LogisticRegression / GaussianNB)
and only recommends a complex model when it beats the baseline out of sample.

No ML model may directly place an order or bypass the deterministic Risk Engine.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from sklearn.cluster import KMeans
from sklearn.ensemble import HistGradientBoostingClassifier, IsolationForest, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score
from sklearn.naive_bayes import GaussianNB
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ..core import DATA_DIR, now_ms
from . import features as fe
from .validation import chronological_split, detect_label_overlap

ML_PIPELINE_VERSION = "ml_research_v1"
DEFAULT_REGISTRY_DIR = DATA_DIR / "research" / "models"


def clean_feature_matrix(X: Sequence[Sequence[float | None]]) -> np.ndarray:
    """Replace None/NaN/Inf with column median computed from clean finite rows (caller splits first!)."""
    arr = np.array([[np.nan if v is None else float(v) for v in row] for row in X], dtype=float)
    arr[~np.isfinite(arr)] = np.nan
    for j in range(arr.shape[1]):
        col = arr[:, j]
        ok = np.isfinite(col)
        med = float(np.median(col[ok])) if np.any(ok) else 0.0
        arr[~ok, j] = med
    return arr


def build_tabular_dataset(
    candles: Sequence[dict],
    *,
    horizon: int = 5,
    threshold_bps: float = 10.0,
    lookback: int = 30,
) -> dict[str, Any]:
    """Build causal feature matrix X, binary up-label y, and explicit label_end_idx for purging."""
    n = len(candles)
    h = max(1, int(horizon))
    lb = max(25, int(lookback))
    if n < lb + h + 20:
        return {"ok": False, "reason": "INSUFFICIENT_CANDLES", "bars": n}
    feature_names = ["ret_1", "ret_3", "ret_5", "ret_10", "vol_20", "zscore_20", "rsi_14", "atr_pct", "vwap_dev_bps"]
    rows_x: list[list[float | None]] = []
    rows_y: list[int] = []
    sample_idx: list[int] = []
    label_end_idx: list[int] = []
    thr = threshold_bps / 10_000.0
    closes = [float(c["close"]) for c in candles]
    for i in range(lb, n - h):
        window = candles[max(0, i - 120): i + 1]
        fv = fe.compute_feature_vector(window).get("features") or {}
        fut_ret = closes[i + h] / closes[i] - 1.0 if closes[i] > 0 else 0.0
        # Binary label: 1 if future return clears threshold above cost, else 0
        y = 1 if fut_ret > thr else 0
        rows_x.append([
            fv.get("ret_1"), fv.get("ret_3"), fv.get("ret_5"), fv.get("ret_10"),
            fv.get("rolling_vol_20"), fv.get("zscore_20"), fv.get("rsi_14"),
            fv.get("atr_pct"), fv.get("vwap_dev_bps"),
        ])
        rows_y.append(y)
        sample_idx.append(i)
        label_end_idx.append(i + h)
    raw_bytes = json.dumps({"n": len(rows_y), "h": h, "thr": threshold_bps, "ts0": candles[0].get("open_time"),
                            "ts1": candles[-1].get("close_time")}, sort_keys=True).encode("utf-8")
    ds_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
    return {
        "ok": True,
        "dataset_hash": ds_hash,
        "feature_names": feature_names,
        "X": rows_x,
        "y": rows_y,
        "sample_idx": sample_idx,
        "label_end_idx": label_end_idx,
        "horizon": h,
        "threshold_bps": threshold_bps,
        "samples": len(rows_y),
        "positive_rate": round(sum(rows_y) / len(rows_y), 4) if rows_y else None,
    }


def expected_calibration_error(y_true: Sequence[int], y_prob: Sequence[float], *, bins: int = 10) -> float:
    yt = np.asarray(y_true, dtype=float)
    yp = np.clip(np.asarray(y_prob, dtype=float), 0.0, 1.0)
    if len(yt) == 0:
        return 0.0
    ece = 0.0
    edges = np.linspace(0.0, 1.0, bins + 1)
    for b in range(bins):
        lo, hi = edges[b], edges[b + 1]
        mask = (yp >= lo) & (yp <= hi if b == bins - 1 else yp < hi)
        if np.any(mask):
            ece += (np.sum(mask) / len(yt)) * abs(float(np.mean(yt[mask])) - float(np.mean(yp[mask])))
    return float(ece)


def population_stability_index(ref: Sequence[float], cur: Sequence[float], *, bins: int = 10) -> float | None:
    """PSI drift metric: <0.1 stable, 0.1-0.25 moderate drift, >0.25 significant drift."""
    r = np.asarray([float(v) for v in ref if v is not None and math.isfinite(float(v))], dtype=float)
    c = np.asarray([float(v) for v in cur if v is not None and math.isfinite(float(v))], dtype=float)
    if len(r) < 10 or len(c) < 10:
        return None
    edges = np.unique(np.quantile(r, np.linspace(0.0, 1.0, bins + 1)))
    if len(edges) < 3:
        return 0.0
    rc, _ = np.histogram(r, bins=edges)
    cc, _ = np.histogram(c, bins=edges)
    rp = np.clip(rc / max(1, rc.sum()), 1e-6, 1.0)
    cp = np.clip(cc / max(1, cc.sum()), 1e-6, 1.0)
    return float(np.sum((cp - rp) * np.log(cp / rp)))


def ks_drift_check(ref: Sequence[float], cur: Sequence[float]) -> dict[str, Any]:
    from scipy.stats import ks_2samp
    r = [float(v) for v in ref if v is not None and math.isfinite(float(v))]
    c = [float(v) for v in cur if v is not None and math.isfinite(float(v))]
    if len(r) < 10 or len(c) < 10:
        return {"ok": False, "reason": "INSUFFICIENT_SAMPLES"}
    stat, pval = ks_2samp(r, c)
    return {"ok": True, "ks_stat": round(float(stat), 4), "p_value": round(float(pval), 6), "drift_detected": float(pval) < 0.01}


def train_and_compare_models(dataset: dict[str, Any], *, seed: int = 42) -> dict[str, Any]:
    """Chronologically train baseline + candidates, calibrate on val, evaluate OOS on test.

    Complex models are flagged ``beats_baseline=True`` ONLY if they improve both
    out-of-sample Brier score AND ROC-AUC vs LogisticRegression baseline.
    """
    if not dataset.get("ok"):
        return {"ok": False, "reason": dataset.get("reason", "INVALID_DATASET")}
    X_raw = dataset["X"]
    y_all = np.asarray(dataset["y"], dtype=int)
    n = len(y_all)
    if n < 80 or len(set(y_all.tolist())) < 2:
        return {"ok": False, "reason": "INSUFFICIENT_SAMPLES_OR_SINGLE_CLASS", "samples": n}
    h = int(dataset.get("horizon", 5))
    splits = chronological_split(n, train_frac=0.60, val_frac=0.20, purge_bars=h, embargo_bars=h)
    tr, va, te = splits["train"], splits["val"], splits["test"]
    if len(tr) < 30 or len(va) < 10 or len(te) < 15:
        return {"ok": False, "reason": "SPLIT_TOO_SMALL"}
    overlap_check = detect_label_overlap(dataset["label_end_idx"], tr, te)
    # Fit imputation strictly on train rows (prevents train/test contamination!)
    raw_arr = np.array([[np.nan if v is None else float(v) for v in row] for row in X_raw], dtype=float)
    raw_arr[~np.isfinite(raw_arr)] = np.nan
    meds = np.array([
        float(np.median(raw_arr[tr, j][np.isfinite(raw_arr[tr, j])]))
        if np.any(np.isfinite(raw_arr[tr, j])) else 0.0
        for j in range(raw_arr.shape[1])
    ])
    X_clean = np.where(np.isfinite(raw_arr), raw_arr, meds)
    X_tr, y_tr = X_clean[tr], y_all[tr]
    X_va, y_va = X_clean[va], y_all[va]
    X_te, y_te = X_clean[te], y_all[te]
    if len(set(y_tr.tolist())) < 2 or len(set(y_te.tolist())) < 2:
        return {"ok": False, "reason": "SINGLE_CLASS_IN_SPLIT"}

    candidates = {
        "logistic_baseline": make_pipeline(StandardScaler(), LogisticRegression(max_iter=500, random_state=seed)),
        "gaussian_nb": make_pipeline(StandardScaler(), GaussianNB()),
        "random_forest": RandomForestClassifier(n_estimators=100, max_depth=4, min_samples_leaf=8, random_state=seed),
        "hist_gradient_boosting": HistGradientBoostingClassifier(max_depth=3, max_iter=80, learning_rate=0.05, random_state=seed),
    }

    results: dict[str, dict[str, Any]] = {}
    base_brier = base_auc = None
    for name, model in candidates.items():
        model.fit(X_tr, y_tr)
        # Platt scaling calibration fit strictly on validation probabilities
        p_va = np.clip(model.predict_proba(X_va)[:, 1], 1e-6, 1.0 - 1e-6)
        p_te_raw = np.clip(model.predict_proba(X_te)[:, 1], 1e-6, 1.0 - 1e-6)
        if len(set(y_va.tolist())) == 2:
            cal = LogisticRegression(max_iter=200)
            cal.fit(np.log(p_va / (1.0 - p_va)).reshape(-1, 1), y_va)
            p_te = np.clip(cal.predict_proba(np.log(p_te_raw / (1.0 - p_te_raw)).reshape(-1, 1))[:, 1], 1e-6, 1.0 - 1e-6)
            calibrated = True
        else:
            p_te = p_te_raw
            calibrated = False
        brier = float(brier_score_loss(y_te, p_te))
        auc = float(roc_auc_score(y_te, p_te))
        ll = float(log_loss(y_te, p_te, labels=[0, 1]))
        ece = expected_calibration_error(y_te, p_te)
        if name == "logistic_baseline":
            base_brier, base_auc = brier, auc
        results[name] = {
            "brier_oos": round(brier, 5),
            "roc_auc_oos": round(auc, 4),
            "log_loss_oos": round(ll, 5),
            "ece_oos": round(ece, 5),
            "calibrated_on_val": calibrated,
            "is_baseline": name == "logistic_baseline",
        }

    selected = "logistic_baseline"
    for name, m in results.items():
        beats = (
            base_brier is not None and base_auc is not None
            and m["brier_oos"] < base_brier - 0.002
            and m["roc_auc_oos"] > base_auc + 0.01
        )
        m["beats_baseline"] = bool(beats) if name != "logistic_baseline" else False
        if name != "logistic_baseline" and beats and m["roc_auc_oos"] > results[selected]["roc_auc_oos"]:
            selected = name

    # Unsupervised regime clustering & anomaly summary (fit on train only)
    scaler = StandardScaler().fit(X_tr)
    km = KMeans(n_clusters=3, n_init=5, random_state=seed).fit(scaler.transform(X_tr))
    iso = IsolationForest(n_estimators=50, contamination=0.05, random_state=seed).fit(scaler.transform(X_tr))
    anom_rate_te = float(np.mean(iso.predict(scaler.transform(X_te)) == -1))

    # Feature drift between train and test on first 3 features
    drift = {
        dataset["feature_names"][j]: population_stability_index(X_tr[:, j].tolist(), X_te[:, j].tolist())
        for j in range(min(3, X_tr.shape[1]))
    }

    return {
        "ok": True,
        "pipeline_version": ML_PIPELINE_VERSION,
        "dataset_hash": dataset["dataset_hash"],
        "split_sizes": {"train": len(tr), "val": len(va), "test": len(te), "purge_embargo": h},
        "label_overlap_check": overlap_check,
        "models": results,
        "selected_model": selected,
        "unsupervised": {
            "kmeans_clusters": int(km.n_clusters),
            "isolation_forest_test_anomaly_rate": round(anom_rate_te, 4),
        },
        "drift_psi_train_vs_test": {k: round(v, 4) if v is not None else None for k, v in drift.items()},
        "execution_authority": "NONE (research only; cannot control orders)",
        "note": "Complex models retained only if they beat logistic_baseline on OOS Brier & ROC-AUC.",
    }


def register_model_record(record: dict[str, Any], *, registry_dir: Path | None = None) -> dict[str, Any]:
    """Persist a JSON-only model card (no unsafe pickle deserialization) with SHA-256 hash."""
    root = Path(registry_dir or DEFAULT_REGISTRY_DIR)
    root.mkdir(parents=True, exist_ok=True)
    payload = {
        "registered_at_ms": now_ms(),
        "pipeline_version": ML_PIPELINE_VERSION,
        **record,
    }
    raw = json.dumps(payload, indent=2, sort_keys=True, default=str)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    payload["record_sha256"] = digest
    path = root / f"model-{digest[:12]}.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str), encoding="utf-8")
    return {"ok": True, "path": str(path), "record_sha256": digest}
