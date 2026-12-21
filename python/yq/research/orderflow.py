"""Advanced Order-Flow Research: Footprint, Probabilistic Absorption & Signal Validation.

Explicit data honesty:
  - Footprint bins are reconstructed from Binance USD-M *aggregate* trades (100 ms
    groups with the same price and aggressor side), NOT individual order executions.
  - Absorption and replenishment scores are *probabilistic inference* from aggregated
    L2 depth + aggTrade volume vs price move. Hidden/iceberg quantities are NEVER
    directly observable and NEVER fabricated here.
"""
from __future__ import annotations

import math
from typing import Any, Sequence

from .contracts import ExecutionMode, make_provenance

ORDERFLOW_CALC_VERSION = "orderflow_v1"


def _bucket_price(px: float, tick_size: float) -> float:
    return round(math.floor(px / tick_size + 1e-12) * tick_size, 10)


def build_footprint(
    trades: Sequence[dict],
    *,
    tick_size: float = 1.0,
    mode: str = "time",
    bucket_size: float = 60_000.0,
    imbalance_ratio: float = 3.0,
    stacked_min: int = 3,
    min_level_vol: float = 0.0,
    symbol: str = "BTCUSDT",
    venue: str = "BINANCE",
    data_mode: str | ExecutionMode = ExecutionMode.REPLAY,
) -> dict[str, Any]:
    """Aggregate trades into footprint bars and price-level bid/ask volume bins.

    Supported aggregation modes:
      - 'tick':   group every `bucket_size` trades
      - 'time':   group by `bucket_size` ms exchange_ts_ms buckets
      - 'volume': close bar when cumulative base volume >= `bucket_size`
      - 'range':  close bar when high - low >= `bucket_size`
    """
    mode = str(mode or "time").lower()
    if mode not in ("tick", "time", "volume", "range"):
        return {"ok": False, "reason": f"UNSUPPORTED_AGG_MODE:{mode}", "bars": []}
    if tick_size <= 0 or bucket_size <= 0:
        return {"ok": False, "reason": "INVALID_BUCKET_CONFIG", "bars": []}

    clean = [
        t for t in (trades or [])
        if isinstance(t, dict) and (t.get("px") or 0) > 0 and (t.get("qty") or 0) > 0
        and t.get("exchange_ts_ms") is not None
    ]
    if not clean:
        return {
            "ok": True, "mode": mode, "tick_size": tick_size, "bucket_size": bucket_size,
            "bars": [], "data_level": "AGG_TRADE_100MS",
            "limitation": "Reconstructed from aggregated trades; individual order fills unavailable.",
            "provenance": make_provenance(venue=venue, symbol=symbol, source="agg_trade_footprint",
                                          data_quality="EMPTY", data_mode=data_mode,
                                          calc_version=ORDERFLOW_CALC_VERSION),
        }

    # Partition trades into bars
    groups: list[list[dict]] = []
    cur: list[dict] = []
    cur_vol = 0.0
    cur_lo = cur_hi = 0.0
    cur_tbucket: int | None = None
    for t in clean:
        px = float(t["px"])
        qty = float(t["qty"])
        ts = int(t["exchange_ts_ms"])
        if mode == "time":
            tb = ts // int(max(1, bucket_size))
            if cur_tbucket is not None and tb != cur_tbucket:
                groups.append(cur)
                cur = []
            cur_tbucket = tb
            cur.append(t)
        elif mode == "tick":
            cur.append(t)
            if len(cur) >= int(max(1, bucket_size)):
                groups.append(cur)
                cur = []
        elif mode == "volume":
            cur.append(t)
            cur_vol += qty
            if cur_vol >= bucket_size:
                groups.append(cur)
                cur = []
                cur_vol = 0.0
        elif mode == "range":
            if not cur:
                cur_lo = cur_hi = px
            else:
                cur_lo = min(cur_lo, px)
                cur_hi = max(cur_hi, px)
            cur.append(t)
            if (cur_hi - cur_lo) >= bucket_size:
                groups.append(cur)
                cur = []
    if cur:
        groups.append(cur)

    bars: list[dict[str, Any]] = []
    for g in groups:
        levels: dict[float, dict[str, float]] = {}
        buy_tot = sell_tot = unk_tot = 0.0
        p_open = float(g[0]["px"])
        p_close = float(g[-1]["px"])
        p_high = max(float(t["px"]) for t in g)
        p_low = min(float(t["px"]) for t in g)
        t_start = int(g[0]["exchange_ts_ms"])
        t_end = int(g[-1]["exchange_ts_ms"])
        for t in g:
            px = float(t["px"])
            qty = float(t["qty"])
            bp = _bucket_price(px, tick_size)
            lv = levels.setdefault(bp, {"buy": 0.0, "sell": 0.0, "unknown": 0.0, "count": 0.0})
            agg = str(t.get("aggressor") or "UNKNOWN").upper()
            if agg == "BUY":
                lv["buy"] += qty
                buy_tot += qty
            elif agg == "SELL":
                lv["sell"] += qty
                sell_tot += qty
            else:
                lv["unknown"] += qty
                unk_tot += qty
            lv["count"] += 1.0

        sorted_prices = sorted(levels.keys())
        rows: list[dict[str, Any]] = []
        tot_vol = buy_tot + sell_tot + unk_tot
        poc_px = None
        poc_vol = -1.0
        hhi = 0.0
        buy_imb_flags: list[bool] = []
        sell_imb_flags: list[bool] = []
        for idx, bp in enumerate(sorted_prices):
            lv = levels[bp]
            lv_tot = lv["buy"] + lv["sell"] + lv["unknown"]
            if lv_tot > poc_vol:
                poc_vol = lv_tot
                poc_px = bp
            if tot_vol > 0:
                hhi += (lv_tot / tot_vol) ** 2
            # Diagonal imbalance: compare buy at P against sell one tick below,
            # and sell at P against buy one tick above.
            below_sell = levels[sorted_prices[idx - 1]]["sell"] if idx > 0 else 0.0
            above_buy = levels[sorted_prices[idx + 1]]["buy"] if idx + 1 < len(sorted_prices) else 0.0
            b_imb = lv["buy"] >= min_level_vol and lv["buy"] > 0 and (
                below_sell == 0 or (lv["buy"] / below_sell) >= imbalance_ratio
            ) and lv_tot >= min_level_vol
            s_imb = lv["sell"] >= min_level_vol and lv["sell"] > 0 and (
                above_buy == 0 or (lv["sell"] / above_buy) >= imbalance_ratio
            ) and lv_tot >= min_level_vol
            buy_imb_flags.append(b_imb)
            sell_imb_flags.append(s_imb)
            rows.append({
                "price": bp,
                "buy_vol": lv["buy"],
                "sell_vol": lv["sell"],
                "unknown_vol": lv["unknown"],
                "total_vol": lv_tot,
                "delta": lv["buy"] - lv["sell"],
                "trade_count": int(lv["count"]),
                "diag_buy_imbalance": b_imb,
                "diag_sell_imbalance": s_imb,
            })

        def _max_run(flags: list[bool]) -> int:
            best = cur_run = 0
            for f in flags:
                cur_run = cur_run + 1 if f else 0
                best = max(best, cur_run)
            return best

        max_buy_stack = _max_run(buy_imb_flags)
        max_sell_stack = _max_run(sell_imb_flags)
        dur_s = max(0.001, (t_end - t_start) / 1000.0)
        bars.append({
            "start_ts_ms": t_start,
            "end_ts_ms": t_end,
            "open": p_open, "high": p_high, "low": p_low, "close": p_close,
            "buy_vol": buy_tot, "sell_vol": sell_tot, "unknown_vol": unk_tot,
            "total_vol": tot_vol,
            "delta": buy_tot - sell_tot,
            "poc": poc_px,
            "concentration_hhi": hhi,
            "trade_count": len(g),
            "intensity_per_sec": len(g) / dur_s,
            "buy_imbalances": sum(buy_imb_flags),
            "sell_imbalances": sum(sell_imb_flags),
            "stacked_buy_max": max_buy_stack,
            "stacked_sell_max": max_sell_stack,
            "has_stacked_buy": max_buy_stack >= stacked_min,
            "has_stacked_sell": max_sell_stack >= stacked_min,
            "levels": rows,
        })

    last_ts = int(clean[-1]["exchange_ts_ms"])
    return {
        "ok": True,
        "mode": mode,
        "tick_size": tick_size,
        "bucket_size": bucket_size,
        "bar_count": len(bars),
        "bars": bars,
        "data_level": "AGG_TRADE_100MS",
        "limitation": "Reconstructed from aggregated trades; not full order-level execution visibility.",
        "provenance": make_provenance(
            venue=venue, symbol=symbol, source="agg_trade_footprint",
            event_ts_ms=last_ts, receive_ts_ms=last_ts, feature_ts_ms=last_ts,
            data_quality="OK", data_mode=data_mode, calc_version=ORDERFLOW_CALC_VERSION,
        ),
    }


def detect_absorption_and_liquidity(
    trades: Sequence[dict],
    book_snapshots: Sequence[dict] | None = None,
    *,
    tick_size: float = 0.1,
    baseline_vol: float | None = None,
    symbol: str = "BTCUSDT",
    venue: str = "BINANCE",
    data_mode: str | ExecutionMode = ExecutionMode.REPLAY,
) -> dict[str, Any]:
    """Probabilistic absorption, replenishment, depletion & rejection research model.

    IMPORTANT: Hidden/iceberg orders cannot be observed directly from aggregated L2
    or aggTrade data. Output is strictly a probabilistic inference score in [0, 1].
    """
    clean = [
        t for t in (trades or [])
        if isinstance(t, dict) and (t.get("px") or 0) > 0 and (t.get("qty") or 0) > 0
    ]
    if len(clean) < 3:
        return {
            "ok": False, "reason": "INSUFFICIENT_TRADES",
            "probabilistic": True, "iceberg_quantity_estimated": None,
            "score": 0.0, "confidence": 0.0, "direction": "NONE",
            "data_quality": "INSUFFICIENT",
            "limitation": "Hidden/iceberg orders cannot be observed directly from aggregated L2.",
        }

    buy_vol = sum(float(t["qty"]) for t in clean if str(t.get("aggressor")).upper() == "BUY")
    sell_vol = sum(float(t["qty"]) for t in clean if str(t.get("aggressor")).upper() == "SELL")
    tot_vol = buy_vol + sell_vol
    delta = buy_vol - sell_vol
    prices = [float(t["px"]) for t in clean]
    p_open, p_close, p_high, p_low = prices[0], prices[-1], max(prices), min(prices)
    p_range = max(p_high - p_low, tick_size)
    p_move = p_close - p_open
    move_eff = abs(p_move) / max(p_range, 1e-12)
    ref_vol = baseline_vol if (baseline_vol and baseline_vol > 0) else max(tot_vol * 0.5, 1e-9)
    vol_ratio = tot_vol / ref_vol

    # Absorption proxy: high aggressive volume, small net price progress relative to range
    aggressor_dir = "BUY" if delta > 0 else ("SELL" if delta < 0 else "NONE")
    imbalance_abs = abs(delta) / tot_vol if tot_vol > 0 else 0.0
    low_progress = max(0.0, 1.0 - min(1.0, abs(p_move) / max(tick_size * 3.0, p_range)))
    rejection_wick = 0.0
    if p_range > 0:
        if aggressor_dir == "BUY":
            rejection_wick = max(0.0, p_high - max(p_open, p_close)) / p_range
        elif aggressor_dir == "SELL":
            rejection_wick = max(0.0, min(p_open, p_close) - p_low) / p_range

    # Optional L2 depth replenishment / depletion evidence
    replenishment_events = 0
    depletion_ratio = None
    if book_snapshots and len(book_snapshots) >= 2:
        side_key = "asks" if aggressor_dir == "BUY" else "bids"
        depths = [
            sum(float(lv[1]) for lv in (s.get(side_key) or [])[:5])
            for s in book_snapshots
            if s.get(side_key)
        ]
        if len(depths) >= 2 and depths[0] > 0:
            depletion_ratio = (depths[-1] - depths[0]) / depths[0]
            for i in range(1, len(depths)):
                if depths[i] > depths[i - 1] * 1.05:
                    replenishment_events += 1

    # Probabilistic divergence: aggressive side fails to advance price
    divergence = 0.0
    if tot_vol > 0:
        if delta > 0 and p_move <= 0:
            divergence = min(1.0, imbalance_abs * 1.5)
        elif delta < 0 and p_move >= 0:
            divergence = min(1.0, imbalance_abs * 1.5)

    vol_factor = min(1.0, vol_ratio / 3.0)
    repl_factor = min(1.0, replenishment_events / 3.0)
    score = max(0.0, min(1.0, 0.35 * vol_factor * low_progress + 0.30 * divergence + 0.20 * rejection_wick + 0.15 * repl_factor))
    has_l2 = bool(book_snapshots and len(book_snapshots) >= 2)
    confidence = max(0.0, min(0.75, score * (0.85 if has_l2 else 0.55)))
    absorber_side = "SELL_ABSORPTION" if (aggressor_dir == "BUY" and score >= 0.35) else (
        "BUY_ABSORPTION" if (aggressor_dir == "SELL" and score >= 0.35) else "NONE"
    )
    t_first = clean[0].get("exchange_ts_ms")
    t_last = clean[-1].get("exchange_ts_ms")
    return {
        "ok": True,
        "probabilistic": True,
        "direction": absorber_side,
        "aggressive_side": aggressor_dir,
        "score": round(score, 4),
        "confidence": round(confidence, 4),
        "raw_evidence": {
            "buy_vol": buy_vol, "sell_vol": sell_vol, "total_vol": tot_vol,
            "delta": delta, "imbalance_abs": round(imbalance_abs, 4),
            "price_open": p_open, "price_close": p_close, "price_range": p_range,
            "move_efficiency": round(move_eff, 4), "rejection_wick": round(rejection_wick, 4),
            "vol_ratio": round(vol_ratio, 4), "divergence": round(divergence, 4),
            "replenishment_events": replenishment_events,
            "depth_change_ratio": round(depletion_ratio, 4) if depletion_ratio is not None else None,
            "has_l2_snapshots": has_l2,
        },
        "iceberg_quantity_estimated": None,
        "observation_window_ms": (int(t_last) - int(t_first)) if (t_first is not None and t_last is not None) else None,
        "invalidation_conditions": [
            "Decisive price breakout through zone by >= 3 ticks with matching delta.",
            "Aggressor flow reverses sharply or depth drops without replenishment.",
            "Data quality degrades or book becomes INVALID.",
        ],
        "data_quality": "OK" if has_l2 else "TRADES_ONLY_LOWER_CONFIDENCE",
        "limitation": "Probabilistic inference only; hidden/iceberg orders are NOT directly observable in aggregated L2.",
        "provenance": make_provenance(
            venue=venue, symbol=symbol, source="absorption_model_v1",
            event_ts_ms=int(t_last) if t_last is not None else None,
            receive_ts_ms=int(t_last) if t_last is not None else None,
            feature_ts_ms=int(t_last) if t_last is not None else None,
            data_quality="OK" if has_l2 else "PARTIAL",
            data_mode=data_mode, calc_version=ORDERFLOW_CALC_VERSION,
        ),
    }


def validate_orderflow_signal(
    signals: Sequence[float],
    prices: Sequence[float],
    *,
    horizons: Sequence[int] = (1, 5, 10, 20),
    threshold: float = 0.25,
    cost_bps_round_trip: float = 14.0,
    regimes: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Validate whether an order-flow signal series has forward predictive value.

    Computes multi-horizon forward returns, hit rate, MFE/MAE, persistence,
    regime breakdown, and cost sensitivity. Correlation is NEVER labelled causation.
    """
    n = min(len(signals), len(prices))
    if n < 25:
        return {"ok": False, "reason": "INSUFFICIENT_SAMPLES", "samples": n}
    sig = [float(signals[i]) if signals[i] is not None else 0.0 for i in range(n)]
    px = [float(prices[i]) for i in range(n)]
    cost_frac = cost_bps_round_trip / 10_000.0
    results: dict[str, Any] = {}
    for h in horizons:
        h = int(h)
        if h <= 0 or n <= h + 5:
            continue
        fwd_rets: list[float] = []
        net_rets: list[float] = []
        mfes: list[float] = []
        maes: list[float] = []
        hits = 0
        by_regime: dict[str, list[float]] = {}
        for i in range(n - h):
            s = sig[i]
            if abs(s) < threshold or px[i] <= 0:
                continue
            direction = 1.0 if s > 0 else -1.0
            raw = direction * (px[i + h] / px[i] - 1.0)
            fwd_rets.append(raw)
            net_rets.append(raw - cost_frac)
            if raw > 0:
                hits += 1
            path = px[i + 1: i + h + 1]
            signed_moves = [direction * (p / px[i] - 1.0) for p in path]
            mfes.append(max(0.0, max(signed_moves)))
            maes.append(min(0.0, min(signed_moves)))
            if regimes and i < len(regimes):
                by_regime.setdefault(str(regimes[i]), []).append(raw - cost_frac)
        m = len(fwd_rets)
        if m == 0:
            results[f"h{h}"] = {"count": 0, "statistically_inconclusive": True}
            continue
        mean_gross = sum(fwd_rets) / m
        mean_net = sum(net_rets) / m
        std_net = math.sqrt(sum((x - mean_net) ** 2 for x in net_rets) / max(1, m - 1)) if m > 1 else None
        t_stat = (mean_net / (std_net / math.sqrt(m))) if (std_net and std_net > 0 and m > 1) else None
        results[f"h{h}"] = {
            "count": m,
            "hit_rate": round(hits / m, 4),
            "mean_gross_bps": round(mean_gross * 10_000.0, 3),
            "mean_net_bps": round(mean_net * 10_000.0, 3),
            "t_stat_net": round(t_stat, 3) if t_stat is not None else None,
            "avg_mfe_bps": round(sum(mfes) / m * 10_000.0, 3),
            "avg_mae_bps": round(sum(maes) / m * 10_000.0, 3),
            "cost_bps_assumed": cost_bps_round_trip,
            "by_regime_mean_net_bps": {
                k: round(sum(vs) / len(vs) * 10_000.0, 3) for k, vs in by_regime.items() if vs
            },
            "statistically_inconclusive": m < 30,
        }
    # Signal persistence: probability sign stays the same at t+1
    same = tot = 0
    for i in range(n - 1):
        if abs(sig[i]) >= threshold:
            tot += 1
            if sig[i] * sig[i + 1] > 0:
                same += 1
    return {
        "ok": True,
        "samples": n,
        "threshold": threshold,
        "persistence_prob": round(same / tot, 4) if tot else None,
        "horizons": results,
        "note": "Associative validation only; correlation != causation. Verify out of sample before use.",
    }
