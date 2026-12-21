"""Opt-in read-only public-data smoke test (no orders, time-limited).

Skipped unless YQ_RUN_LIVE_SMOKE=1. It connects only to official Binance USD-M
public WebSocket/REST endpoints, never sends orders and uses a temp data dir.
Run:  YQ_RUN_LIVE_SMOKE=1 .venv/Scripts/python.exe -m pytest tests/test_live_smoke.py -q -s
"""
import os
import time

import pytest

from yq.core import load_config
from yq.market_runtime import MarketDataRuntime

pytestmark = pytest.mark.skipif(os.environ.get("YQ_RUN_LIVE_SMOKE") != "1",
                                reason="live public-data smoke test is opt-in (set YQ_RUN_LIVE_SMOKE=1)")


def test_live_public_stream_smoke_read_only(tmp_path):
    cfg = load_config()
    s = cfg["stream"]
    s["symbols"] = ["BTCUSDT"]
    s["max_symbols"] = 1
    s["book_snapshot_limit"] = 1000
    s["storage"] = {**s.get("storage", {}), "enabled": True, "raw_enabled": False,
                    "batch_size": 200, "flush_interval_ms": 500}
    started = time.time()
    rt = MarketDataRuntime(cfg, store_root=str(tmp_path / "market"))
    try:
        rt.start()
        ok = rt.wait_until(lambda: rt.symbol_snapshot("BTCUSDT")["feed_status"] == "HEALTHY", 25.0)
        snap = rt.symbol_snapshot("BTCUSDT")
        assert ok, f"stream did not become HEALTHY: {snap['feed_status']} {snap['reasons']} {snap['book_status']}"
        assert snap["book_status"]["status"] == "VALID"
        assert snap["book"]["valid"] is True
        bid, ask = snap["book"]["bids"][0][0], snap["book"]["asks"][0][0]
        assert 0 < bid < ask
        assert snap["features"]["calc_version"] == "microstructure_v1"
        # wait for a few trades as well
        assert rt.wait_until(lambda: (rt.symbol_snapshot("BTCUSDT")["flow"] or {}).get("trade_count_total", 0) >= 1, 15.0)
        elapsed = time.time() - started
        assert elapsed < 45.0
        st = rt.status()
        print("\n[live-smoke]", {k: st[k] for k in ("overall_status", "dropped_events", "sequence_gap_total",
                                                    "book_resync_total", "latency_ms")})
        assert st["dropped_events"] == 0 or st["overall_status"] in ("HEALTHY", "DEGRADED")
    finally:
        rt.stop()
