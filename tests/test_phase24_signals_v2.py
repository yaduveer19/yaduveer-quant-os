"""Phase 24 — Unit tests for zero-look-ahead L1/L2 microstructure signals v2."""
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import pytest

from yq.research import microstructure_ofi as ms_v1
from yq.research import quant_signals_v2 as qs


def _make_book(ts_ms: int, bids, asks, *, buy_volume: float = None, sell_volume: float = None):
    d = {"ts_ms": ts_ms, "bids": bids, "asks": asks}
    if buy_volume is not None:
        d["buy_volume"] = buy_volume
    if sell_volume is not None:
        d["sell_volume"] = sell_volume
    return d


class TestProvenanceAndSafety:
    @pytest.mark.parametrize("bad_level", ["L3", "l3", "L3_ORDER_BY_ORDER", "MBO"])
    def test_l3_data_level_is_rejected(self, bad_level):
        with pytest.raises(ValueError, match="never L3"):
            qs.validate_data_level(bad_level)

    def test_catalog_is_honest_and_live_unreachable(self):
        cat = qs.get_signals_v2_catalog()
        assert cat["execution_rule"] == "SIGNAL_T_FILL_T_PLUS_1"
        assert cat["live_authorized"] == "UNREACHABLE"
        assert cat["default_fee_schedule"]["taker_fee_bps"] == 4.5
        assert cat["default_fee_schedule"]["maker_fee_bps"] == 1.5
        assert len(cat["signals"]) == 4
        assert [s["rank"] for s in cat["signals"]] == [1, 2, 3, 4]
        for s in cat["signals"]:
            assert s["data_level"] in {"L1", "L2_AGGREGATED"}
            assert "L3" not in s["data_level"]


class TestRank1MultilevelOFIAndLeeReady:
    def test_multilevel_ofi_l1_matches_existing_v1(self):
        pb, pa = [[100.0, 10.0], [99.0, 20.0]], [[101.0, 5.0], [102.0, 8.0]]
        cb, ca = [[100.0, 14.0], [99.0, 17.0]], [[101.5, 4.0], [102.0, 11.0]]
        res1 = qs.compute_multilevel_ofi_event(pb, pa, cb, ca, depth=1)
        expected_l1 = ms_v1.compute_ofi_event(100.0, 10.0, 101.0, 5.0, 100.0, 14.0, 101.5, 4.0)
        assert res1["ofi"] == pytest.approx(expected_l1)
        assert res1["levels_used"] == 1

    def test_multilevel_ofi_exact_sum_and_weights(self):
        # L1 bid unchanged price +4 qty, L1 ask moved up (prev ask qty +5) => e0 = 9
        # L2 bid unchanged price -3 qty, L2 ask unchanged price +3 qty => e1 = -3 - 3 = -6
        pb, pa = [[100.0, 10.0], [99.0, 20.0]], [[101.0, 5.0], [102.0, 8.0]]
        cb, ca = [[100.0, 14.0], [99.0, 17.0]], [[101.5, 4.0], [102.0, 11.0]]
        eq = qs.compute_multilevel_ofi_event(pb, pa, cb, ca, depth=2, weight_scheme="equal")
        assert eq["level_ofis"] == pytest.approx([9.0, -6.0])
        assert eq["ofi"] == pytest.approx(3.0)

        wt = qs.compute_multilevel_ofi_event(pb, pa, cb, ca, depth=2, weights=[1.0, 0.5])
        assert wt["ofi"] == pytest.approx(1.0 * 9.0 + 0.5 * (-6.0))

    def test_causal_rolling_zscore_zero_lookahead(self):
        base = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
        mutated = base[:5] + [99999.0, -99999.0, 50000.0]
        z_base = qs.causal_rolling_zscore(base, window=4, min_periods=3)
        z_mut = qs.causal_rolling_zscore(mutated, window=4, min_periods=3)
        # First 5 indices must be bit-for-bit identical regardless of future shock
        for i in range(5):
            assert z_base[i] == z_mut[i]
        assert z_base[0] is None and z_base[1] is None
        # Verify exact value at index 3: window [1,2,3,4], mean=2.5, std=sqrt(1.25)
        assert z_base[3] == pytest.approx((4.0 - 2.5) / math.sqrt(1.25))

    def test_lee_ready_quote_rule_and_tick_test_fallback(self):
        # 1. Explicit side takes precedence over quote rule
        assert qs.classify_trade_lee_ready(99.0, bid=100.0, ask=102.0, side="buy") == {
            "sign": 1, "rule": "EXPLICIT_SIDE",
        }
        # 2. Quote rule: mid = 101.0
        assert qs.classify_trade_lee_ready(101.5, bid=100.0, ask=102.0)["sign"] == 1
        assert qs.classify_trade_lee_ready(100.5, bid=100.0, ask=102.0)["sign"] == -1
        # 3. Exact midpoint -> tick test fallback (uptick, downtick, zero-tick carry)
        mid_up = qs.classify_trade_lee_ready(101.0, bid=100.0, ask=102.0, prev_price=100.5)
        assert mid_up["sign"] == 1 and "UPTICK" in mid_up["rule"]
        mid_dn = qs.classify_trade_lee_ready(101.0, bid=100.0, ask=102.0, prev_price=101.5)
        assert mid_dn["sign"] == -1 and "DOWNTICK" in mid_dn["rule"]
        mid_zero = qs.classify_trade_lee_ready(101.0, bid=100.0, ask=102.0, prev_price=101.0, prev_sign=-1)
        assert mid_zero["sign"] == -1 and "ZERO_TICK" in mid_zero["rule"]
        # 4. Missing quote -> pure tick test
        seq = qs.classify_trades_lee_ready([
            {"price": 100.0, "qty": 2.0},
            {"price": 100.5, "qty": 3.0},  # uptick -> buy
            {"price": 100.5, "qty": 1.0},  # zero tick -> carry buy
            {"price": 99.8, "qty": 2.0},   # downtick -> sell
        ])
        assert seq["buy_volume"] == pytest.approx(4.0)
        assert seq["sell_volume"] == pytest.approx(2.0)
        assert seq["trade_imbalance"] == pytest.approx((4.0 - 2.0) / 6.0)

    def test_rank1_combined_score_exact_formula(self):
        books = []
        for i in range(12):
            # Vary bid size and buy/sell volume to produce finite non-zero z-scores
            b_qty = 10.0 + (i % 5) * 3.0 + (20.0 if i == 11 else 0.0)
            books.append(
                _make_book(
                    1000 + i * 1000,
                    [[100.0, b_qty], [99.0, 15.0]],
                    [[101.0, 10.0], [102.0, 15.0]],
                    buy_volume=50.0 + i * 5.0 + (80.0 if i == 11 else 0.0),
                    sell_volume=50.0,
                )
            )
        res = qs.compute_rank1_ofi_ti_signal(
            books, depth=2, window=6, min_periods=4, min_samples=30,
            alpha=0.65, beta=0.35, entry_z=1.0,
        )
        assert res["data_level"] == "L2_AGGREGATED"
        assert res["status"] == "INSUFFICIENT_DATA"  # 12 < 30
        assert res["has_edge"] is False
        zo = res["z_ofi_series"][-1]
        zt = res["z_ti_series"][-1]
        assert zo is not None and zt is not None
        assert res["score_series"][-1] == pytest.approx(0.65 * zo + 0.35 * zt)


class TestRank2StoikovMicroprice:
    def test_l1_exact_math_and_l2_topk_identity(self):
        bids = [[100.0, 12.0], [99.5, 8.0]]
        asks = [[102.0, 4.0], [102.5, 16.0]]
        # L1: mid=101, spread=2, I=(12-4)/16=0.5, M=(102*12+100*4)/16=101.5, d=(101.5-101)/2=0.25
        mp1 = qs.compute_l2_microprice(bids, asks, top_k=1)
        assert mp1["mid"] == pytest.approx(101.0)
        assert mp1["l1_queue_imbalance"] == pytest.approx(0.5)
        assert mp1["l1_microprice"] == pytest.approx(101.5)
        assert mp1["l1_deviation_d"] == pytest.approx(0.25)
        assert mp1["l2_microprice"] == pytest.approx(mp1["l1_microprice"])
        assert mp1["l2_deviation_d"] == pytest.approx(mp1["l1_deviation_d"])

        # L2 (k=2, decay=0): Vb=20, Va=20 => I_k=0
        # VWAP_b = (100*12 + 99.5*8)/20 = 99.8
        # VWAP_a = (102*4 + 102.5*16)/20 = 102.4
        # M_k = (102.4*20 + 99.8*20)/40 = 101.1
        mp2 = qs.compute_l2_microprice(bids, asks, top_k=2, decay=0.0)
        assert mp2["l2_queue_imbalance"] == pytest.approx(0.0)
        assert mp2["l2_microprice"] == pytest.approx(101.1)
        assert mp2["l2_deviation_d"] == pytest.approx((101.1 - 101.0) / 2.0)

    def test_rank2_signal_small_sample_honest(self):
        books = [_make_book(1000 * i, [[100.0, 20.0]], [[101.0, 5.0]]) for i in range(5)]
        res = qs.compute_rank2_microprice_signal(books, top_k=1, entry_d=0.2, min_samples=30)
        assert res["status"] == "INSUFFICIENT_DATA"
        assert res["has_edge"] is False
        assert res["signal"] == "LONG"
        assert res["data_level"] == "L2_AGGREGATED"


class TestRank3LiquidationCascade:
    def test_rejects_modeled_heatmap_as_non_realized(self):
        fake_events = [
            {"ts_ms": 1000, "side": "LONG", "notional_usd": 5_000_000, "source_type": "coinglass_heatmap"},
            {"ts_ms": 2000, "side": "LONG", "notional_usd": 3_000_000, "is_realized": False},
        ]
        res = qs.compute_rank3_liquidation_cascade(
            fake_events, now_ts_ms=5000, modeled_heatmap={"clusters": [100, 99]},
        )
        assert res["status"] == "NON_REALIZED"
        assert res["signal"] == "NONE"
        assert res["has_edge"] is False
        assert res["C_tw"] == 0.0
        assert res["rejected_non_realized_count"] == 2
        assert res["heatmap_rejection"]["label"] == "NON_REALIZED"
        assert res["heatmap_rejection"]["used_in_signal"] is False

    def test_continuation_setup_exact_math_and_excludes_future(self):
        events = [
            {"ts_ms": 10_000, "side": "LONG", "notional_usd": 800_000, "is_realized": True},
            {"ts_ms": 20_000, "side": "SHORT", "notional_usd": 200_000, "is_realized": True},
            # Modeled event must be excluded from C_tw and R_tw
            {"ts_ms": 25_000, "side": "SHORT", "notional_usd": 9_000_000, "source_type": "modeled_heatmap"},
            # Future event > now_ts_ms must be excluded
            {"ts_ms": 99_000, "side": "SHORT", "notional_usd": 9_000_000, "is_realized": True},
        ]
        res = qs.compute_rank3_liquidation_cascade(
            events,
            now_ts_ms=60_000,
            window_ms=60_000,
            oi_prev=100_000_000.0,
            oi_now=99_000_000.0,
            price_start=100.0,
            price_now=98.5,
            min_cascade_usd=500_000.0,
            min_imbalance=0.5,
            min_oi_drop_pct=-0.002,
            min_samples=2,
        )
        assert res["C_tw"] == pytest.approx(1_000_000.0)
        assert res["R_tw"] == pytest.approx((800_000.0 - 200_000.0) / 1_000_000.0)
        assert res["delta_oi"] == pytest.approx(-1_000_000.0)
        assert res["rejected_non_realized_count"] == 1
        assert res["setup"] == "CONTINUATION"
        assert res["signal"] == "SHORT"
        assert res["data_level"] == "L1"
        assert res["has_edge"] is False

    def test_post_cascade_reclaim_setup(self):
        events = [
            # Prior window [0, 60_000): heavy long liquidations
            {"ts_ms": 10_000, "side": "LONG", "notional_usd": 900_000, "is_realized": True},
            {"ts_ms": 20_000, "side": "SHORT", "notional_usd": 100_000, "is_realized": True},
            # Active window [60_000, 120_000]: cooled off
            {"ts_ms": 90_000, "side": "LONG", "notional_usd": 100_000, "is_realized": True},
        ]
        res = qs.compute_rank3_liquidation_cascade(
            events,
            now_ts_ms=120_000,
            window_ms=60_000,
            reclaim_lookback_ms=120_000,
            price_now=101.0,
            reclaim_anchor_price=100.0,
            min_cascade_usd=500_000.0,
            min_imbalance=0.5,
            cool_ratio=0.4,
            min_samples=2,
        )
        assert res["setup"] == "POST_CASCADE_RECLAIM"
        assert res["signal"] == "LONG"


class TestRank4CrossVenueLeadLag:
    def test_clock_skew_global_offset_rejected(self):
        leader = [{"ts_ms": 1000, "mid": 100.0}, {"ts_ms": 2000, "mid": 101.0}]
        follower = [{"ts_ms": 1000, "mid": 100.0}, {"ts_ms": 2000, "mid": 100.0}]
        res = qs.compute_rank4_lead_lag(
            leader, follower, max_clock_skew_ms=250, estimated_clock_offset_ms=500.0,
        )
        assert res["status"] == "CLOCK_SKEW_REJECTED"
        assert res["tradable"] is False
        assert res["signal"] == "NONE"

    def test_clock_skew_per_pair_rejected(self):
        leader = [{"ts_ms": 1000, "mid": 100.0}]
        follower = [{"ts_ms": 2000, "mid": 100.0}]  # 1000 ms stale > 250 ms limit
        res = qs.compute_rank4_lead_lag(leader, follower, max_clock_skew_ms=250)
        assert res["status"] == "CLOCK_SKEW_REJECTED"
        assert res["matched_pairs"] == 0
        assert res["clock_skew_rejected"] == 1

    def test_two_leg_fee_hurdle_filters_small_gap_and_passes_large_gap(self):
        # Default hurdle = 4.5 + 4.5 + 1.0 + 2*1.0 = 12.0 bps
        leader_small = [{"ts_ms": 1000, "mid": 100.0}, {"ts_ms": 2000, "mid": 100.08}]   # +8 bps
        follower_small = [{"ts_ms": 1000, "mid": 100.0}, {"ts_ms": 2000, "mid": 100.00}] # 0 bps
        r_small = qs.compute_rank4_lead_lag(
            leader_small, follower_small, max_clock_skew_ms=100, min_samples=2,
        )
        assert r_small["latest_gap_bps"] == pytest.approx(8.0)
        assert r_small["fee_hurdle"]["total_hurdle_bps"] == pytest.approx(12.0)
        assert r_small["tradable"] is False
        assert r_small["signal"] == "NONE"
        assert r_small["blocked_reason"] == "BELOW_TWO_LEG_FEE_HURDLE"

        leader_big = [{"ts_ms": 1000, "mid": 100.0}, {"ts_ms": 2000, "mid": 100.25}]     # +25 bps
        follower_big = [{"ts_ms": 1000, "mid": 100.0}, {"ts_ms": 2000, "mid": 100.00}]   # 0 bps
        r_big = qs.compute_rank4_lead_lag(
            leader_big, follower_big, max_clock_skew_ms=100, min_samples=2,
        )
        assert r_big["latest_gap_bps"] == pytest.approx(25.0)
        assert r_big["tradable"] is True
        assert r_big["signal"] == "LONG"


class TestNetOfFeeEvaluatorNoLookahead:
    def test_signal_t_fills_strictly_at_t_plus_1(self):
        obs = [
            {"ts_ms": 0, "open": 100.0, "close": 100.0, "spread_bps": 1.0},
            {"ts_ms": 60_000, "open": 105.0, "close": 105.0, "spread_bps": 1.0},
            {"ts_ms": 120_000, "open": 106.0, "close": 110.0, "spread_bps": 1.0},
        ]
        # Signal at t=0 -> MUST enter at obs[1]["open"] = 105.0, exit at obs[2]["close"] = 110.0
        # Signal at t=2 (last bar) -> MUST be unfilled_end_of_series
        signals = [1, 0, 1]
        res = qs.evaluate_signal_series_net_of_fee(obs, signals, hold_bars=1, min_samples=1)
        assert len(res["trades"]) == 1
        assert res["unfilled_end_of_series"] == 1
        tr = res["trades"][0]
        assert tr["signal_idx"] == 0
        assert tr["entry_idx"] == 1
        assert tr["entry_price"] == pytest.approx(105.0)
        assert tr["exit_price"] == pytest.approx(110.0)

        # Mutating obs[0]["close"] must NOT change any fill or pnl
        obs_mut = [dict(o) for o in obs]
        obs_mut[0]["close"] = 1.0
        res_mut = qs.evaluate_signal_series_net_of_fee(obs_mut, signals, hold_bars=1, min_samples=1)
        assert res_mut["trades"][0]["entry_price"] == res["trades"][0]["entry_price"]
        assert res_mut["trades"][0]["net_return_bps"] == res["trades"][0]["net_return_bps"]

    def test_exact_costs_spread_filter_and_2x_stress_degradation(self):
        # Craft 32 non-overlapping winning trades each gaining +18 bps gross.
        # 1x cost (Hyperliquid Tier-0 taker/taker):
        #   fees = 4.5 + 4.5 = 9.0 bps
        #   spread = 0.5*1 + 0.5*1 = 1.0 bps
        #   slip = 1.0 + 1.0 = 2.0 bps
        #   funding = 1.0 * (60_000 / 28_800_000) = 1/480 bps
        #   total ≈ 12.002083 bps -> net ≈ +5.9979 bps (positive!)
        # 2x cost:
        #   total ≈ 24.004167 bps -> net ≈ -6.0042 bps (negative!) -> FRAGILE_COST_SENSITIVE
        obs = []
        signals = []
        t = 0
        for i in range(32):
            obs.append({"ts_ms": t, "open": 100.0, "close": 100.0, "spread_bps": 1.0})
            signals.append(1)
            t += 60_000
            obs.append({"ts_ms": t, "open": 100.0, "close": 100.0, "spread_bps": 1.0})
            signals.append(0)
            t += 60_000
            obs.append({"ts_ms": t, "open": 100.18, "close": 100.18, "spread_bps": 1.0})
            signals.append(0)
            t += 60_000
        # Add one wide-spread signal that MUST be rejected by spread filter
        obs.append({"ts_ms": t, "open": 100.0, "close": 100.0, "spread_bps": 1.0})
        signals.append(1)
        obs.append({"ts_ms": t + 60_000, "open": 100.0, "close": 100.0, "spread_bps": 25.0})
        signals.append(0)
        obs.append({"ts_ms": t + 120_000, "open": 101.0, "close": 101.0, "spread_bps": 1.0})
        signals.append(0)

        fm = qs.FeeModel(
            taker_fee_bps=4.5, maker_fee_bps=1.5, slippage_bps_per_side=1.0,
            spread_bps=1.0, funding_bps_per_8h=1.0, max_spread_bps=15.0,
        )
        res = qs.evaluate_signal_series_net_of_fee(obs, signals, fee_model=fm, hold_bars=1, min_samples=30)
        assert res["rejected_spread_filter"] == 1
        assert res["metrics"]["n_trades"] == 32
        expected_1x_cost = 9.0 + 1.0 + 2.0 + (1.0 * 60_000 / 28_800_000.0)
        assert res["metrics"]["avg_cost_bps"] == pytest.approx(expected_1x_cost, rel=1e-6)
        assert res["stress_2x"]["avg_cost_bps"] == pytest.approx(2.0 * expected_1x_cost, rel=1e-6)
        assert res["metrics"]["avg_net_bps"] > 0.0
        assert res["stress_2x"]["avg_net_bps"] < 0.0
        assert res["status"] == "FRAGILE_COST_SENSITIVE"
        assert res["has_edge"] is False
