"""Phase 14.5 behavioral tests: Binance Vision aggTrades streaming, PIT causality,
walk-forward execution, WS reconnect hardening, and LIVE_AUTHORIZED invariant.
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any

import pytest

from yq.data.binance_vision import (
    aggregate_aggtrades_stream_to_5m_bars,
    parse_klines_csv_stream,
    parse_metrics_csv_stream,
)
from yq.data.evidence_factory import BinancePublicStreamCollector, ParquetBatchWriter
from yq.live_execution import LIVE_AUTHORIZED
from yq.research.vision_walkforward import (
    UNAVAILABLE_IN_VISION_ARCHIVE,
    UNAVAILABLE_STRATEGY_IDS,
    build_pit_fused_snapshot,
    generate_symbol_signals,
    render_leaderboard_markdown,
    run_vision_walk_forward,
)


def _sample_aggtrades_rows() -> list[list[str]]:
    base_ts = 1_700_000_100_000  # aligned inside a 5m bucket
    bucket0 = (base_ts // 300_000) * 300_000
    bucket1 = bucket0 + 300_000
    return [
        ["agg_trade_id", "price", "quantity", "first_trade_id", "last_trade_id", "transact_time", "is_buyer_maker"],
        ["1", "100.0", "2.0", "1", "1", str(bucket0 + 1000), "false"],   # aggressive BUY: +2 @ 100
        ["2", "101.0", "3.0", "2", "2", str(bucket0 + 2000), "false"],   # aggressive BUY: +3 @ 101
        ["3", "100.5", "1.0", "3", "3", str(bucket0 + 3000), "true"],    # aggressive SELL: -1 @ 100.5
        ["4", "99.0", "4.0", "4", "4", str(bucket1 + 1000), "true"],     # aggressive SELL: -4 @ 99
        ["5", "99.5", "1.0", "5", "5", str(bucket1 + 2000), "false"],    # aggressive BUY: +1 @ 99.5
    ]


def test_aggtrades_streaming_exact_orderflow_metrics():
    bars = aggregate_aggtrades_stream_to_5m_bars(_sample_aggtrades_rows(), "BTCUSDT", large_trade_usd=250.0)
    assert len(bars) == 2

    b0, b1 = bars[0], bars[1]
    assert b0["symbol"] == "BTCUSDT"
    assert b0["data_mode"] == "HISTORICAL_BINANCE_VISION"
    assert b0["buy_vol"] == pytest.approx(5.0)
    assert b0["sell_vol"] == pytest.approx(1.0)
    assert b0["delta"] == pytest.approx(4.0)
    assert b0["cvd"] == pytest.approx(4.0)
    assert b0["volume_imbalance"] == pytest.approx(4.0 / 6.0, rel=1e-4)
    expected_vwap0 = (2.0 * 100.0 + 3.0 * 101.0 + 1.0 * 100.5) / 6.0
    assert b0["vwap"] == pytest.approx(expected_vwap0, rel=1e-4)
    assert b0["val"] <= b0["poc_price"] <= b0["vah"]
    assert b0["large_trade_count"] == 1  # 3.0 * 101.0 = 303 >= 250

    # Bar 1 CVD accumulates across bars
    assert b1["delta"] == pytest.approx(-3.0)
    assert b1["cvd"] == pytest.approx(1.0)


def test_klines_and_metrics_parsers():
    k_rows = [
        ["open_time", "open", "high", "low", "close", "volume", "close_time", "quote_volume", "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"],
        ["1700000100000", "100", "102", "99", "101", "50", "1700000399999", "5050", "120", "30", "3030", "0"],
    ]
    kl = parse_klines_csv_stream(k_rows, "ethusdt")
    assert len(kl) == 1 and kl[0]["symbol"] == "ETHUSDT" and kl[0]["close"] == 101.0

    m_rows = [
        ["create_time", "symbol", "sum_open_interest", "sum_open_interest_value", "count_toptrader_long_short_ratio", "sum_toptrader_long_short_ratio", "count_long_short_ratio", "sum_taker_long_short_vol_ratio"],
        ["2026-12-20 00:05:00", "ETHUSDT", "12345.6", "37000000.0", "1.25", "1.10", "1.30", "0.95"],
    ]
    ms = parse_metrics_csv_stream(m_rows, "ETHUSDT")
    assert len(ms) == 1 and ms[0]["open_interest"] == pytest.approx(12345.6)


def _synthetic_vision_bars(n: int = 240) -> list[dict[str, Any]]:
    base = 1_700_000_000_000
    bars = []
    price = 100.0
    cvd = 0.0
    for i in range(n):
        ot = base + i * 300_000
        # Alternating trend & pullback so multiple strategies trigger
        step = 0.25 if (i // 25) % 2 == 0 else -0.22
        o = price
        c = max(10.0, price + step)
        h = max(o, c) + 0.15
        l = min(o, c) - 0.15
        vol = 100.0 + (i % 10) * 15.0
        vol_imb = 0.45 if step > 0 else -0.45
        delta = vol * vol_imb
        cvd += delta
        bars.append({
            "symbol": "BTCUSDT",
            "open_time": ot,
            "close_time": ot + 299_999,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": vol,
            "quote_volume": vol * c,
            "buy_vol": vol * (1 + vol_imb) / 2,
            "sell_vol": vol * (1 - vol_imb) / 2,
            "delta": delta,
            "cvd": cvd,
            "volume_imbalance": vol_imb,
            "vwap": c,
            "poc_price": c,
            "vah": h,
            "val": l,
            "absorption_score": 0.42 if i % 11 == 0 else 0.10,
            "data_mode": "HISTORICAL_BINANCE_VISION",
            "source": "binance_vision_aggtrades",
        })
        price = c
    return bars


def test_pit_snapshot_strict_causality_no_lookahead():
    bars = _synthetic_vision_bars(100)
    idx = 60
    snap_clean = build_pit_fused_snapshot("BTCUSDT", bars, idx)

    # Mutate all future bars after idx violently; PIT snapshot at idx MUST be identical
    bars_mut = copy.deepcopy(bars)
    for k in range(idx + 1, len(bars_mut)):
        bars_mut[k]["close"] *= 5.0
        bars_mut[k]["high"] *= 5.0
        bars_mut[k]["volume"] *= 99.0
        bars_mut[k]["delta"] = -999999.0
        bars_mut[k]["cvd"] = -999999.0

    snap_after = build_pit_fused_snapshot("BTCUSDT", bars_mut, idx)
    assert snap_clean["features"] == snap_after["features"]
    assert snap_clean["unavailable_groups"] == list(UNAVAILABLE_IN_VISION_ARCHIVE)
    # L2 and cross-venue features must never be fabricated
    assert snap_clean["features"]["obi_top"] is None
    assert snap_clean["features"]["cross_venue_divergence_bps"] is None


def test_signal_generation_marks_l2_strategies_unavailable():
    bars = _synthetic_vision_bars(120)
    gen = generate_symbol_signals("BTCUSDT", bars, warmup_bars=50)
    for sid in UNAVAILABLE_STRATEGY_IDS:
        assert gen["signals_by_strategy"][sid] == []
    # At least one flow_series/mtf strategy should evaluate cleanly
    assert gen["bars_evaluated"] == 70


def test_ws_reconnect_hardening_records_reasons_without_blocking_recv(tmp_path: Path):
    """Verify _stream_endpoint records reconnect_reasons cleanly on disconnect."""
    writer = ParquetBatchWriter(tmp_path / "ev")
    calls = {"n": 0}

    class _FakeWS:
        async def __aenter__(self):
            calls["n"] += 1
            return self

        async def __aexit__(self, *args):
            return False

        async def recv(self):
            if calls["n"] == 1:
                raise ConnectionError("simulated drop")
            await asyncio.sleep(0.05)
            return json.dumps({
                "stream": "btcusdt@bookTicker",
                "data": {"e": "bookTicker", "s": "BTCUSDT", "E": 1700000000000, "b": "100", "B": "1", "a": "101", "A": "1"},
            })

    col = BinancePublicStreamCollector(
        ["BTCUSDT"],
        writer,
        stream_events=["bookTicker"],
        reconnect_base_s=0.01,
        reconnect_max_s=0.02,
        ws_connect=lambda _url: _FakeWS(),
    )
    stats = col.run(duration_sec=0.25)
    assert stats["connections"] >= 2
    assert stats["reconnects"] >= 1
    assert any("simulated drop" in r for r in stats.get("reconnect_reasons", []))


def test_live_authorized_remains_unreachable():
    assert LIVE_AUTHORIZED == "UNREACHABLE"
    md = render_leaderboard_markdown({
        "generated_at_utc": "2026-12-24T00:00:00Z",
        "data_mode": "HISTORICAL_BINANCE_VISION",
        "live_authorized": "UNREACHABLE",
        "leaderboard": [],
        "summary": {"total_oos_trades": 0, "positive_oos_strategies": [], "paper_eligible_strategies": []},
    })
    assert "LIVE_AUTHORIZED = UNREACHABLE" in md
