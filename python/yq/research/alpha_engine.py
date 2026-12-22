"""Alpha Research Engine for Phase 6.

Runs reproducible alpha discovery experiments across multiple strategy families.
Each experiment records dataset checksum, code version, config, train/test periods,
metrics, and random seed for full reproducibility.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from ..core import DATA_DIR, now_ms
from . import features as fe
from . import strategies as st
from .contracts import ExecutionMode, make_provenance
from .data_ingestion import compute_dataset_checksum

ALPHA_ENGINE_VERSION = "alpha_engine_v1"
EXPERIMENT_DIR = DATA_DIR / "research" / "experiments"

# Strategy family registry
STRATEGY_FAMILIES = [
    "time_series_momentum",
    "cross_sectional_momentum",
    "mean_reversion",
    "volatility_breakout",
    "volatility_expansion_contraction",
    "order_flow_imbalance",
    "liquidity_imbalance",
    "vwap_deviation_reversion",
    "volume_profile_statistical",
    "cvd_divergence",
    "funding_basis",
    "open_interest_conditioned",
    "market_regime_conditioned",
    "multi_timeframe_statistical",
    "cross_asset_relative_value",
    "market_microstructure",
]


def run_experiment(
    strategy_family: str,
    *,
    dataset: list[dict],
    dataset_checksum: str,
    config: Optional[dict] = None,
    seed: int = 42,
    train_frac: float = 0.60,
    val_frac: float = 0.20,
    purge_bars: int = 5,
    embargo_bars: int = 5,
    evaluate_fn: Optional[Callable[[dict], dict]] = None,
) -> dict:
    """Run a single alpha experiment for a given strategy family.

    Returns an experiment record with metrics, reproducibility info, and provenance.
    """
    from .validation import chronological_split, purged_walk_forward_splits

    cfg = dict(config or {})
    n = len(dataset)
    if n < 50:
        return {
            "ok": False,
            "reason": "INSUFFICIENT_DATA",
            "strategy_family": strategy_family,
            "samples": n,
        }

    splits = chronological_split(
        n_samples=n,
        train_frac=train_frac,
        val_frac=val_frac,
        purge_bars=purge_bars,
        embargo_bars=embargo_bars,
    )

    train_idx = splits["train"]
    val_idx = splits["val"]
    test_idx = splits["test"]

    if len(train_idx) < 20 or len(test_idx) < 10:
        return {
            "ok": False,
            "reason": "SPLIT_TOO_SMALL",
            "strategy_family": strategy_family,
        }

    # Walk-forward folds
    wf_folds = purged_walk_forward_splits(
        n_samples=n,
        n_folds=4,
        min_train_bars=40,
        purge_bars=purge_bars,
        embargo_bars=embargo_bars,
        expanding=True,
    )

    # Evaluate using the provided function or a default placeholder
    eval_results: dict = {}
    if evaluate_fn is not None:
        try:
            eval_results = evaluate_fn({
                "train_idx": train_idx,
                "val_idx": val_idx,
                "test_idx": test_idx,
                "dataset": dataset,
                "config": cfg,
                "seed": seed,
                "walk_forward_folds": wf_folds,
            })
        except Exception as e:
            eval_results = {"error": str(e)}

    # Build experiment record
    record: dict = {
        "experiment_id": f"exp-{hashlib.sha256(json.dumps({'family': strategy_family, 'seed': seed, 'dataset': dataset_checksum}, sort_keys=True).encode()).hexdigest()[:12]}",
        "alpha_engine_version": ALPHA_ENGINE_VERSION,
        "strategy_family": strategy_family,
        "dataset_checksum": dataset_checksum,
        "config": cfg,
        "seed": seed,
        "train_period": {
            "start_idx": train_idx[0] if train_idx else None,
            "end_idx": train_idx[-1] if train_idx else None,
            "count": len(train_idx),
        },
        "val_period": {
            "start_idx": val_idx[0] if val_idx else None,
            "end_idx": val_idx[-1] if val_idx else None,
            "count": len(val_idx),
        },
        "test_period": {
            "start_idx": test_idx[0] if test_idx else None,
            "end_idx": test_idx[-1] if test_idx else None,
            "count": len(test_idx),
        },
        "walk_forward_folds": len(wf_folds),
        "eval_results": eval_results,
        "timestamp_ms": now_ms(),
        "execution_authority": "NONE (research only)",
        "provenance": make_provenance(
            venue="RESEARCH",
            symbol="MULTI",
            source=f"alpha_experiment_{strategy_family}",
            data_quality="OK",
            data_mode=ExecutionMode.HISTORICAL,
            calc_version=ALPHA_ENGINE_VERSION,
        ),
    }

    return {"ok": True, "record": record}


def run_strategy_family_sweep(
    *,
    dataset: list[dict],
    dataset_checksum: str,
    seed: int = 42,
    families: Optional[Sequence[str]] = None,
) -> dict:
    """Run experiments across all strategy families.

    Returns a summary with per-family results and overall experiment count.
    """
    if families is None:
        families = STRATEGY_FAMILIES

    results: List[dict] = []
    for family in families:
        result = run_experiment(
            strategy_family=family,
            dataset=dataset,
            dataset_checksum=dataset_checksum,
            seed=seed,
        )
        results.append(result)

    return {
        "ok": True,
        "alpha_engine_version": ALPHA_ENGINE_VERSION,
        "total_experiments": len(results),
        "successful_experiments": sum(1 for r in results if r.get("ok")),
        "families_tested": [r.get("strategy_family") for r in results],
        "results": results,
        "timestamp_ms": now_ms(),
    }


def save_experiment_record(record: dict, experiment_dir: Optional[Path] = None) -> dict:
    """Persist an experiment record to disk for reproducibility."""
    root = Path(experiment_dir or EXPERIMENT_DIR)
    root.mkdir(parents=True, exist_ok=True)
    exp_id = record.get("experiment_id", "unknown")
    path = root / f"experiment-{exp_id}.json"
    path.write_text(json.dumps(record, indent=2, sort_keys=True, default=str), encoding="utf-8")
    return {"ok": True, "path": str(path)}


def load_experiment_record(experiment_id: str, experiment_dir: Optional[Path] = None) -> Optional[dict]:
    """Load an experiment record from disk."""
    root = Path(experiment_dir or EXPERIMENT_DIR)
    path = root / f"experiment-{experiment_id}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def list_experiments(experiment_dir: Optional[Path] = None) -> List[dict]:
    """List all experiment records."""
    root = Path(experiment_dir or EXPERIMENT_DIR)
    if not root.exists():
        return []
    records = []
    for fp in sorted(root.glob("experiment-*.json")):
        try:
            records.append(json.loads(fp.read_text(encoding="utf-8")))
        except Exception:
            continue
    return records


__all__ = [
    "run_experiment",
    "run_strategy_family_sweep",
    "save_experiment_record",
    "load_experiment_record",
    "list_experiments",
    "STRATEGY_FAMILIES",
    "ALPHA_ENGINE_VERSION",
]
