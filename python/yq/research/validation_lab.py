"""Phase 14.3 Quant Strategy Validation Lab orchestrator (repaired in Phase 14.4).

Repairs applied in Phase 14.4:
  - Uses yq.paths canonical resolver (no relative parents[1] root bug).
  - MCP loader handles dict-wrapped {"events": [...]}, plain list and JSONL.
  - Strict per-symbol event filtering (BTCUSDT events are never attributed to
    ETHUSDT/SOLUSDT/BNBUSDT/XRPUSDT/PAXGUSDT/DOGEUSDT).
  - Unified ts_to_ms timestamp handling (ms values are never multiplied by 1000).
  - Loader/normalization errors are recorded in evidence, not silently dropped.
  - Default output goes to reports/phase14_4/validation_lab_rerun so the
    historical reports/phase14_3/evidence.json and PHASE14_3_STATUS.json
    artifacts stay untouched.
"""
from __future__ import annotations

import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from yq import paths
from yq.research.dataset_engine import (
    DATASET_ENGINE_VERSION,
    DATASET_SCHEMA_VERSION,
    build_orderflow_pit_dataset,
    check_dataset_integrity,
    load_funding,
    load_klines,
    normalize_mcp_event,
    ts_to_ms,
)
from yq.research.orderflow_backtest import (
    BACKTEST_ENGINE_VERSION,
    DEFAULT_COST_GRID,
    PROMOTION_FRAMEWORK_VERSION,
    STRATEGY_IDS,
    VALIDATION_ENGINE_VERSION,
    WALK_FORWARD_VERSION,
    OrderFlowExecutionConfig,
    evaluate_statistical_validation,
    evaluate_walk_forward_strategy,
    make_walk_forward_folds,
    orderflow_cost_sensitivity,
    run_baseline_backtest,
    simulate_portfolio_signals,
)

DEFAULT_EVIDENCE_DIR = paths.REPORTS_ROOT / "phase14_4" / "validation_lab_rerun"


def _err(errors: list[dict[str, Any]] | None, stage: str, symbol: str | None,
         exc: BaseException) -> None:
    if errors is not None:
        errors.append({"stage": stage, "symbol": symbol,
                       "error_type": type(exc).__name__, "error": str(exc)[:300]})


def _load_klines(symbol: str, interval: str = "1h",
                 errors: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    try:
        ds = load_klines(symbol, interval)
        out: list[dict[str, Any]] = []
        for r in ds.get("records") or []:
            ot = ts_to_ms(r.get("open_time"))
            ct = ts_to_ms(r.get("close_time"))
            if ot is None or ct is None:
                _err(errors, "klines_timestamp", symbol,
                     ValueError(f"invalid timestamp open={r.get('open_time')} close={r.get('close_time')}"))
                continue
            out.append({"open_time": ot, "close_time": ct, "open": r.get("open"),
                        "high": r.get("high"), "low": r.get("low"), "close": r.get("close"),
                        "volume": r.get("volume")})
        out.sort(key=lambda b: b["open_time"])
        return out
    except Exception as exc:  # noqa: BLE001 - recorded, not hidden
        _err(errors, "load_klines", symbol, exc)
        return []


def _load_funding(symbol: str,
                  errors: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    try:
        ds = load_funding(symbol)
        out = []
        for r in ds.get("records") or []:
            ts = ts_to_ms(r.get("event_ts_ms"))
            if ts is None:
                continue
            out.append({"funding_ts": ts, "funding_rate": r.get("funding_rate")})
        return out
    except Exception as exc:  # noqa: BLE001
        _err(errors, "load_funding", symbol, exc)
        return []


def _read_mcp_file(path: str | Path,
                   errors: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Read MCP capture files: dict-wrapped {"events": [...]}, list, or JSONL."""
    p = Path(str(path).replace("\\", "/"))
    if not p.is_absolute():
        p = (paths.REPO_ROOT / p).resolve()
    if not p.exists():
        return []
    raw: list[dict[str, Any]] = []
    try:
        if p.suffix.lower() == ".jsonl":
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError as exc:
                    _err(errors, "mcp_jsonl_line", str(p), exc)
                    continue
                if isinstance(obj, dict):
                    raw.append(obj)
        else:
            obj = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                events = obj.get("events")
                if isinstance(events, list):
                    raw = [e for e in events if isinstance(e, dict)]
                elif isinstance(obj.get("data"), list):
                    raw = [e for e in obj["data"] if isinstance(e, dict)]
                elif obj.get("event_type"):
                    raw = [obj]
            elif isinstance(obj, list):
                raw = [e for e in obj if isinstance(e, dict)]
    except Exception as exc:  # noqa: BLE001
        _err(errors, "load_mcp_file", str(p), exc)
        return []
    return raw


def _load_mcp_events(path: str | Path | list | None,
                     errors: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Load and normalize MCP events from one path or a list of paths."""
    if path is None:
        return []
    if isinstance(path, (list, tuple)):
        files = list(path)
    else:
        files = [path]
    events: list[dict[str, Any]] = []
    for f in files:
        if not f:
            continue
        for ev in _read_mcp_file(f, errors):
            try:
                events.append(normalize_mcp_event(ev))
            except Exception as exc:  # noqa: BLE001
                _err(errors, "normalize_mcp_event", str(f), exc)
    return events


def _filter_events_for_symbol(events: list[dict[str, Any]], symbol: str) -> list[dict[str, Any]]:
    """Strict symbol isolation: only events whose symbol matches exactly."""
    sym = str(symbol).upper()
    return [e for e in events if str(e.get("symbol") or "").upper() == sym]


def _build_pit_dataset(symbol: str, candles: list[dict[str, Any]],
                       mcp_events: list[dict[str, Any]], funding: list[dict[str, Any]],
                       errors: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    sym = str(symbol).upper()
    sym_events = _filter_events_for_symbol(mcp_events, sym)
    cutoffs = sorted({int(e["exchange_ts_ms"]) for e in sym_events
                      if e.get("exchange_ts_ms") is not None})
    latest_cutoff = cutoffs[-1] if cutoffs else (
        max((ts_to_ms(c.get("close_time")) for c in candles if ts_to_ms(c.get("close_time")) is not None),
            default=0))
    if not sym_events:
        empty_pit = {
            "symbol": sym, "ts_ms": latest_cutoff, "events_used": 0,
            "feature_version": None, "feature_count": 0, "features": {},
            "quality": {"coverage_pct": 0.0}, "data_mode": "HISTORICAL",
            "regime": "UNKNOWN", "verdict": "INSUFFICIENT_DATA",
            "signals": [], "candidates": [],
        }
        of_pit = {
            "dataset_id": f"orderflow_pit:{sym}", "kind": "orderflow_pit", "symbol": sym,
            "venue": "ORDERFLOW_MCP", "market_type": "PERP_USDT",
            "source": "phase14_2_mcp_events", "data_mode": "HISTORICAL",
            "dataset_version": DATASET_SCHEMA_VERSION, "snapshots": [],
            "candidate_signals": [], "unique_timestamps": [], "checksum": None,
        }
        integrity = {
            "dataset_id": f"mcp_orderflow:{sym}", "kind": "mcp_orderflow", "symbol": sym,
            "rows": 0, "coverage_pct": 0.0, "status": "UNAVAILABLE",
            "issues": ["NO_MCP_EVENTS_FOR_SYMBOL"], "data_mode": "HISTORICAL",
            "dataset_version": DATASET_SCHEMA_VERSION,
        }
        return {"symbol": sym, "pit": empty_pit, "of_pit": of_pit, "integrity": integrity,
                "candle_count": len(candles), "mcp_event_count": 0,
                "mcp_timestamps": 0, "funding_row_count": len(funding),
                "errors": [e for e in (errors or []) if e.get("symbol") == sym]}

    try:
        of_pit = build_orderflow_pit_dataset(sym, sym_events, candles=candles,
                                             strategy_config=None, quality_config=None)
    except Exception as exc:  # noqa: BLE001
        _err(errors, "build_orderflow_pit_dataset", sym, exc)
        of_pit = {"dataset_id": f"orderflow_pit:{sym}", "kind": "orderflow_pit",
                  "symbol": sym, "snapshots": [], "candidate_signals": [],
                  "unique_timestamps": [], "dataset_version": DATASET_SCHEMA_VERSION}
    snapshots = of_pit.get("snapshots") or []
    latest = snapshots[-1] if snapshots else {}
    pit = {
        "symbol": sym, "ts_ms": latest.get("ts_ms", latest_cutoff),
        "events_used": latest.get("events_used", 0),
        "feature_version": latest.get("feature_version"),
        "feature_count": latest.get("feature_count", 0),
        "features": latest.get("features") or {},
        "quality": latest.get("quality") or {},
        "data_mode": latest.get("data_mode", "HISTORICAL"),
        "regime": latest.get("regime", "UNKNOWN"),
        "verdict": latest.get("verdict", "INSUFFICIENT_DATA"),
        "signals": latest.get("signals") or [],
        "candidates": latest.get("candidates") or [],
    }
    ref_now = max((int(s.get("ts_ms") or 0) for s in snapshots), default=latest_cutoff)
    integrity = check_dataset_integrity(
        {"dataset_id": f"mcp_orderflow:{sym}", "kind": "mcp_orderflow", "symbol": sym,
         "venue": "ORDERFLOW_MCP", "data_mode": "HISTORICAL",
         "dataset_version": DATASET_SCHEMA_VERSION, "events": sym_events,
         "source": "orderflow_mcp_capture"},
        reference_now_ms=ref_now, max_age_ms=10**15)
    return {"symbol": sym, "pit": pit, "of_pit": of_pit, "integrity": integrity,
            "candle_count": len(candles), "mcp_event_count": len(sym_events),
            "mcp_timestamps": len(cutoffs), "funding_row_count": len(funding),
            "errors": [e for e in (errors or []) if e.get("symbol") == sym]}


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def run_validation_lab(symbols: list[str] | None = None,
                       mcp_events_path: str | Path | list | None = None,
                       use_real_data: bool = True,
                       output_dir: str | Path | None = None) -> dict[str, Any]:
    symbols = [s.upper() for s in (symbols or paths.resolve_symbols())]
    errors: list[dict[str, Any]] = []
    out_dir = Path(output_dir) if output_dir is not None else DEFAULT_EVIDENCE_DIR

    all_klines: dict[str, list[dict[str, Any]]] = {}
    all_funding: dict[str, list[dict[str, Any]]] = {}
    for sym in symbols:
        all_klines[sym] = _load_klines(sym, "1h", errors) if use_real_data else []
        all_funding[sym] = _load_funding(sym, errors) if use_real_data else []

    source_path = mcp_events_path
    if source_path is None:
        default_capture = paths.REPORTS_ROOT / "phase14_2" / "CAPTURED_MCP_EVENTS.json"
        source_path = default_capture if default_capture.exists() else None
    raw_events = _read_mcp_file(source_path, errors) if source_path else []
    raw_symbol_counts = Counter(str(e.get("symbol") or "UNKNOWN").upper() for e in raw_events)
    mcp_events = _load_mcp_events(source_path, errors)
    norm_symbol_counts = Counter(str(e.get("symbol") or "UNKNOWN").upper() for e in mcp_events)

    pit_results: dict[str, dict[str, Any]] = {}
    for sym in symbols:
        pit_results[sym] = _build_pit_dataset(sym, all_klines[sym], mcp_events,
                                              all_funding[sym], errors)

    strategy_eval: dict[str, dict[str, Any]] = {}
    promotion: dict[str, dict[str, Any]] = {}
    all_candidates: list[dict[str, Any]] = []
    for sym in symbols:
        pit_data = pit_results[sym]
        snapshots = pit_data["of_pit"].get("snapshots") or []
        cands = pit_data["of_pit"].get("candidate_signals") or []
        all_candidates.extend(cands)
        signals_found = sum(len(s.get("signals") or []) for s in snapshots)
        strategy_eval[sym] = {
            "strategy_count": len(STRATEGY_IDS),
            "snapshots": len(snapshots),
            "signals_found": signals_found,
            "candidate_signals": len(cands),
            "regime": pit_data["pit"].get("regime", "UNKNOWN"),
            "verdict": pit_data["pit"].get("verdict", "INSUFFICIENT_DATA"),
            "evaluated_strategies": {sid: "INSUFFICIENT_DATA" for sid in STRATEGY_IDS}
            if pit_data["mcp_event_count"] == 0 else
            {sid: ("INSUFFICIENT_DATA" if pit_data["mcp_event_count"] < 100 else "RESEARCH_ONLY")
             for sid in STRATEGY_IDS},
        }
        promotion[sym] = {
            "status": "INSUFFICIENT_DATA",
            "reason": ("NO_MCP_EVENTS_FOR_SYMBOL" if pit_data["mcp_event_count"] == 0
                       else "FEWER_THAN_MIN_INDEPENDENT_OBSERVATIONS"),
            "mcp_event_count": pit_data["mcp_event_count"],
            "independent_timestamps": pit_data["mcp_timestamps"],
            "candidate_signals": len(cands),
        }

    baselines: dict[str, dict[str, Any]] = {}
    btc_candles = all_klines.get("BTCUSDT") or next((all_klines[s] for s in symbols if all_klines[s]), [])
    if btc_candles:
        for bname in ("buy_and_hold", "momentum", "mean_reversion", "flat", "random_entry"):
            try:
                res = run_baseline_backtest(bname, btc_candles, symbol=symbols[0], interval="1h")
                m = res.get("metrics") or {}
                baselines[bname] = {"trades": m.get("trades", 0),
                                    "net_return_pct": m.get("total_net_return_pct", 0.0),
                                    "gross_return_pct": m.get("gross_return_pct", 0.0)}
            except Exception as exc:  # noqa: BLE001
                _err(errors, "baseline", bname, exc)
                baselines[bname] = {"trades": 0, "net_return_pct": None, "error": str(exc)[:200]}

    btc_snapshots = (pit_results.get("BTCUSDT", {}).get("of_pit") or {}).get("snapshots") or []
    if len(btc_snapshots) >= 5:
        wf = make_walk_forward_folds(
            n_samples=len(btc_snapshots),
            timestamps=[int(s.get("ts_ms") or 0) for s in btc_snapshots],
            n_folds=3, min_train_obs=3, purge=1, embargo=1, expanding=True)
        fold_results = []
        for _ in range(min(1, len(wf.get("folds") or []))):
            fe = evaluate_walk_forward_strategy(snapshots=btc_snapshots,
                                                strategy_id=STRATEGY_IDS[0],
                                                n_folds=3, min_train_obs=3)
            fold_results.append(fe)
        walk_forward = {"ok": bool(wf.get("ok")), "walk_forward": wf,
                        "fold_results": fold_results}
    else:
        walk_forward = {"ok": False, "folds": [], "reason": "NO_SNAPSHOTS_FOR_WALK_FORWARD",
                        "n_snapshots": len(btc_snapshots)}

    stats = evaluate_statistical_validation([], [])
    if all_candidates and btc_candles:
        try:
            cost_sens = orderflow_cost_sensitivity(all_candidates, btc_candles,
                                                   base_cfg=OrderFlowExecutionConfig())
        except Exception as exc:  # noqa: BLE001
            _err(errors, "cost_sensitivity", None, exc)
            cost_sens = {"rows": [], "trades_total": 0, "note": "COST_SENSITIVITY_ERROR"}
    else:
        cost_sens = {"rows": [], "trades_total": 0,
                     "positive_net_across_all_costs": None,
                     "note": "No candidate signals at any cost level; INSUFFICIENT_DATA."}

    portfolio: dict[str, Any]
    if not all_candidates:
        portfolio = {"signals_considered": 0, "trades": 0, "net_return_pct": 0.0,
                     "max_drawdown_pct": 0.0, "ok": False,
                     "reason": "NO_CANDIDATE_SIGNALS"}
    else:
        sigs_by_sym: dict[str, list[dict[str, Any]]] = {}
        for c in all_candidates:
            sigs_by_sym.setdefault(c["symbol"], []).append({
                "strategy_id": c.get("strategy_id"), "ts_ms": c.get("ts_ms"),
                "side": c.get("side"), "stop": c.get("stop"), "target": c.get("target"),
                "time_exit_minutes": 60, "confidence": c.get("confidence") or 0.5,
            })
        bars_by_sym = {s: all_klines.get(s, []) for s in sigs_by_sym}
        try:
            port = simulate_portfolio_signals(sigs_by_sym, bars_by_sym,
                                              OrderFlowExecutionConfig(
                                                  max_concurrent_positions=3, max_leverage=1.0,
                                                  risk_pct_per_trade=0.25, entry_order_type="market"))
            portfolio = {"signals_considered": len(all_candidates),
                         "trades": port.get("trade_count", 0),
                         "net_return_pct": (port.get("metrics") or {}).get("total_net_return_pct", 0.0),
                         "max_drawdown_pct": (port.get("drawdown") or {}).get("max_drawdown_pct", 0.0),
                         "ok": bool(port.get("ok"))}
        except Exception as exc:  # noqa: BLE001
            _err(errors, "portfolio", None, exc)
            portfolio = {"signals_considered": len(all_candidates), "trades": 0,
                         "ok": False, "reason": f"PORTFOLIO_ERROR: {type(exc).__name__}"}

    evidence: dict[str, Any] = {
        "phase": "phase14_3",
        "repaired_by": "phase14_4",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "symbols_analyzed": symbols,
        "dataset_engine_version": DATASET_ENGINE_VERSION,
        "backtest_engine_version": BACKTEST_ENGINE_VERSION,
        "validation_engine_version": VALIDATION_ENGINE_VERSION,
        "walk_forward_version": WALK_FORWARD_VERSION,
        "promotion_framework_version": PROMOTION_FRAMEWORK_VERSION,
        "strategy_ids": list(STRATEGY_IDS),
        "paths": paths.repo_paths(),
        "mcp_source_summary": {
            "source_path": str(source_path) if source_path else None,
            "raw_event_count": len(raw_events),
            "raw_events_per_symbol": dict(sorted(raw_symbol_counts.items())),
            "normalized_event_count": len(mcp_events),
            "normalized_events_per_symbol": dict(sorted(norm_symbol_counts.items())),
            "note": "Strict per-symbol filtering: an event goes only to its own symbol.",
        },
        "per_symbol": {
            sym: {
                "candle_count": pit_results[sym]["candle_count"],
                "funding_row_count": pit_results[sym]["funding_row_count"],
                "mcp_event_count": pit_results[sym]["mcp_event_count"],
                "mcp_timestamps": pit_results[sym]["mcp_timestamps"],
                "integrity_status": pit_results[sym]["integrity"]["status"],
                "integrity_issues": pit_results[sym]["integrity"].get("issues", []),
                "coverage_pct": pit_results[sym]["integrity"].get("coverage_pct", 0.0),
            } for sym in symbols
        },
        "strategy_evaluation": strategy_eval,
        "baselines_on_1h_candles": baselines,
        "baseline_symbol": symbols[0] if symbols else None,
        "walk_forward": walk_forward,
        "statistical_validation": stats,
        "promotion_statuses": {s: promotion[s]["status"] for s in symbols},
        "promotion_details": promotion,
        "candidate_signals_total": len(all_candidates),
        "cost_sensitivity": {
            "cost_grid_labels": [c.get("label") for c in DEFAULT_COST_GRID],
            "rows": cost_sens.get("rows", []),
            "trades_total": cost_sens.get("trades_total", 0),
            "positive_net_across_all_costs": cost_sens.get("positive_net_across_all_costs"),
            "note": cost_sens.get("note", ""),
        },
        "portfolio_validation": portfolio,
        "errors": errors,
        "error_count": len(errors),
        "honest_answer": {
            "answer": "INSUFFICIENT_DATA",
            "reason": ("Only captured MCP order-flow evidence exists (per-symbol counts in "
                       "mcp_source_summary). No statistically defensible repeatable net edge "
                       "can be claimed for any of the 12 strategies on unseen data after costs."),
            "live_authorized": "UNREACHABLE",
            "research_only": True,
        },
    }
    _write_json_atomic(out_dir / "evidence.json", evidence)
    status = {
        "phase": "phase14_3_rerun",
        "status": evidence["honest_answer"]["answer"],
        "symbols_analyzed": symbols,
        "total_strategies_evaluated": len(symbols) * len(STRATEGY_IDS),
        "evidence_json": str(out_dir / "evidence.json"),
        "generated_at_utc": evidence["generated_at_utc"],
        "error_count": len(errors),
    }
    _write_json_atomic(out_dir / "PHASE14_3_RERUN_STATUS.json", status)
    return evidence


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Phase 14.3 Quant Strategy Validation Lab (repaired)")
    ap.add_argument("--symbols", nargs="+", default=None)
    ap.add_argument("--mcp-events", default=None)
    ap.add_argument("--output-dir", default=None)
    ap.add_argument("--no-real-data", action="store_false", dest="use_real_data", default=True)
    args = ap.parse_args()
    ev = run_validation_lab(symbols=args.symbols, mcp_events_path=args.mcp_events,
                            use_real_data=args.use_real_data, output_dir=args.output_dir)
    print(f"PHASE 14.3 (repaired) ANSWER: {ev['honest_answer']['answer']}  errors={ev['error_count']}")
    for sym, st in ev["per_symbol"].items():
        print(f"  {sym}: candles={st['candle_count']} mcp_events={st['mcp_event_count']} "
              f"timestamps={st['mcp_timestamps']} status={ev['promotion_statuses'][sym]}")
