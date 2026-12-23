"""Phase 6 Research Module Tests.

Tests for data ingestion, quality scoring, promotion framework, and alpha engine.
All tests are deterministic and use real normalized parquet data.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from yq.research.data_ingestion import (
    read_norm_events,
    check_missing_candles,
    check_duplicate_records,
    check_out_of_order,
    compute_data_quality_score,
    generate_dataset_manifest,
    load_trade_candles_1m,
    load_midpoint_series,
    load_candles_1m,
    compute_dataset_checksum,
)
from yq.research.promotion import (
    evaluate_promotion,
    create_strategy_record,
    save_strategy_record,
    load_strategy_record,
    list_strategy_records,
    LIFECYCLE_STAGES,
    PROMOTION_GATES,
)
from yq.research.alpha_engine import (
    run_experiment,
    run_strategy_family_sweep,
    save_experiment_record,
    load_experiment_record,
    list_experiments,
    STRATEGY_FAMILIES,
    ALPHA_ENGINE_VERSION,
)

# Phase 14.2 test-design fix: these tests used to depend on whichever local
# normalized dataset existed on the developer machine. They now run against a
# deterministic, generated parquet fixture written to a temporary directory.
PHASE6_FIXTURE_DATE = "2026-12-21"


@pytest.fixture(scope="module")
def _phase6_norm_base(tmp_path_factory):
    """Build a deterministic normalized parquet fixture (BBO + TRADE, BTCUSDT)."""
    import pandas as pd

    base = tmp_path_factory.mktemp("phase6_norm")
    start_ms = 1_798_000_000_000  # fixed timestamp, independent of wall clock
    for event_type in ("BBO", "TRADE"):
        rows = []
        for minute in range(8):
            ts = start_ms + minute * 60_000 + 1_000
            for j in range(2):
                t = ts + j * 500
                if event_type == "BBO":
                    bid = 100.0 + minute + j * 0.1
                    payload = {"bid_px": bid, "ask_px": round(bid + 0.2, 6), "bid_sz": 1.0, "ask_sz": 1.0}
                else:
                    payload = {"px": 100.0 + minute + j * 0.1, "qty": 1.5 * (minute + 1),
                               "aggressor": "BUY" if j == 0 else "SELL"}
                rows.append({
                    "schema_version": "0.2.0", "event_type": event_type,
                    "venue": "BINANCE", "symbol": "BTCUSDT",
                    "stream": "fixture", "ingest_seq": minute * 2 + j,
                    "exchange_ts_ms": t, "receive_ts_ms": t + 5,
                    "payload_json": json.dumps(payload, sort_keys=True),
                    "raw_json": json.dumps(payload, sort_keys=True), "error": None,
                })
        part = (base / f"event_type={event_type}" / "venue=BINANCE" / "symbol=BTCUSDT"
                / f"date={PHASE6_FIXTURE_DATE}")
        part.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows).to_parquet(part / "part-00000.parquet", index=False)
    return base


@pytest.fixture(autouse=True)
def _use_deterministic_phase6_dataset(_phase6_norm_base, monkeypatch):
    import yq.research.data_ingestion as di
    monkeypatch.setattr(di, "NORM_BASE", _phase6_norm_base)


# ---------------------------------------------------------------------------
# Data ingestion tests
# ---------------------------------------------------------------------------

def test_read_norm_events_bbo():
    events = read_norm_events(venue="BINANCE", symbol="BTCUSDT", event_type="BBO", date_parts=[PHASE6_FIXTURE_DATE])
    assert isinstance(events, list)
    assert len(events) > 0
    assert all(e.get("symbol") == "BTCUSDT" for e in events)
    assert all(e.get("event_type") == "BBO" for e in events)


def test_read_norm_events_trade():
    events = read_norm_events(venue="BINANCE", symbol="BTCUSDT", event_type="TRADE", date_parts=[PHASE6_FIXTURE_DATE])
    assert isinstance(events, list)
    assert len(events) > 0
    assert all(e.get("symbol") == "BTCUSDT" for e in events)
    assert all(e.get("event_type") == "TRADE" for e in events)


def test_read_norm_events_empty():
    events = read_norm_events(venue="BINANCE", symbol="BTCUSDT", event_type="BBO", date_parts=["2020-01-01"])
    assert events == []


def test_check_duplicate_records():
    events = read_norm_events(venue="BINANCE", symbol="BTCUSDT", event_type="BBO", date_parts=[PHASE6_FIXTURE_DATE])
    result = check_duplicate_records(events, symbol="BTCUSDT", event_type="BBO")
    assert "duplicate_count" in result
    assert "total_records" in result
    assert "unique_timestamps" in result
    assert result["total_records"] == len(events)
    assert result["unique_timestamps"] <= result["total_records"]


def test_check_out_of_order():
    events = read_norm_events(venue="BINANCE", symbol="BTCUSDT", event_type="BBO", date_parts=[PHASE6_FIXTURE_DATE])
    result = check_out_of_order(events, symbol="BTCUSDT", event_type="BBO")
    assert "out_of_order_count" in result
    assert "total" in result
    assert result["total"] == len(events)


def test_check_missing_candles():
    events = read_norm_events(venue="BINANCE", symbol="BTCUSDT", event_type="BBO", date_parts=[PHASE6_FIXTURE_DATE])
    result = check_missing_candles(events, symbol="BTCUSDT", event_type="BBO")
    assert "missing_count" in result
    assert "total_observed" in result
    assert "data_coverage_pct" in result
    assert result["total_observed"] == len(events)


def test_compute_data_quality_score():
    events = read_norm_events(venue="BINANCE", symbol="BTCUSDT", event_type="BBO", date_parts=[PHASE6_FIXTURE_DATE])
    result = compute_data_quality_score(events, symbol="BTCUSDT")
    assert "overall_score" in result
    assert 0.0 <= result["overall_score"] <= 1.0
    assert "details" in result
    assert "duplicate_count" in result["details"]


def test_load_trade_candles_1m():
    candles = load_trade_candles_1m(symbol="BTCUSDT", venue="BINANCE", date=PHASE6_FIXTURE_DATE)
    assert candles is not None
    assert isinstance(candles, list)
    assert len(candles) > 0
    for c in candles:
        assert "open_time" in c
        assert "open" in c
        assert "high" in c
        assert "low" in c
        assert "close" in c
        assert "volume" in c
        assert c["volume"] >= 0  # volume from real trades
        assert c["high"] >= c["low"]


def test_load_trade_candles_1m_has_volume():
    """Verify that trade candles have real volume (not zero like BBO candles)."""
    candles = load_trade_candles_1m(symbol="BTCUSDT", venue="BINANCE", date=PHASE6_FIXTURE_DATE)
    assert candles is not None
    assert any(c["volume"] > 0 for c in candles)


def test_load_midpoint_series():
    midpoints = load_midpoint_series(symbol="BTCUSDT", venue="BINANCE", date=PHASE6_FIXTURE_DATE)
    assert midpoints is not None
    assert isinstance(midpoints, list)
    assert len(midpoints) > 0
    for m in midpoints:
        assert "open_time" in m
        assert "midpoint" in m


def test_load_candles_1m_deprecated():
    """BBO-derived candles should have volume=0 (no real volume)."""
    candles = load_candles_1m(symbol="BTCUSDT", venue="BINANCE", date=PHASE6_FIXTURE_DATE)
    assert candles is not None
    assert isinstance(candles, list)
    assert len(candles) > 0
    # BBO candles have volume=0 since BBO has no volume concept
    for c in candles:
        assert c["volume"] == 0


def test_compute_dataset_checksum():
    events = read_norm_events(venue="BINANCE", symbol="BTCUSDT", event_type="TRADE", date_parts=[PHASE6_FIXTURE_DATE])
    clean = [{k: v for k, v in e.items() if k not in ("raw_json", "error")} for e in events]
    checksum = compute_dataset_checksum(clean)
    assert isinstance(checksum, str)
    assert len(checksum) == 64  # SHA-256 hex string


def test_generate_dataset_manifest():
    manifest = generate_dataset_manifest(
        venue="BINANCE",
        symbols=["BTCUSDT"],
        event_types=["BBO", "TRADE"],
        date_range=(PHASE6_FIXTURE_DATE, PHASE6_FIXTURE_DATE),
    )
    assert "schema_version" in manifest
    assert "venue" in manifest
    assert "datasets" in manifest
    assert len(manifest["datasets"]) == 1
    ds = manifest["datasets"][0]
    assert ds["symbol"] == "BTCUSDT"
    assert "checksum" in ds
    assert "data_quality_score" in ds


# ---------------------------------------------------------------------------
# Promotion framework tests
# ---------------------------------------------------------------------------

def test_evaluate_promotion_hold():
    result = evaluate_promotion(
        strategy_id="test_strategy",
        current_stage="EXPERIMENTAL",
        evidence={
            "trades": 5,
            "sharpe": 0.3,
            "win_rate": 0.35,
            "max_drawdown_pct": 40.0,
            "confidence": 0.3,
            "net_positive": False,
        },
    )
    assert result["decision"] == "HOLD"
    assert len(result["blockers"]) > 0


def test_evaluate_promotion_promote():
    result = evaluate_promotion(
        strategy_id="test_strategy",
        current_stage="EXPERIMENTAL",
        evidence={
            "trades": 50,
            "sharpe": 1.0,
            "win_rate": 0.5,
            "max_drawdown_pct": 15.0,
            "confidence": 0.6,
            "net_positive": True,
            "oos_trades": 0,
            "expectancy": 0.1,
        },
    )
    assert result["decision"] == "PROMOTE"
    assert result["next_stage"] == "RESEARCH_VALIDATED"


def test_evaluate_promotion_win_rate_only_blocked():
    result = evaluate_promotion(
        strategy_id="test_strategy",
        current_stage="EXPERIMENTAL",
        evidence={
            "trades": 50,
            "sharpe": 1.0,
            "win_rate": 0.80,
            "max_drawdown_pct": 15.0,
            "confidence": 0.6,
            "net_positive": True,
            "high_win_rate_only": True,
        },
    )
    assert result["decision"] == "HOLD"
    assert "WIN_RATE_ALONE_INSUFFICIENT" in result["blockers"]


def test_evaluate_promotion_invalid_stage():
    result = evaluate_promotion(
        strategy_id="test_strategy",
        current_stage="INVALID_STAGE",
        evidence={},
    )
    assert result["decision"] == "REJECT"
    assert "INVALID_STAGE" in result["reason"]


def test_evaluate_promotion_final_stage():
    result = evaluate_promotion(
        strategy_id="test_strategy",
        current_stage="LIVE_READINESS_REVIEW",
        evidence={},
    )
    assert result["decision"] == "NO_FURTHER_PROMOTION"


def test_create_strategy_record():
    record = create_strategy_record(
        strategy_id="test_strategy",
        stage="EXPERIMENTAL",
        notes="Test record",
    )
    assert record["strategy_id"] == "test_strategy"
    assert record["stage"] == "EXPERIMENTAL"
    assert "created_at_ms" in record
    assert "promotion_version" in record


def test_save_and_load_strategy_record(tmp_path):
    record = create_strategy_record(
        strategy_id="test_strategy",
        stage="EXPERIMENTAL",
        notes="Test record",
    )
    save_strategy_record(record, registry_dir=tmp_path)
    loaded = load_strategy_record("test_strategy", registry_dir=tmp_path)
    assert loaded is not None
    assert loaded["strategy_id"] == "test_strategy"


def test_list_strategy_records(tmp_path):
    record = create_strategy_record(strategy_id="strat1", stage="EXPERIMENTAL")
    save_strategy_record(record, registry_dir=tmp_path)
    record2 = create_strategy_record(strategy_id="strat2", stage="EXPERIMENTAL")
    save_strategy_record(record2, registry_dir=tmp_path)
    records = list_strategy_records(registry_dir=tmp_path)
    assert len(records) == 2


def test_lifecycle_stages():
    assert len(LIFECYCLE_STAGES) == 6
    assert LIFECYCLE_STAGES[0] == "EXPERIMENTAL"
    assert LIFECYCLE_STAGES[-1] == "LIVE_READINESS_REVIEW"


def test_promotion_gates_configured():
    assert "EXPERIMENTAL->RESEARCH_VALIDATED" in PROMOTION_GATES
    gate = PROMOTION_GATES["EXPERIMENTAL->RESEARCH_VALIDATED"]
    assert "min_trades" in gate
    assert "require_net_positive" in gate


# ---------------------------------------------------------------------------
# Alpha engine tests
# ---------------------------------------------------------------------------

def test_run_experiment():
    events = read_norm_events(venue="BINANCE", symbol="BTCUSDT", event_type="BBO", date_parts=[PHASE6_FIXTURE_DATE])
    # Create a simple dataset
    dataset = [{"value": i} for i in range(100)]
    checksum = compute_dataset_checksum(dataset)
    result = run_experiment(
        strategy_family="time_series_momentum",
        dataset=dataset,
        dataset_checksum=checksum,
        seed=42,
    )
    assert result["ok"] is True
    assert "record" in result
    record = result["record"]
    assert record["strategy_family"] == "time_series_momentum"
    assert record["dataset_checksum"] == checksum
    assert record["seed"] == 42
    assert "experiment_id" in record


def test_run_experiment_insufficient_data():
    dataset = [{"value": i} for i in range(10)]
    checksum = compute_dataset_checksum(dataset)
    result = run_experiment(
        strategy_family="time_series_momentum",
        dataset=dataset,
        dataset_checksum=checksum,
        seed=42,
    )
    assert result["ok"] is False
    assert result["reason"] == "INSUFFICIENT_DATA"


def test_run_strategy_family_sweep():
    dataset = [{"value": i} for i in range(100)]
    checksum = compute_dataset_checksum(dataset)
    result = run_strategy_family_sweep(
        dataset=dataset,
        dataset_checksum=checksum,
        seed=42,
    )
    assert result["ok"] is True
    assert result["total_experiments"] == len(STRATEGY_FAMILIES)
    assert result["successful_experiments"] > 0
    assert len(result["results"]) == len(STRATEGY_FAMILIES)


def test_experiment_reproducibility():
    dataset = [{"value": i} for i in range(100)]
    checksum = compute_dataset_checksum(dataset)
    result1 = run_experiment(
        strategy_family="mean_reversion",
        dataset=dataset,
        dataset_checksum=checksum,
        seed=42,
    )
    result2 = run_experiment(
        strategy_family="mean_reversion",
        dataset=dataset,
        dataset_checksum=checksum,
        seed=42,
    )
    # Same seed + same data = same experiment_id
    assert result1["record"]["experiment_id"] == result2["record"]["experiment_id"]


def test_save_and_load_experiment(tmp_path):
    dataset = [{"value": i} for i in range(100)]
    checksum = compute_dataset_checksum(dataset)
    result = run_experiment(
        strategy_family="volatility_breakout",
        dataset=dataset,
        dataset_checksum=checksum,
        seed=42,
    )
    record = result["record"]
    save_experiment_record(record, experiment_dir=tmp_path)
    loaded = load_experiment_record(record["experiment_id"], experiment_dir=tmp_path)
    assert loaded is not None
    assert loaded["experiment_id"] == record["experiment_id"]


def test_list_experiments(tmp_path):
    dataset = [{"value": i} for i in range(100)]
    checksum = compute_dataset_checksum(dataset)
    result = run_experiment(
        strategy_family="cross_sectional_momentum",
        dataset=dataset,
        dataset_checksum=checksum,
        seed=42,
    )
    save_experiment_record(result["record"], experiment_dir=tmp_path)
    experiments = list_experiments(experiment_dir=tmp_path)
    assert len(experiments) == 1


def test_strategy_families_count():
    assert len(STRATEGY_FAMILIES) == 16


def test_alpha_engine_version():
    assert ALPHA_ENGINE_VERSION == "alpha_engine_v1"
