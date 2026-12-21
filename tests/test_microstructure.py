"""Unit tests: L2 book, microstructure features, trade flow (no network)."""
import pytest

from yq import microstructure as ms
from yq.orderbook import LocalOrderBook, parse_levels
from yq.tradeflow import TradeWindow, interpret_aggressor


# --------------------------------------------------------------------------- helpers
def snapshot_book(last_id: int = 100) -> LocalOrderBook:
    book = LocalOrderBook("BTCUSDT", max_levels=50)
    res = book.apply_snapshot({
        "last_update_id": last_id,
        # deliberately unsorted input: book must sort best-first
        "bids": [["99", "2"], ["100", "5"], ["98", "1"]],
        "asks": [["103", "1"], ["101", "4"], ["102", "2"]],
        "event_ts_ms": 1000, "receive_ts_ms": 1001,
    })
    assert res["applied"] and res["status"] == "SYNCING"
    return book


def bridged_book(last_id: int = 100) -> LocalOrderBook:
    book = snapshot_book(last_id)
    res = book.apply_delta({"first_update_id": last_id, "last_update_id": last_id + 1,
                            "prev_update_id": last_id - 1, "bids": [], "asks": [],
                            "event_ts_ms": 1002, "receive_ts_ms": 1003})
    assert res["applied"] and res["status"] == "VALID"
    return book


def delta(u_prev: int, first: int, last: int, bids=None, asks=None, ts: int = 2000) -> dict:
    return {"first_update_id": first, "last_update_id": last, "prev_update_id": u_prev,
            "bids": bids or [], "asks": asks or [], "event_ts_ms": ts, "receive_ts_ms": ts + 1}


# --------------------------------------------------------------------------- book
def test_parse_levels_validates():
    out = parse_levels([["100.5", "2"], [101, 0]])
    assert str(out[0][0]) == "100.5" and out[1][1] == 0
    with pytest.raises(ValueError):
        parse_levels([["abc", "1"]])
    with pytest.raises(ValueError):
        parse_levels([["-1", "1"]])
    with pytest.raises(ValueError):
        parse_levels([["1", "-1"]])
    with pytest.raises(ValueError):
        parse_levels("bad")


def test_book_syncing_not_trusted_until_bridge():
    book = snapshot_book()
    assert book.get_book_status()["status"] == "SYNCING"
    assert book.get_best_bid() is None and book.get_best_ask() is None
    assert book.get_mid_price() is None and book.get_spread() is None
    assert book.get_microprice() is None and book.get_book_imbalance() is None
    assert book.get_order_book(5)["bids"] == [] and book.get_order_book(5)["valid"] is False

    res = book.apply_delta(delta(99, 100, 100, bids=[["100", "6"]]))
    assert res["applied"] and res["reason"] == "BRIDGED_SNAPSHOT"
    assert book.get_book_status()["status"] == "VALID"
    assert book.get_best_bid() == (100.0, 6.0)
    assert book.get_best_ask() == (101.0, 4.0)


def test_best_bid_ask_sorted_and_features():
    book = bridged_book()
    ob = book.get_order_book(2)
    assert ob["valid"] is True and ob["status"] == "VALID"
    assert ob["bids"] == [[100.0, 5.0], [99.0, 2.0]]
    assert ob["asks"] == [[101.0, 4.0], [102.0, 2.0]]
    assert ob["mid"] == pytest.approx(100.5)
    assert book.get_spread() == pytest.approx(1.0)
    assert ob["spread_bps"] == pytest.approx(1.0 / 100.5 * 10_000.0)
    # microprice = (ask*bid_qty + bid*ask_qty) / (bid_qty + ask_qty)
    assert book.get_microprice() == pytest.approx((101 * 5 + 100 * 4) / 9.0)
    # OBI(1) = (5-4)/(5+4)
    assert book.get_book_imbalance(1) == pytest.approx(1.0 / 9.0)
    assert book.get_book_imbalance(20) == pytest.approx((8.0 - 7.0) / 15.0)


def test_zero_qty_removes_level_and_missing_level_removal_is_normal():
    book = bridged_book()
    r = book.apply_delta(delta(101, 102, 102, bids=[["99", "0"]], asks=[["103", "0"], ["102", "9"]]))
    assert r["applied"] and r["reason"] == "OK"
    assert book.get_best_bid() == (100.0, 5.0)
    assert [b[0] for b in book.get_order_book(5)["bids"]] == [100.0, 98.0]
    assert [a[1] for a in book.get_order_book(5)["asks"]] == [4.0, 9.0]
    assert book.last_update_id == 102


def test_duplicate_and_stale_depth_is_ignored():
    book = bridged_book()
    r = book.apply_delta(delta(100, 100, 101, bids=[["100", "999"]]))
    assert r["applied"] is False and r["reason"] == "DUPLICATE_OR_STALE"
    assert book.get_book_status()["status"] == "VALID"
    assert book.get_best_bid() == (100.0, 5.0)
    assert book.duplicate_count == 1


def test_sequence_gap_invalidates_book_and_blocks_getters():
    book = bridged_book()
    r = book.apply_delta(delta(999, 106, 107, bids=[["100", "7"]]))
    assert r["applied"] is False and r["need_snapshot"] is True
    assert r["reason"] == "SEQUENCE_GAP"
    assert r["expected_prev"] == 101 and r["got_prev"] == 999
    assert book.get_book_status()["status"] == "INVALID"
    assert book.gap_count == 1
    assert book.get_best_bid() is None and book.get_best_ask() is None
    assert book.get_order_book(5)["bids"] == []
    assert ms.compute_book_features([], [])["book_status"] == "MISSING"
    # further deltas cannot recover without a new snapshot
    r2 = book.apply_delta(delta(107, 108, 108, bids=[["100", "1"]]))
    assert r2["applied"] is False and r2["reason"] == "BOOK_INVALID" and r2["need_snapshot"] is True


def test_missing_prev_id_and_gap_after_snapshot_invalidate():
    book = bridged_book()
    r = book.apply_delta({"first_update_id": 102, "last_update_id": 102, "bids": [["100", "1"]]})
    assert r["reason"] == "MISSING_PREV_ID" and r["need_snapshot"] is True
    assert book.get_book_status()["status"] == "INVALID"

    book2 = snapshot_book(200)
    r2 = book2.apply_delta(delta(199, 205, 205, bids=[["100", "1"]]))
    assert r2["reason"] == "GAP_AFTER_SNAPSHOT" and r2["need_snapshot"] is True
    assert book2.get_book_status()["status"] == "INVALID"


def test_resync_after_gap_restores_valid_book():
    book = bridged_book()
    assert book.apply_delta(delta(500, 600, 600))["reason"] == "SEQUENCE_GAP"
    assert book.get_book_status()["status"] == "INVALID"
    res = book.apply_snapshot({"last_update_id": 700, "bids": [["100", "3"]], "asks": [["101", "2"]],
                               "event_ts_ms": 3000, "receive_ts_ms": 3001})
    assert res["applied"] and res["status"] == "SYNCING"
    r = book.apply_delta(delta(699, 700, 701, bids=[["100", "4"]]))
    assert r["applied"] and r["reason"] == "BRIDGED_SNAPSHOT"
    assert book.get_book_status()["status"] == "VALID"
    assert book.get_best_bid() == (100.0, 4.0)
    assert book.resync_count == 1


def test_malformed_delta_never_partially_applies():
    book = bridged_book()
    r = book.apply_delta(delta(101, 102, 102, bids=[["98", "3"], ["bad", "1"]]))
    assert r["applied"] is False and r["reason"] == "MALFORMED_LEVELS"
    assert book.get_best_bid() == (100.0, 5.0)
    r2 = book.apply_delta({"first_update_id": "x", "last_update_id": 5})
    assert r2["reason"] == "MALFORMED_IDS"
    r3 = book.apply_delta(delta(101, 110, 105))
    assert r3["reason"] == "MALFORMED_IDS"


def test_crossed_or_empty_snapshot_is_invalid():
    book = LocalOrderBook("BTCUSDT")
    book.apply_snapshot({"last_update_id": 1, "bids": [["101", "1"]], "asks": [["100", "1"]]})
    book.apply_delta(delta(1, 1, 2))  # bridges, but book is crossed
    assert book.get_book_status()["status"] != "VALID"
    assert book.is_valid() is False
    assert book.get_best_bid() is None
    book2 = LocalOrderBook("BTCUSDT")
    res = book2.apply_snapshot({"last_update_id": 1, "bids": [], "asks": []})
    assert res["status"] == "INVALID" and res["reason"] == "EMPTY_SNAPSHOT"


def test_book_max_levels_cap_keeps_best_levels():
    book = LocalOrderBook("BTCUSDT", max_levels=10)
    bids = [[str(100 - i), "1"] for i in range(25)]
    asks = [[str(101 + i), "1"] for i in range(25)]
    book.apply_snapshot({"last_update_id": 1, "bids": bids, "asks": asks})
    book.apply_delta(delta(1, 1, 2))
    assert len(book.bids) == 10 and len(book.asks) == 10
    assert max(book.bids) == 100 and min(book.asks) == 101
    assert book.get_order_book(50)["level_count_bid"] == 10


# --------------------------------------------------------------------------- microstructure
def test_microprice_and_obi_formulas():
    bids = [[100.0, 2.0], [99.0, 3.0]]
    asks = [[101.0, 1.0], [102.0, 5.0]]
    f = ms.compute_book_features(bids, asks)  # default: top-5 and top-20
    assert f["valid"] is True and f["book_status"] == "OK"
    assert f["microprice"] == pytest.approx((101 * 2 + 100 * 1) / 3)
    assert f["mid"] == pytest.approx(100.5)
    assert f["spread"] == pytest.approx(1.0)
    assert f["spread_bps"] == pytest.approx(1.0 / 100.5 * 10_000)
    assert f["obi_5"] == pytest.approx((5.0 - 6.0) / 11.0)
    assert f["obi_20"] == pytest.approx((5.0 - 6.0) / 11.0)
    assert f["bid_depth_5"] == 5.0 and f["ask_depth_5"] == 6.0
    assert f["bid_depth_20"] == 5.0 and f["ask_depth_20"] == 6.0
    assert f["microprice_dev_bps"] == pytest.approx((f["microprice"] - f["mid"]) / f["mid"] * 10_000, abs=1e-6)
    f1 = ms.compute_book_features(bids, asks, obi_levels=1, deep_levels=2)
    assert f1["obi_5"] == pytest.approx((2.0 - 1.0) / 3.0)
    assert f1["obi_20"] == pytest.approx((5.0 - 6.0) / 11.0)


def test_weighted_depth_imbalance_and_liquidity_gaps():
    bids = [[100.0, 2.0], [99.0, 4.0]]
    asks = [[101.0, 1.0], [102.0, 1.0]]
    w = ms.weighted_depth_imbalance(bids, asks, 2)
    # level0: 1 * (2-1)/3 ; level1: 0.5 * (4-1)/5 ; normalised by 1.5
    assert w == pytest.approx((1 * (1 / 3) + 0.5 * (3 / 5)) / 1.5)
    assert ms.weighted_depth_imbalance([], asks) is None
    gaps = ms.liquidity_gaps([[100.0, 1], [99.0, 1]], [[101.0, 1], [103.0, 1]], levels_n=2, gap_threshold_bps=10.0)
    assert gaps["bid_gap_max_bps"] == pytest.approx(1 / 100 * 10_000)
    assert gaps["ask_gap_max_bps"] == pytest.approx(2 / 101 * 10_000)
    assert gaps["gap_count_over_threshold"] == 2
    assert ms.liquidity_gaps([[100.0, 1]], [[101.0, 1]]) is None


def test_depth_changes():
    dc = ms.depth_changes([[100, 2], [99, 1]], [[101, 2]], [[100, 3], [98, 4]], [[101, 2], [102, 1]], levels_n=3)
    assert dc["bid_levels_added"] == 1 and dc["bid_levels_removed"] == 1 and dc["bid_levels_changed"] == 1
    assert dc["bid_depth_change_qty"] == pytest.approx((3 + 4) - (2 + 1))
    assert dc["ask_levels_added"] == 1 and dc["ask_depth_change_qty"] == pytest.approx(1.0)
    assert ms.depth_changes(None, None, [], []) is None


def test_update_rate():
    r = ms.update_rate([900, 1500, 1800, 1800, 2000], 2000, window_ms=1000)
    assert r["updates_in_window"] == 4  # (1000, 2000]: 1500, 1800, 1800, 2000
    assert r["update_rate_per_sec"] == 4.0
    assert r["mean_update_interval_ms"] == pytest.approx((300 + 0 + 200) / 3, abs=1e-3)
    assert ms.update_rate([], 1000)["update_rate_per_sec"] == 0.0


def test_invalid_books_are_rejected():
    for bids, asks, flag in [
        ([[100.0, 1]], [[100.0, 1]], "CROSSED_BOOK"),
        ([[100.0, 1]], [[99.0, 1]], "CROSSED_BOOK"),
        ([[100.0, 1]], [], "ONE_SIDED_BOOK"),
        ([[99.0, 1], [100.0, 1]], [[101.0, 1]], "UNSORTED_LEVELS"),
        ([[100.0, 1]], [[102.0, 1], [101.0, 1]], "UNSORTED_LEVELS"),
        ([[100.0, -1]], [[101.0, 1]], "BAD_LEVEL"),
    ]:
        f = ms.compute_book_features(bids, asks)
        assert f["valid"] is False and f["book_status"] == "INVALID", (bids, asks)
        assert flag in f["flags"]
        assert f["microprice"] is None and f["obi_5"] is None
    assert ms.validate_book([[99.0, 1]], [[100.0, 1]]) is True
    assert ms.validate_book([[99.0, 1]], [[98.0, 1]]) is False
    assert ms.compute_book_features([], [])["book_status"] == "MISSING"


def test_ofi_only_from_consecutive_valid_top_of_book():
    prev = {"bid": 100.0, "bid_qty": 2.0, "ask": 101.0, "ask_qty": 3.0}
    up = {"bid": 100.5, "bid_qty": 2.0, "ask": 101.0, "ask_qty": 3.0}
    assert ms.ofi_from_top(prev, up) > 0
    assert ms.ofi_from_top(prev, prev) == 0.0
    assert ms.ofi_from_top(None, up) is None
    assert ms.ofi_from_top(prev, {"bid": 100}) is None


# --------------------------------------------------------------------------- trade flow
def trade(tid, px, qty, buyer_maker, ts, agg=None, first=None, last=None):
    return {"trade_id": tid, "agg_trade_id": agg if agg is not None else tid, "first_trade_id": first,
            "last_trade_id": last, "px": px, "qty": qty, "aggressor": interpret_aggressor(buyer_maker),
            "buyer_maker": buyer_maker, "exchange_ts_ms": ts, "receive_ts_ms": ts + 5}


def test_aggressor_interpretation():
    assert interpret_aggressor(False) == "BUY"
    assert interpret_aggressor(True) == "SELL"
    assert interpret_aggressor(None) == "UNKNOWN"
    assert interpret_aggressor("yes") == "UNKNOWN"


def test_trade_window_delta_and_cvd():
    w = TradeWindow(windows_ms=(1000, 5000, 60000))
    assert w.add_trade(trade(1, 100.0, 2.0, False, 10_000))["delta"] == 2.0      # BUY
    assert w.add_trade(trade(2, 100.0, 0.5, True, 10_500))["delta"] == -0.5     # SELL
    assert w.add_trade(trade(3, 100.5, 1.0, False, 12_000))["delta"] == 1.0     # BUY
    s = w.snapshot(12_500)
    assert s["cvd"] == pytest.approx(2.5)
    assert s["buy_volume_total"] == pytest.approx(3.0)
    assert s["sell_volume_total"] == pytest.approx(0.5)
    w1 = s["windows"]["1000"]
    assert w1["trade_count"] == 1 and w1["delta"] == pytest.approx(1.0)         # only ts 12_000
    w5 = s["windows"]["5000"]
    assert w5["buy_volume"] == pytest.approx(3.0) and w5["sell_volume"] == pytest.approx(0.5)
    assert w5["delta"] == pytest.approx(2.5)
    assert w5["trade_intensity_per_sec"] == pytest.approx(3 / 5.0)
    assert w5["vwap"] == pytest.approx((100 * 2 + 100 * 0.5 + 100.5 * 1) / 3.5, rel=1e-4)
    assert s["instrument_note"].startswith("aggregated fills")
    # delta comes from trades, never from the book
    assert "ofi" not in s


def test_trade_duplicates_and_invalid_rejected():
    w = TradeWindow()
    assert w.add_trade(trade(10, 100.0, 1.0, False, 1000))["added"] is True
    dup = w.add_trade(trade(10, 100.0, 1.0, False, 1000))
    assert dup["added"] is False and dup["duplicate"] is True
    assert w.cvd == pytest.approx(1.0)
    assert w.trade_count_total == 1
    assert w.add_trade(trade(11, -1, 1.0, False, 1000))["reason"] == "INVALID_TRADE"
    assert w.add_trade(trade(12, 100.0, 0, False, 1000))["reason"] == "INVALID_TRADE"
    s = w.snapshot(2000)
    assert s["duplicate_count"] == 1
    assert w.recent_trades(5)[0]["trade_id"] == 10


def test_trade_sequence_gap_detected():
    w = TradeWindow()
    w.add_trade(trade(100, 100.0, 1.0, False, 1000, first=1000, last=1000))
    w.add_trade(trade(101, 100.0, 1.0, True, 1010, first=1001, last=1001))
    assert w.sequence_gaps == 0
    w.add_trade(trade(105, 100.0, 1.0, False, 1020, first=1005, last=1005))
    assert w.sequence_gaps == 2  # agg id gap + raw trade id gap
    assert w.snapshot(1030)["sequence_gaps"] == 2
