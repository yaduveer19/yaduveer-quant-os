"""Phase 20 smoke verification.

Writes reports/phase20/PHASE20_SMOKE_STATUS.json with honest live/offline results.
Run from the repo root:  python scripts/phase20_smoke.py
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import yq.data.world_data_hub as wdh  # noqa: E402
from yq.harness import llm_providers  # noqa: E402
from yq.research import microstructure_ofi as ms  # noqa: E402

OUT_DIR = ROOT / "reports" / "phase20"
OUT_PATH = OUT_DIR / "PHASE20_SMOKE_STATUS.json"


def _peak_rss_mb() -> float | None:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / (1024 * 1024), 2)
    except Exception:
        return None


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    status: dict = {
        "phase": "phase20",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "safety": {"mode": "SHADOW_DRY_RUN", "live_trading_locked": True},
    }

    # 1) OHLCV: normal path + forced-offline fallback path.
    live_bars = wdh.fetch_recent_ohlcv("BTCUSDT", "1h", 24)
    orig_binanceusdm = wdh.ccxt.binanceusdm
    try:
        def _offline(*args, **kwargs):
            raise RuntimeError("forced offline for smoke")
        wdh.ccxt.binanceusdm = _offline
        offline_bars = wdh.fetch_recent_ohlcv("BTCUSDT", "1h", 12)
    finally:
        wdh.ccxt.binanceusdm = orig_binanceusdm
    status["ohlcv"] = {
        "live_call_bars": len(live_bars),
        "live_call_ok": bool(live_bars),
        "offline_forced_ccxt_failure": True,
        "offline_fallback_bars": len(offline_bars),
        "offline_fallback_verified": bool(
            len(offline_bars) > 0
            and set(offline_bars[0].keys()) >= {"ts", "open", "high", "low", "close", "volume"}
        ),
        "offline_fallback_schema": sorted(offline_bars[0].keys()) if offline_bars else [],
    }

    # 2) Unified snapshot: Binance + Bybit + Hyperliquid.
    snap = wdh.build_unified_snapshot(use_cache=False)
    per_symbol = {}
    reached = set()
    hl_l2_symbols = []
    for sym, d in (snap.get("symbols") or {}).items():
        row = {}
        for venue in ("binance", "bybit", "hyperliquid"):
            vd = d.get(venue) or {}
            ok = vd.get("last") is not None
            row[venue] = {
                "ok": ok,
                "last": vd.get("last"),
                "funding_rate": vd.get("funding_rate"),
                "spread_bps": vd.get("bid_ask_spread_bps"),
            }
            if ok:
                reached.add(venue)
        row["microstructure_available"] = bool((d.get("microstructure") or {}).get("available"))
        row["basis_bps"] = d.get("basis_bps") or {}
        per_symbol[sym] = row
        hl = d.get("hyperliquid") or {}
        l2 = hl.get("l2_levels") or {}
        if l2.get("bids") and l2.get("asks"):
            hl_l2_symbols.append(sym)
    status["exchanges"] = {
        "reached": sorted(reached),
        "reached_count": len(reached),
        "per_symbol": per_symbol,
    }

    # 3) OFI + Stoikov microprice on real (or available) Hyperliquid L2 book.
    micro_result = None
    micro_source = "unavailable"
    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
        hl = (snap.get("symbols") or {}).get(sym, {}).get("hyperliquid") or {}
        l2 = hl.get("l2_levels") or {}
        if l2.get("bids") and l2.get("asks"):
            micro_result = ms.build_microstructure_snapshot(
                l2["bids"], l2["asks"], z_ofi=0.0, z_ti=0.0, depth=20,
                source="hyperliquid_l2_real_snapshot", ts_ms=hl.get("ts_ms"),
            )
            micro_source = "hyperliquid_l2_real_snapshot"
            break
    if micro_result is None:
        # Deterministic fallback so the formula path is still verified offline.
        micro_result = ms.build_microstructure_snapshot(
            [[100.0, 10.0], [99.5, 20.0]], [[101.0, 5.0], [101.5, 7.0]],
            z_ofi=0.5, z_ti=0.2, trade_imbalance=0.2, depth=20, source="synthetic_fallback",
        )
        micro_source = "synthetic_fallback_l2_unreachable"
    ofi_z = ms.compute_ofi_zscore([1.0, 2.0, 3.0, 4.0, 5.0], window=5)
    ti = ms.compute_trade_imbalance(70.0, 30.0)
    status["ofi_microprice"] = {
        "computed": bool(micro_result.get("available")),
        "source": micro_source,
        "hyperliquid_l2_symbols": hl_l2_symbols,
        "stoikov": {
            "mid": micro_result.get("mid"),
            "microprice": micro_result.get("microprice"),
            "queue_imbalance": micro_result.get("queue_imbalance"),
            "microprice_skew_bps": micro_result.get("microprice_skew_bps"),
            "spread_bps": micro_result.get("spread_bps"),
        },
        "ofi_zscore_sample": ofi_z,
        "trade_imbalance_sample": ti,
        "combined_score": micro_result.get("combined_score"),
    }

    # 4) LLM provider catalog ordering.
    providers = llm_providers.get_providers()
    ids = [p["id"] for p in providers]
    nvidia = llm_providers.get_provider("nvidia") or {}
    nvidia_models = [m["id"] for m in nvidia.get("preset_models", [])]
    status["llm_providers"] = {
        "order": ids,
        "nvidia_index": ids.index("nvidia") if "nvidia" in ids else -1,
        "nvidia_models": nvidia_models,
        "has_minimax": "minimaxai/minimax-m2" in nvidia_models,
        "has_kimi": "moonshotai/kimi-k2-instruct" in nvidia_models,
        "has_glm": "z-ai/glm4.7" in nvidia_models,
        "has_deepseek": "deepseek-ai/deepseek-r1" in nvidia_models,
        "google_present": "google" in ids,
        "opencode_present": "opencode" in ids,
        "agni_present": "agni" in ids,
        "ollama_present": "ollama" in ids,
        "active_provider_default": llm_providers.load_llm_config().get("provider"),
    }

    status["peak_rss_mb"] = _peak_rss_mb()
    status["elapsed_seconds"] = None
    OUT_PATH.write_text(json.dumps(status, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(status, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
