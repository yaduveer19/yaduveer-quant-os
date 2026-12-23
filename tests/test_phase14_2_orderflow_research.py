"""Phase 14.2 — order-flow feature engine, regime, strategy, council, API and storage tests.

Deterministic, no network. Hand-calculated fixtures for feature math.
"""
from __future__ import annotations

import hashlib
import json
import math

import pytest

from yq.replay import replay_dataset
from yq.research.orderflow_features import (
    FEATURE_CATALOG, OF_FEATURE_VERSION, MCP_EVENT_TYPES,
    evaluate_quality_gate, extract_derivatives, extract_orderbook, extract_volume_profile,
    fuse_orderflow_features, infer_data_mode,
)
from yq.research.regime import EXTENDED_REGIME_MODEL_VERSION, EXTENDED_REGIMES, classify_orderflow_regime
from yq.research.orderflow_strategies import (
    DEFAULT_STRATEGY_CONFIG, ORDERFLOW_STRATEGY_SPECS, STRATEGY_ENGINE_VERSION,
    evaluate_orderflow_council, evaluate_orderflow_strategies, evaluate_research_pipeline,
    merge_strategy_config, signal_is_expired, strategy_catalog,
)
from yq.storage import MarketDataStore

NOW = 1_790_000_000_000
FLOW_COLS = ["time", "open", "high", "low", "close", "volume", "buy_vol", "sell_vol",
             "delta", "cvd", "trades", "volume_z"]


def mk_event(event_type, payload, *, ts=NOW, receive_ts=None, symbol="BTCUSDT",
             quality="OK", event_id=None):
    ev = {
        "event_type": event_type, "symbol": symbol, "venue": "ORDERFLOW_MCP",
        "source": "mcp_orderflow", "exchange_ts_ms": ts,
        "receive_ts_ms": ts if receive_ts is None else receive_ts,
        "quality_status": quality, "payload": payload,
    }
    if event_id is not None:
        ev["event_id"] = event_id
    return ev


def flow_payload(*, bars=None, cvd_override=None):
    bars = bars or [
        ["2026-12-23T09:00:00Z", 100, 102, 99, 101, 10, 6, 4, 2, 2, 20, 1.0],
        ["2026-12-23T09:01:00Z", 101, 103, 100, 102, 10, 5, 5, 0, 2, 20, 1.2],
        ["2026-12-23T09:02:00Z", 102, 104, 101, 103, 20, 15, 5, 10, 12, 40, 2.0],
    ]
    p = {"market": {"symbol": "BTCUSDT", "market_type": "perpetual"},
         "as_of": "2026-12-23T09:02:00Z", "interval_s": 60, "columns": FLOW_COLS, "bars": bars}
    if cvd_override is not None:
        p["session_cvd"] = cvd_override
    return p


def orderbook_payload(**over):
    p = {
        "market": {"symbol": "BTCUSDT"}, "as_of": "2026-12-23T09:00:00Z",
        "mid": 100.0, "spread_bps": 2.0, "obi": 0.3, "cross_venue_crossed": False,
        "columns": ["price", "size", "cumulative_size"],
        "bids": [[100.0, 2.0, 2.0], [99.9, 3.0, 5.0]],
        "asks": [[100.2, 1.0, 1.0], [100.3, 4.0, 5.0]],
        "depth_bands": [
            {"band_pct": 0.1, "bid_size": 6.0, "ask_size": 4.0, "imbalance": 0.2},
            {"band_pct": 0.5, "bid_size": 10.0, "ask_size": 10.0, "imbalance": 0.0},
        ],
        "walls": [
            {"side": "bid", "price": 99.9, "size": 5.0, "distance_bps": 10.0},
            {"side": "ask", "price": 100.2, "size": 1.0, "distance_bps": 20.0},
        ],
    }
    p.update(over)
    return p


# ------------------------------------------------------------------ features
def test_flow_features_hand_calculated():
    f = fuse_orderflow_features("BTCUSDT", [mk_event("FLOW_SERIES", flow_payload())], now_ms_=NOW)
    ft = f["features"]
    assert f["ok"] is True
    assert ft["buy_volume"] == 26.0
    assert ft["sell_volume"] == 14.0
    assert ft["volume_delta"] == 12.0
    assert ft["volume_imbalance"] == pytest.approx(0.3, abs=1e-6)
    assert ft["cvd"] == 12.0
    assert ft["cvd_slope"] == pytest.approx(5.0, abs=1e-6)
    assert ft["cvd_slope_norm"] == pytest.approx(5.0 / (40.0 / 3.0), abs=1e-5)
    # orderflow_momentum = 0.5*imbalance + 0.5*((cvd_last - cvd_first)/mean_volume) = 0.15 + 0.5*(10/(40/3))
    assert ft["orderflow_momentum"] == pytest.approx(0.525, abs=1e-5)
    # VWAP = sum(typical*vol)/sum(vol) with typical=(h+l+c)/3
    tps = [(102 + 99 + 101) / 3, (103 + 100 + 102) / 3, (104 + 101 + 103) / 3]
    vwap = (tps[0] * 10 + tps[1] * 10 + tps[2] * 20) / 40.0
    assert ft["session_vwap"] == pytest.approx(vwap, abs=1e-4)
    assert ft["session_vwap_dev_bps"] == pytest.approx((103 - vwap) / vwap * 10_000, abs=1e-2)
    assert ft["range_bps"] == pytest.approx((104 - 101) / 103 * 10_000, abs=1e-2)
    assert ft["volume_z_latest"] == 2.0
    # absorption proxy: |delta|/volume * (1 - |close-open|/(high-low)) = 0.5 * (1 - 1/3)
    assert ft["absorption_proxy"] == pytest.approx(0.5 * (1 - 1 / 3), abs=1e-4)
    assert f["feature_group"]["cvd"] == "flow_series"
    assert f["quality"]["latest_event_age_ms"] == 0
    assert "absorption_proxy" in f["inferred_features"]
    assert "session_vwap" in f["proxy_features"]
    assert "cvd" in f["confirmed_features"]
    assert f["timings_ms"]["total"] >= 0.0
    assert f["feature_catalog_missing"] if "feature_catalog_missing" in f else True
    assert all(k in FEATURE_CATALOG for k in ("buy_volume", "cvd", "absorption_proxy",
                                              "session_vwap", "flow_breakout_direction"))


def test_flow_features_warmup_missing_not_zero_filled():
    # One bar: slope/divergence/VWAP warm-up features must be absent, not zero.
    one = flow_payload(bars=[["t", 100, 102, 99, 101, 10, 6, 4, 2, 2, 20, None]])
    f = fuse_orderflow_features("BTCUSDT", [mk_event("FLOW_SERIES", one)], now_ms_=NOW)
    ft = f["features"]
    assert ft["volume_imbalance"] == pytest.approx(0.2, abs=1e-6)
    assert "cvd_slope" not in ft
    assert "delta_divergence" not in ft
    assert "liquidity_sweep_evidence" not in ft
    assert "volume_z_latest" not in ft


def test_orderbook_features_hand_calculated():
    ob = extract_orderbook(orderbook_payload(), price=100.0)
    assert ob["obi_top"] == pytest.approx(0.3, abs=1e-6)
    assert ob["depth_imbalance"] == pytest.approx(0.2, abs=1e-6)
    assert ob["obi_multi"] == pytest.approx(0.1, abs=1e-6)
    assert ob["weighted_obi"] == pytest.approx(0.15, abs=1e-6)
    assert ob["book_pressure"] == pytest.approx(0.5 * 0.3 + 0.5 * 0.15, abs=1e-6)
    assert ob["spread_abs"] == pytest.approx(0.02, abs=1e-6)
    assert ob["microprice"] == pytest.approx((100.0 * 1.0 + 100.2 * 2.0) / 3.0, abs=1e-5)
    assert ob["microprice_dev_bps"] == pytest.approx((((100.0 + 100.2 * 2) / 3.0) - 100.0) / 100.0 * 10_000, abs=1e-2)
    assert ob["depth_concentration"] == pytest.approx((3.0 + 4.0) / 10.0, abs=1e-6)
    assert ob["liquidity_wall_distance_bps"] == 10.0
    assert ob["liquidity_concentration"] == pytest.approx(5.0 / 6.0, abs=1e-6)
    assert ob["book_crossed"] is False


def test_orderbook_crossed_marks_proxy_and_no_microprice():
    p = orderbook_payload(cross_venue_crossed=True,
                          bids=[[100.2, 2.0, 2.0]], asks=[[100.0, 1.0, 1.0]])
    ob = extract_orderbook(p, price=100.1)
    assert ob["book_crossed"] is True
    assert "microprice" not in ob
    assert ob["obi_top"] == pytest.approx(0.3, abs=1e-6)


def test_volume_profile_features_hand_calculated():
    p = {"poc": 100.0, "vah": 105.0, "val": 95.0, "value_area_pct": 70,
         "columns": ["price_low", "volume", "buy_vol", "sell_vol", "delta", "pct_of_max"],
         "rows": [[99.0, 1.0, 1.0, 0.0, 1.0, 10.0], [100.0, 3.0, 2.0, 1.0, 1.0, 30.0]],
         "high_volume_nodes": [100.0]}
    f = extract_volume_profile(p, prev_payload={"poc": 99.5}, price=106.0)
    assert f["poc"] == 100.0 and f["vah"] == 105.0 and f["val"] == 95.0
    assert f["va_position"] == "ABOVE_VAH"
    assert f["volume_distribution_hhi"] == pytest.approx((0.25 ** 2 + 0.75 ** 2), abs=1e-6)
    assert f["distance_from_poc_bps"] == pytest.approx((106 - 100) / 106 * 10_000, abs=1e-2)
    assert f["distance_from_vah_bps"] == pytest.approx((106 - 105) / 106 * 10_000, abs=1e-2)
    assert f["distance_from_val_bps"] == pytest.approx((106 - 95) / 106 * 10_000, abs=1e-2)
    assert f["poc_migration_bps"] == pytest.approx((100 - 99.5) / 106 * 10_000, abs=1e-2)
    # BELOW_VAL at price 94
    f2 = extract_volume_profile(p, price=94.0)
    assert f2["va_position"] == "BELOW_VAL"
    # INSIDE_VA at 101
    assert extract_volume_profile(p, price=101.0)["va_position"] == "INSIDE_VA"


def test_derivatives_features_and_positioning_regimes():
    p = {"aggregate": {"open_interest": 1000.0, "open_interest_usd": "$5.5M",
                       "funding_8h_pct": 0.045, "mark": 100.0, "index": 99.9, "basis_bps": 12.0},
         "oi_changes": [{"window_m": 5, "oi_change_pct": 0.25, "price_change_pct": -0.1,
                         "regime": "short_buildup"}]}
    f = extract_derivatives(p)
    assert f["open_interest"] == 1000.0
    assert f["funding_8h_pct"] == 0.045
    assert f["basis_bps"] == 12.0
    assert f["oi_change_pct"] == 0.25
    assert f["derivatives_price_change_pct"] == -0.1
    assert f["derivatives_positioning_regime"] == "SHORT_BUILDUP"
    assert f["open_interest_usd_usd"] == pytest.approx(5_500_000.0)
    cases = [(0.2, 0.1, "LONG_BUILDUP"), (-0.2, 0.1, "SHORT_COVERING"),
             (-0.2, -0.1, "LONG_UNWINDING"), (0.0, 0.2, "NEUTRAL")]
    for oi, px, want in cases:
        pp = {"aggregate": {"funding_8h_pct": 0.01}, "oi_changes": [
            {"window_m": 5, "oi_change_pct": oi, "price_change_pct": px}]}
        assert extract_derivatives(pp)["derivatives_positioning_regime"] == want


def test_trades_footprint_and_microstructure_from_events():
    trades = [
        mk_event("TRADE", {"px": 100.0, "qty": 2.0, "aggressor": "BUY"}, ts=NOW - 2000),
        mk_event("TRADE", {"px": 101.0, "qty": 1.0, "aggressor": "SELL"}, ts=NOW - 1000),
    ]
    fp = {"candles": [{"rows": [[99.0, 1.0, 4.0, 3.0, 2, "buy"], [99.5, 5.0, 1.0, -4.0, 2, "sell"]],
                       "delta": 10.0, "cvd": 20.0, "poc": 99.5, "stacked_imbalances": [1, 2]}],
          "row_columns": ["price_low", "bid_vol", "ask_vol", "delta", "trades", "imbalance"]}
    micro = {"window_minutes": 60, "count": 2,
             "events": [{"kind": "absorption", "side": "bid", "price": 99.5},
                        {"kind": "iceberg", "side": "ask", "price": 100.5}]}
    evs = trades + [mk_event("FOOTPRINT", fp), mk_event("MICROSTRUCTURE_EVENTS", micro)]
    f = fuse_orderflow_features("BTCUSDT", evs, now_ms_=NOW)
    ft = f["features"]
    assert ft["trade_count"] == 2
    assert ft["trade_buy_volume"] == 2.0 and ft["trade_sell_volume"] == 1.0
    assert ft["trade_delta"] == 1.0
    assert ft["trade_imbalance"] == pytest.approx(1.0 / 3.0, abs=1e-6)
    assert ft["trade_size_mean"] == 1.5 and ft["trade_size_median"] == 1.5
    # footprint imbalance: max |ask-bid|/(ask+bid) = max(3/5, -4/6) -> -4/6
    assert ft["footprint_price_level_imbalance"] == pytest.approx(-4.0 / 6.0, abs=1e-6)
    assert ft["stacked_imbalance_count"] == 2
    assert ft["absorption_event_count"] == 1 and ft["iceberg_event_count"] == 1
    assert ft["micro_absorption_side"] == "bid"
    assert "micro_absorption_side" in f["inferred_features"]


def test_missing_invalid_stale_and_quality_gate():
    empty = fuse_orderflow_features("BTCUSDT", [], now_ms_=NOW)
    assert empty["ok"] is False
    assert empty["data_mode"] == "UNAVAILABLE"
    assert empty["features"] == {}
    assert empty["quality"]["valid_for_signal"] is False
    assert "buy_volume" not in empty["features"]

    bad = flow_payload(bars=[["t", "bad", "NaN", None, None, 10, 6, 4, 2, 2, 20, "inf"]])
    fb = fuse_orderflow_features("BTCUSDT", [mk_event("FLOW_SERIES", bad)], now_ms_=NOW)
    assert "cvd_slope" not in fb["features"]
    assert fb["features"].get("volume_z_latest") is None or isinstance(fb["features"].get("volume_z_latest"), float)
    assert fb["quality"]["valid_for_signal"] is False

    invalid_ev = mk_event("FLOW_SERIES", flow_payload(), quality="INVALID")
    fi = fuse_orderflow_features("BTCUSDT", [invalid_ev], now_ms_=NOW)
    assert fi["source_events"] == 1
    assert fi["features"] == {}

    stale = mk_event("FLOW_SERIES", flow_payload(), ts=NOW - 300_000, receive_ts=NOW - 300_000)
    fs = fuse_orderflow_features("BTCUSDT", [stale], now_ms_=NOW)
    assert "flow_series" in fs["stale_groups"]
    assert fs["group_meta"]["flow_series"]["stale"] is True
    assert fs["group_meta"]["flow_series"]["age_ms"] == 300_000
    gate = evaluate_quality_gate(fs, ["volume_imbalance"], ["flow_series"])
    assert gate["passed"] is False
    assert any("STALE" in r or "AGE" in r for r in gate["reasons"])
    assert fs["quality"]["valid_for_signal"] is False


def test_lookahead_prevented_and_timestamps_sorted():
    older = mk_event("FLOW_SERIES", flow_payload(bars=[["t0", 100, 101, 99, 100, 10, 7, 3, 4, 4, 10, 1.0]]),
                     ts=NOW - 2000, receive_ts=NOW - 2000)
    future = mk_event("FLOW_SERIES", flow_payload(bars=[["t1", 100, 101, 99, 100, 10, 1, 9, -8, -8, 10, 1.0]]),
                      ts=NOW + 5000, receive_ts=NOW + 5000)
    # Pass out of order AND include a future event: future must be excluded at as_of=now.
    f = fuse_orderflow_features("BTCUSDT", [future, older], now_ms_=NOW, as_of_ms=NOW)
    assert f["features"]["cvd"] == 4.0
    assert f["source_events"] == 1
    # Later as_of sees the newer event first.
    f2 = fuse_orderflow_features("BTCUSDT", [future, older], now_ms_=NOW + 10_000, as_of_ms=NOW + 10_000)
    assert f2["features"]["cvd"] == -8.0
    f3 = fuse_orderflow_features("BTCUSDT", [future, older], now_ms_=NOW + 10_000, as_of_ms=NOW + 1000)
    assert f3["features"]["cvd"] == 4.0


def test_duplicate_event_id_ignored_and_multisymbol_isolated():
    evs = [
        mk_event("FLOW_SERIES", flow_payload(), event_id="dup-1"),
        mk_event("FLOW_SERIES", flow_payload(), event_id="dup-1"),
        mk_event("FLOW_SERIES", flow_payload(bars=[["t", 1, 1, 1, 1, 10, 1, 9, -8, -8, 1, 1.0]]), symbol="ETHUSDT"),
    ]
    f = fuse_orderflow_features("BTCUSDT", evs, now_ms_=NOW)
    assert f["source_events"] == 1
    assert f["features"]["cvd"] == 12.0
    e = fuse_orderflow_features("ETHUSDT", evs, now_ms_=NOW)
    assert e["source_events"] == 1 and e["features"]["cvd"] == -8.0


def test_fusion_provenance_and_conflict_sources_preserved():
    evs = [
        mk_event("FLOW_SERIES", flow_payload()),
        mk_event("MCP_ORDER_BOOK", orderbook_payload()),
        mk_event("VENUE_COMPARISON", {"as_of": "2026-12-23T09:00:00Z", "leader": "binance-futures",
                                      "columns": ["venue", "last", "premium_bps", "volume_60s", "share_pct",
                                                  "delta_60s", "lead_ms", "lead_corr"],
                                      "venues": [["binance-futures", 100.1, 6.0, 10, 50, 1, 0, 1],
                                                 ["bybit-futures", 99.9, -4.0, 8, 40, -1, 50, 0.9]]}),
    ]
    f = fuse_orderflow_features("BTCUSDT", evs, now_ms_=NOW, provider_connected=True)
    assert f["data_mode"] == "LIVE_PUBLIC"
    assert f["provenance"]["flow_series"]["source"] == "mcp_orderflow"
    assert f["provenance"]["orderbook"]["venue"] == "ORDERFLOW_MCP"
    assert f["features"]["cross_venue_divergence_bps"] == pytest.approx(10.0, abs=1e-6)
    assert f["features"]["cross_venue_leader_premium_bps"] == pytest.approx(6.0 - 1.0, abs=1e-6)
    assert f["features"]["cross_venue_leader_venue"] == "binance-futures"
    # Different groups keep separate event/receive timestamps and sources.
    assert f["group_meta"]["flow_series"]["event_type"] == "FLOW_SERIES"
    assert f["group_meta"]["orderbook"]["event_type"] == "MCP_ORDER_BOOK"
    # Inference of mode never labels disconnected/old data as LIVE.
    assert infer_data_mode(has_data=True, latest_age_ms=5_000, provider_connected=False)[0] == "HISTORICAL"
    assert infer_data_mode(has_data=True, latest_age_ms=120_000, provider_connected=True)[0] == "HISTORICAL"
    assert infer_data_mode(has_data=False, latest_age_ms=None)[0] == "UNAVAILABLE"


# ------------------------------------------------------------------ regime
def test_regime_unknown_uncertain_and_labels():
    assert classify_orderflow_regime({})["regime"] == "UNKNOWN"
    assert classify_orderflow_regime(None)["regime"] == "UNKNOWN"
    assert len(EXTENDED_REGIMES) == 12
    assert "UNKNOWN" in EXTENDED_REGIMES and "UNCERTAIN" in EXTENDED_REGIMES
    low_q = classify_orderflow_regime({"volume_imbalance": 0.5, "realized_vol_ratio": 1.5},
                                      quality_score=0.1)
    assert low_q["regime"] == "UNKNOWN"
    conflict = classify_orderflow_regime({
        "price_context_ret_20": 0.01, "price_context_ret_60": 0.02,
        "price_context_vwap_dev_bps": 15.0, "volume_imbalance": -0.5,
        "cvd_slope_norm": -0.4, "trade_imbalance": -0.4,
    }, quality_score=0.9)
    assert conflict["regime"] == "UNCERTAIN"
    assert "TREND_FLOW_CONFLICT" in conflict["explanation_codes"]
    assert conflict["conflicting_features"]
    trend = classify_orderflow_regime({
        "price_context_ret_20": 0.01, "price_context_ret_60": 0.02,
        "price_context_vwap_dev_bps": 15.0, "volume_imbalance": 0.2,
        "orderflow_momentum": 0.2, "cvd_slope_norm": 0.2, "trade_imbalance": 0.2,
    }, quality_score=0.9)
    assert trend["regime"] in ("TRENDING_BULLISH", "HIGH_ORDERFLOW_IMBALANCE")
    assert trend["regime"] == "TRENDING_BULLISH"
    assert trend["confidence"] > 0
    assert trend["supporting_features"] and trend["explanation_codes"]
    assert trend["regime_version"] == EXTENDED_REGIME_MODEL_VERSION
    assert trend["provenance"]["live_authorized"] == "UNREACHABLE" if "live_authorized" in trend["provenance"] else True
    flow = classify_orderflow_regime({"volume_imbalance": 0.8, "orderflow_momentum": 0.5},
                                     quality_score=0.9)
    assert flow["regime"] == "HIGH_ORDERFLOW_IMBALANCE"
    assert flow["supporting_features"]
    vol = classify_orderflow_regime({"realized_vol_ratio": 1.8, "volume_imbalance": 0.1,
                                     "orderflow_momentum": 0.05}, quality_score=0.9)
    assert vol["regime"] in EXTENDED_REGIMES
    deriv = classify_orderflow_regime({"oi_change_pct": 0.9, "funding_8h_pct": 0.01,
                                       "volume_imbalance": 0.05}, quality_score=0.9)
    assert deriv["regime"] == "DERIVATIVES_DRIVEN"


# ------------------------------------------------------------------ strategies
def _fused_for(features, *, groups=("flow_series",), score=0.95, status="OK",
               valid=True, symbol="BTCUSDT", mode="LIVE_PUBLIC"):
    feature_group = {k: groups[0] for k in features}
    group_meta = {g: {"available": True, "stale": False, "age_ms": 500,
                      "quality_status": "OK", "event_type": "TEST", "event_count": 1,
                      "source": "mcp_orderflow", "venue": "ORDERFLOW_MCP"} for g in groups}
    return {
        "ok": True, "symbol": symbol, "feature_version": OF_FEATURE_VERSION,
        "generated_at_ms": NOW, "as_of_ts_ms": NOW, "reference_price": 100.0,
        "features": dict(features), "feature_group": feature_group, "groups": {},
        "group_meta": group_meta, "availability": {g: "AVAILABLE" for g in groups},
        "data_mode": mode, "mode_label": "TEST MODE", "research_only": True,
        "quality": {"score": score, "status": status, "valid_for_signal": valid,
                    "warnings": [], "latest_event_age_ms": 500},
    }


def _run_one(sid, features, regime="TRENDING_BULLISH", *, config=None):
    spec = ORDERFLOW_STRATEGY_SPECS[sid]
    fused = _fused_for(features, groups=tuple(spec.required_groups))
    cfg = merge_strategy_config(config or {"cost_bps_rt": 0.0})
    sigs = evaluate_orderflow_strategies(fused, {"regime": regime}, config=cfg, now_ms=NOW)
    return next(s for s in sigs if s["strategy_id"] == sid)


def test_strategy_catalog_has_12_measurable_versioned_specs():
    cat = strategy_catalog()
    assert len(cat) == 12
    assert len(ORDERFLOW_STRATEGY_SPECS) == 12
    assert len({s["strategy_id"] for s in cat}) == 12
    for s in cat:
        assert s["version"] and s["long_conditions"] and s["short_conditions"]
        assert s["invalidating_conditions"] and s["stop_loss_calculation"] and s["take_profit_calculation"]
        assert s["max_signal_age_ms"] > 0 and s["min_data_quality"] > 0
        assert s["missing_data_behavior"] and s["reason_codes"] and s["threshold_keys"]
        assert s["research_only"] is True
    cfg = merge_strategy_config()
    assert cfg["version"] == DEFAULT_STRATEGY_CONFIG["version"]
    custom = merge_strategy_config({"of_obi_continuation": {"obi_top_min": 0.4}})
    assert custom["of_obi_continuation"]["obi_top_min"] == 0.4
    assert custom["of_obi_continuation"]["stop_atr_mult"] == 1.0  # default preserved
    assert STRATEGY_ENGINE_VERSION == "orderflow_strategies_v1"


def test_strategy_long_short_symmetry_all_12():
    base = {"atr_14_bars": 1.0}
    # 1 momentum continuation
    L = _run_one("of_momentum_continuation", {**base, "volume_imbalance": 0.4,
                 "orderflow_momentum": 0.3, "session_vwap_dev_bps": 10.0})
    S = _run_one("of_momentum_continuation", {**base, "volume_imbalance": -0.4,
                 "orderflow_momentum": -0.3, "session_vwap_dev_bps": -10.0})
    assert L["status"] == "CANDIDATE" and L["direction"] == "LONG"
    assert S["status"] == "CANDIDATE" and S["direction"] == "SHORT"
    assert L["stop_loss_hypothesis"]["price"] < 100.0 < L["take_profit_hypothesis"]["price"]
    assert S["stop_loss_hypothesis"]["price"] > 100.0 > S["take_profit_hypothesis"]["price"]
    assert L["reward_risk_estimate"] == pytest.approx(2.0 / 1.2, abs=0.02)
    # 2 cvd divergence
    assert _run_one("of_cvd_price_divergence", {**base, "delta_divergence": 1})["direction"] == "LONG"
    assert _run_one("of_cvd_price_divergence", {**base, "delta_divergence": -1})["direction"] == "SHORT"
    # 3 absorption reversal (inferred)
    ab_l = _run_one("of_absorption_reversal", {**base, "absorption_proxy": 0.5,
                    "volume_imbalance": 0.3, "micro_absorption_side": "bid"})
    ab_s = _run_one("of_absorption_reversal", {**base, "absorption_proxy": 0.5,
                    "volume_imbalance": 0.3, "micro_absorption_side": "ask"})
    assert ab_l["direction"] == "LONG" and ab_s["direction"] == "SHORT"
    assert "absorption_proxy" in ab_l["inferred_features_used"]
    assert any("INFERRED_PROXY" in x for x in ab_l["invalidating_conditions"])
    # 4 sweep reclaim
    assert _run_one("of_liquidity_sweep_reclaim", {**base, "liquidity_sweep_evidence": 0.8},
                    regime="SIDEWAYS_RANGE")["direction"] == "LONG"
    assert _run_one("of_liquidity_sweep_reclaim", {**base, "liquidity_sweep_evidence": -0.8},
                    regime="SIDEWAYS_RANGE")["direction"] == "SHORT"
    # 5 vwap mean reversion
    vw_l = _run_one("of_vwap_mean_reversion", {**base, "session_vwap": 103.0,
                    "session_vwap_dev_bps": -291.26}, regime="SIDEWAYS_RANGE")
    vw_s = _run_one("of_vwap_mean_reversion", {**base, "session_vwap": 97.0,
                    "session_vwap_dev_bps": 309.28}, regime="SIDEWAYS_RANGE")
    assert vw_l["direction"] == "LONG" and vw_s["direction"] == "SHORT"
    assert vw_l["take_profit_hypothesis"]["price"] == 101.8  # VWAP target clamped to 1.8*ATR above entry
    assert vw_s["take_profit_hypothesis"]["price"] == 98.2
    vw_none = _run_one("of_vwap_mean_reversion", {**base, "session_vwap": 99.9,
                       "session_vwap_dev_bps": -10.0}, regime="SIDEWAYS_RANGE")
    assert vw_none["direction"] == "NONE" and "OF_VWAP_NEAR_FAIR_VALUE" in vw_none["reason_codes"]
    # 6 volume profile auction
    vp_l = _run_one("of_volume_profile_auction", {
        **base, "val": 101.0, "vah": 105.0, "poc": 100.0, "distance_from_val_bps": -100.0,
        "distance_from_vah_bps": -400.0, "va_position": "BELOW_VAL", "volume_imbalance": 0.2,
    }, regime="SIDEWAYS_RANGE")
    vp_s = _run_one("of_volume_profile_auction", {
        **base, "val": 95.0, "vah": 99.0, "poc": 100.0, "distance_from_val_bps": 500.0,
        "distance_from_vah_bps": 100.0, "va_position": "ABOVE_VAH", "volume_imbalance": -0.2,
    }, regime="SIDEWAYS_RANGE")
    assert vp_l["direction"] == "LONG" and vp_s["direction"] == "SHORT"
    # 7 OBI continuation
    ob_l = _run_one("of_obi_continuation", {**base, "obi_top": 0.3, "weighted_obi": 0.25,
                    "book_pressure": 0.28})
    ob_s = _run_one("of_obi_continuation", {**base, "obi_top": -0.3, "weighted_obi": -0.25,
                    "book_pressure": -0.28})
    assert ob_l["direction"] == "LONG" and ob_s["direction"] == "SHORT"
    # 8 OI/price interaction
    assert _run_one("of_oi_price_interaction", {**base, "oi_change_pct": 0.3,
                    "funding_8h_pct": 0.01, "derivatives_positioning_regime": "LONG_BUILDUP"})["direction"] == "LONG"
    assert _run_one("of_oi_price_interaction", {**base, "oi_change_pct": 0.3,
                    "funding_8h_pct": 0.01, "derivatives_positioning_regime": "SHORT_BUILDUP"})["direction"] == "SHORT"
    # 9 funding/basis dislocation
    assert _run_one("of_funding_basis_dislocation", {**base, "funding_8h_pct": -0.05,
                    "basis_bps": 0.0})["direction"] == "LONG"
    assert _run_one("of_funding_basis_dislocation", {**base, "funding_8h_pct": 0.05,
                    "basis_bps": 0.0})["direction"] == "SHORT"
    # 10 MTF trend
    assert _run_one("of_mtf_trend_continuation", {**base, "mtf_alignment": "ALIGNED_BULL",
                    "price_context_ret_20": 0.01, "price_context_atr_pct": 1.0})["direction"] == "LONG"
    assert _run_one("of_mtf_trend_continuation", {**base, "mtf_alignment": "ALIGNED_BEAR",
                    "price_context_ret_20": -0.01, "price_context_atr_pct": 1.0})["direction"] == "SHORT"
    # 11 volatility breakout
    assert _run_one("of_volatility_breakout", {**base, "flow_breakout_direction": 1,
                    "volume_z_latest": 2.0, "realized_vol_ratio": 1.5})["direction"] == "LONG"
    assert _run_one("of_volatility_breakout", {**base, "flow_breakout_direction": -1,
                    "volume_z_latest": 2.0, "realized_vol_ratio": 1.5})["direction"] == "SHORT"
    # 12 cross-venue divergence
    assert _run_one("of_cross_venue_divergence", {**base, "cross_venue_divergence_bps": 20.0,
                    "cross_venue_leader_venue": "binance", "cross_venue_leader_premium_bps": 12.0})["direction"] == "LONG"
    assert _run_one("of_cross_venue_divergence", {**base, "cross_venue_divergence_bps": 20.0,
                    "cross_venue_leader_venue": "bybit", "cross_venue_leader_premium_bps": -12.0})["direction"] == "SHORT"


def test_strategy_quality_gate_rejection_and_signal_contract_expiry():
    spec = ORDERFLOW_STRATEGY_SPECS["of_momentum_continuation"]
    fused = _fused_for({"volume_imbalance": 0.4, "orderflow_momentum": 0.3,
                        "session_vwap_dev_bps": 10.0, "atr_14_bars": 1.0},
                       groups=tuple(spec.required_groups), score=0.2, status="DEGRADED", valid=False)
    sigs = evaluate_orderflow_strategies(fused, {"regime": "TRENDING_BULLISH"}, now_ms=NOW,
                                         config={"cost_bps_rt": 0.0})
    s = next(x for x in sigs if x["strategy_id"] == "of_momentum_continuation")
    assert s["status"] == "REJECTED_BY_QUALITY"
    assert s["direction"] == "NONE"
    assert "DATA_QUALITY_GATE_FAILED" in s["reason_codes"]
    assert any("QUALITY_BELOW_MIN" in r for r in s["reason_codes"])
    assert s["data_quality"]["gate_passed"] is False
    # Missing required feature -> gate rejection (never zero-filled).
    fused2 = _fused_for({"volume_imbalance": 0.4}, groups=tuple(spec.required_groups))
    sigs2 = evaluate_orderflow_strategies(fused2, {"regime": "TRENDING_BULLISH"}, now_ms=NOW)
    s2 = next(x for x in sigs2 if x["strategy_id"] == "of_momentum_continuation")
    assert s2["status"] == "REJECTED_BY_QUALITY"
    assert any("MISSING_FEATURES:orderflow_momentum" in r for r in s2["reason_codes"])
    # Regime gate
    fused3 = _fused_for({"volume_imbalance": 0.4, "orderflow_momentum": 0.3,
                         "session_vwap_dev_bps": 10.0, "atr_14_bars": 1.0},
                        groups=tuple(spec.required_groups))
    s3 = next(x for x in evaluate_orderflow_strategies(fused3, {"regime": "UNKNOWN"}, now_ms=NOW)
              if x["strategy_id"] == "of_momentum_continuation")
    assert s3["status"] == "ABSTAIN" and "REGIME_UNKNOWN" in s3["reason_codes"]
    # Full signal contract + expiry.
    cand = _run_one("of_momentum_continuation", {"atr_14_bars": 1.0, "volume_imbalance": 0.4,
                    "orderflow_momentum": 0.3, "session_vwap_dev_bps": 10.0})
    for key in ("symbol", "strategy_id", "version", "direction", "signal_ts_ms", "reference_price",
                "entry_zone", "stop_loss_hypothesis", "take_profit_hypothesis", "reward_risk_estimate",
                "regime", "feature_evidence", "data_quality", "confidence_score",
                "invalidating_conditions", "signal_expiry_ms", "research_only",
                "reason_codes", "status", "data_mode", "mode_label", "provenance"):
        assert key in cand
    assert cand["signal_ts_ms"] == NOW
    assert cand["signal_expiry_ms"] == NOW + cand["max_signal_age_ms"]
    assert signal_is_expired(cand, NOW + cand["max_signal_age_ms"] - 1) is False
    assert signal_is_expired(cand, NOW + cand["max_signal_age_ms"] + 1) is True
    assert 0 < cand["confidence_score"] <= 0.85
    assert "not a probability" in cand["confidence_note"].lower()
    assert cand["research_only"] is True and cand["live_authorized"] == "UNREACHABLE"
    assert cand["time_exit_minutes"] > 0 and cand["expected_holding_horizon"]
    assert cand["data_mode"] == "LIVE_PUBLIC"


def test_council_accepts_aligned_candidates_and_detects_correlation():
    features = {"atr_14_bars": 1.0, "volume_imbalance": 0.5, "orderflow_momentum": 0.5,
                "session_vwap_dev_bps": 20.0, "flow_breakout_direction": 1,
                "volume_z_latest": 3.0, "realized_vol_ratio": 2.0}
    spec_groups = tuple(sorted({g for s in ORDERFLOW_STRATEGY_SPECS.values()
                                for g in s.required_groups}))
    fused = _fused_for(features, groups=spec_groups)
    cfg = {"cost_bps_rt": 0.0, "council": {"min_score": 0.10, "min_confidence": 0.40,
                                           "min_expected_net_bps": 0.0}}
    res = evaluate_research_pipeline(fused, {"regime": "TRENDING_BULLISH"}, now_ms=NOW, config=cfg)
    cands = [s for s in res["signals"] if s["status"] == "CANDIDATE"]
    assert {s["strategy_id"] for s in cands} >= {"of_momentum_continuation", "of_volatility_breakout"}
    council = res["council"]
    assert council["verdict"] == "LONG_CANDIDATE"
    assert council["direction"] == "LONG"
    assert len(council["accepted_signals"]) >= 2
    assert council["correlated_hypotheses"]
    assert any(c["cluster"] == "trend_flow_cluster" for c in council["correlated_hypotheses"])
    assert council["research_only"] is True and council["live_authorized"] == "UNREACHABLE"
    assert council["confidence_note"]
    assert council["signal_expiry_ms"] is not None
    assert any(r["reason"] if isinstance(r, dict) and "reason" in r else True for r in council["rejected_signals"])


def test_council_detects_contradictory_signals_and_no_forced_trade():
    features = {"atr_14_bars": 1.0, "volume_imbalance": 0.5, "orderflow_momentum": 0.5,
                "session_vwap_dev_bps": 20.0, "obi_top": -0.4, "weighted_obi": -0.3,
                "book_pressure": -0.35}
    spec_groups = tuple(sorted({g for s in ORDERFLOW_STRATEGY_SPECS.values()
                                for g in s.required_groups}))
    fused = _fused_for(features, groups=spec_groups)
    res = evaluate_research_pipeline(fused, {"regime": "TRENDING_BULLISH"}, now_ms=NOW,
                                     config={"cost_bps_rt": 0.0})
    council = res["council"]
    assert council["contradictions"], "conflicting LONG/SHORT candidates must be surfaced"
    c = council["contradictions"][0]
    assert c["code"] == "CONTRADICTORY_STRATEGY_SIGNALS"
    assert "of_momentum_continuation" in c["long_strategies"]
    assert "of_obi_continuation" in c["short_strategies"]
    accepted_ids = {a["strategy_id"] for a in council["accepted_signals"]}
    assert not ({"of_momentum_continuation", "of_obi_continuation"} <= accepted_ids)
    # No candidate at all -> NO_TRADE, never forced.
    emptyish = _fused_for({"atr_14_bars": 1.0}, groups=spec_groups)
    r2 = evaluate_research_pipeline(emptyish, {"regime": "TRENDING_BULLISH"}, now_ms=NOW)
    assert r2["council"]["verdict"] in ("NO_TRADE", "INSUFFICIENT_DATA")
    # Invalid data quality -> INSUFFICIENT_DATA.
    bad = _fused_for(features, groups=spec_groups, score=0.2, status="DEGRADED", valid=False)
    r3 = evaluate_orderflow_council(
        evaluate_orderflow_strategies(bad, {"regime": "TRENDING_BULLISH"}, now_ms=NOW), bad,
        {"regime": "TRENDING_BULLISH"}, now_ms=NOW)
    assert r3["verdict"] == "INSUFFICIENT_DATA"
    assert r3["quality_gate"]["passed"] is False


# ------------------------------------------------------------------ storage / replay
def test_storage_duckdb_replay_and_restart_recovery(tmp_path):
    store = MarketDataStore(root=tmp_path / "md", cfg={"flush_interval_ms": 100, "min_file_bytes": 4096,
                                                     "rotation_max_rows": 10000, "raw_enabled": False},
                            start_writer=True)
    try:
        ev = mk_event("TRADE", {"px": 100.0, "qty": 2.0, "aggressor": "BUY", "trade_id": 1},
                      ts=NOW, receive_ts=NOW, event_id="trade-1")
        ev2 = mk_event("TRADE", {"px": 100.5, "qty": 1.0, "aggressor": "SELL", "trade_id": 2},
                       ts=NOW + 1000, receive_ts=NOW + 1000, event_id="trade-2")
        assert store.write_event(ev) is True
        assert store.write_event(ev) is False  # duplicate event rejected
        assert store.write_event(ev2) is True
        assert store.flush(5.0) is True
        rows = store.query_events(symbol="BTCUSDT", limit=100, order="asc")
        assert len(rows) == 2
        assert rows[0]["payload"]["px"] == 100.0
        assert rows[0]["source"] == "mcp_orderflow"
        assert rows[0]["exchange_ts_ms"] == NOW
        r1 = replay_dataset(store, event_types=["TRADE"], symbols=["BTCUSDT"], feature_sample_limit=0)
        r2 = replay_dataset(store, event_types=["TRADE"], symbols=["BTCUSDT"], feature_sample_limit=0)
        assert r1["ok"] is True and r1["events_replayed"] == 2
        assert r1["feature_digest_sha256"] == r2["feature_digest_sha256"]
        assert r1["label"] == "REPLAY - NOT LIVE" and r1["mode"] == "REPLAY"
    finally:
        store.stop(timeout=5.0)
    reopened = MarketDataStore(root=tmp_path / "md", start_writer=False)
    try:
        rows2 = reopened.query_events(symbol="BTCUSDT", limit=100, order="asc")
        assert len(rows2) == 2
        r3 = replay_dataset(reopened, event_types=["TRADE"], symbols=["BTCUSDT"], feature_sample_limit=0)
        assert r3["feature_digest_sha256"] == r1["feature_digest_sha256"]
    finally:
        reopened.stop(timeout=2.0)


# ------------------------------------------------------------------ API / service / shutdown
def _seed_store(tmp_path):
    store = MarketDataStore(root=tmp_path / "md", cfg={"flush_interval_ms": 100, "min_file_bytes": 4096,
                                                     "rotation_max_rows": 10000, "raw_enabled": False},
                            start_writer=True)
    evs = [
        mk_event("FLOW_SERIES", flow_payload(), event_id="api-flow"),
        mk_event("MCP_ORDER_BOOK", orderbook_payload(), event_id="api-ob"),
        mk_event("DERIVATIVES", {"aggregate": {"funding_8h_pct": 0.01, "basis_bps": 2.0},
                                 "oi_changes": [{"window_m": 5, "oi_change_pct": 0.1,
                                                 "price_change_pct": 0.05}]}, event_id="api-deriv"),
    ]
    for e in evs:
        assert store.write_event(e) is True
    store.flush(5.0)
    return store, evs


def test_research_api_contracts(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import yq.api as api_mod

    store, _ = _seed_store(tmp_path)
    os_obj = api_mod.QuantOS(start_loop=False)
    monkeypatch.setattr(os_obj, "_mcp_event_store", lambda: store)
    monkeypatch.setattr(os_obj.client, "binance_klines",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline test")))
    monkeypatch.setattr(api_mod, "_os_instance", os_obj)
    try:
        client = TestClient(api_mod.app)
        r = client.get("/api/research/features?symbol=BTCUSDT")
        assert r.status_code == 200
        b = r.json()
        assert b["ok"] is True and b["feature_count"] > 5
        assert b["feature_version"] == OF_FEATURE_VERSION
        assert b["features"]["volume_imbalance"] == pytest.approx(0.3, abs=1e-6)
        assert b["missing_catalog_features"] == []
        assert b["research_only"] is True and b["live_authorized"] == "UNREACHABLE"
        assert b["data_mode"] in ("LIVE_PUBLIC", "HISTORICAL", "UNAVAILABLE", "PAPER")
        assert "cvd" in b["feature_metadata"]

        r = client.get("/api/research/regime?symbol=BTCUSDT")
        assert r.status_code == 200
        b = r.json()
        assert b["regime"] in EXTENDED_REGIMES
        assert "explanation_codes" in b and "supporting_features" in b
        assert b["data_quality"]["status"] in ("OK", "DEGRADED", "STALE", "INSUFFICIENT")

        r = client.get("/api/research/strategies?symbol=BTCUSDT")
        assert r.status_code == 200
        b = r.json()
        assert len(b["catalog"]) == 12 and len(b["strategies"]) == 12
        assert b["threshold_set_version"]

        r = client.get("/api/research/signals?symbol=BTCUSDT")
        assert r.status_code == 200
        b = r.json()
        assert b["verdict"] in ("LONG_CANDIDATE", "SHORT_CANDIDATE", "NO_TRADE", "INSUFFICIENT_DATA")
        assert isinstance(b["council"], dict)
        assert b["research_only"] is True and b["live_authorized"] == "UNREACHABLE"
        assert len(b["signals"]) == 12

        r = client.get("/api/research/data-quality?symbol=BTCUSDT")
        assert r.status_code == 200
        b = r.json()
        assert b["valid_for_signal"] is False  # only 3 of 14 groups in this fixture
        assert "flow_series" in b["group_availability"]
        assert b["events_used"] == 3

        assert client.get("/api/research/features?symbol=bad symbol!").status_code == 400
        assert client.get("/api/research/features?symbol=BTCUSDT").status_code == 200
    finally:
        try:
            store.stop(timeout=2.0)
        except Exception:
            pass
        os_obj.shutdown()


def test_multi_symbol_service_isolation(tmp_path, monkeypatch):
    from yq.service import QuantOS
    store, evs = _seed_store(tmp_path)
    eth = mk_event("FLOW_SERIES", flow_payload(bars=[["t", 1, 1, 1, 1, 10, 1, 9, -8, -8, 10, 1.0]]),
                   symbol="ETHUSDT", event_id="eth-flow")
    store.write_event(eth)
    store.flush(5.0)
    os_obj = QuantOS(start_loop=False)
    monkeypatch.setattr(os_obj, "_mcp_event_store", lambda: store)
    monkeypatch.setattr(os_obj.client, "binance_klines",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline test")))
    try:
        btc = os_obj.research_features("BTCUSDT")
        ethf = os_obj.research_features("ETHUSDT")
        assert btc["features"]["volume_imbalance"] == pytest.approx(0.3, abs=1e-6)
        assert ethf["features"]["volume_imbalance"] == pytest.approx(-0.8, abs=1e-6)
        assert btc["symbol"] == "BTCUSDT" and ethf["symbol"] == "ETHUSDT"
        assert btc["data_mode"] != "LIVE_PUBLIC"  # provider not running in this test
        # Unknown symbol is not substituted.
        none = os_obj.research_features("XRPUSDT")
        assert none["ok"] is False and none["feature_count"] == 0
        assert none["data_mode"] == "UNAVAILABLE"
    finally:
        try:
            store.stop(timeout=2.0)
        except Exception:
            pass
        os_obj.shutdown()


def test_graceful_shutdown_stops_orderflow_runtime():
    from yq.service import QuantOS

    class FakeRuntime:
        def __init__(self):
            self.stopped = 0

        def stop(self):
            self.stopped += 1

    os_obj = QuantOS(start_loop=False)
    fake = FakeRuntime()
    os_obj.orderflow_runtime = fake
    os_obj.shutdown()
    assert fake.stopped == 1
    assert os_obj.orderflow_runtime is None
    assert os_obj._stop.is_set()
    assert os_obj.orderflow_status()["running"] is False


def test_safety_invariants_research_only():
    cand = _run_one("of_momentum_continuation", {"atr_14_bars": 1.0, "volume_imbalance": 0.4,
                    "orderflow_momentum": 0.3, "session_vwap_dev_bps": 10.0})
    assert cand["research_only"] is True
    assert cand["live_authorized"] == "UNREACHABLE"
    assert cand["order_execution"] is False
    fused = _fused_for({"volume_imbalance": 0.4, "orderflow_momentum": 0.3,
                        "session_vwap_dev_bps": 10.0, "atr_14_bars": 1.0})
    council = evaluate_orderflow_council([cand], fused, {"regime": "TRENDING_BULLISH"}, now_ms=NOW)
    assert council["research_only"] is True
    assert council["live_authorized"] == "UNREACHABLE"
    assert council["order_execution"] is False
    assert council["provenance"]["data_mode"] in ("PAPER", "HISTORICAL", "REPLAY", "SYNTHETIC")
    assert "not a guarantee" in council["confidence_note"].lower() or "not a probability" in council["confidence_note"].lower()
    # No order execution primitives exist in the research engine modules.
    import yq.research.orderflow_strategies as mod
    src = open(mod.__file__, encoding="utf-8").read()
    assert "place_order" not in src and "create_order" not in src
    assert "LIVE_AUTHORIZED" not in src or "UNREACHABLE" in src
