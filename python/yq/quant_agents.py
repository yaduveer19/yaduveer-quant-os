"""Agent swarm: deterministic specialist agents + Signal Council (agent 27).

Implements the contracts from docs/AGENT_SWARM_SPEC.md. Every agent output is
evidence, never an order. Missing inputs -> ABSTAIN. Agent 29 (Risk Engine) has
the final veto and lives in risk.py.

LLMs never run inside this path. Agent 34 (Research) is an offline hook only.
"""
from __future__ import annotations

import math
import time
from typing import Any

from . import quant as q
from .core import now_ms, safe_float
from .exchange import (annualized_basis_bps, book_freshness_ms, closed_candles,
                       funding_apr_pct, mark_price)

AGENT_VERSION = "1.1.0"
CALC_VERSION = "agents_v1.1+microstructure_v1"

# --------------------------------------------------------------------------- registry
AGENT_REGISTRY: list[dict] = [
    {"n": 1, "agent": "binance_data_agent", "name": "Binance Data Agent", "group": "data", "cls": "D", "status": "ACTIVE",
     "note": "Public USD-M WebSocket streams (depth@100ms, aggTrade, markPrice@1s, bookTicker) + REST snapshots (klines, ticker, depth, funding, OI, ratios)."},
    {"n": 2, "agent": "bybit_data_agent", "name": "Bybit Data Agent", "group": "data", "cls": "D", "status": "ACTIVE",
     "note": "Public V5 linear klines and ticker for cross-exchange comparison."},
    {"n": 3, "agent": "okx_data_agent", "name": "OKX Data Agent", "group": "data", "cls": "D", "status": "CODE_READY_UNREACHABLE",
     "note": "Code exists; OKX was unreachable (HTTP 000) from this network on 2026-12-21."},
    {"n": 4, "agent": "hyperliquid_data_agent", "name": "Hyperliquid Data Agent", "group": "data", "cls": "D", "status": "PLANNED",
     "note": "Phase 3."},
    {"n": 5, "agent": "deribit_data_agent", "name": "Deribit Data Agent", "group": "data", "cls": "D", "status": "PARTIAL",
     "note": "Public BTC/ETH index only. Options chain and IV surface are Phase 8."},
    {"n": 6, "agent": "vendor_data_agent", "name": "Vendor Data Agent", "group": "data", "cls": "D", "status": "PLANNED",
     "note": "Optional paid vendors (CoinGlass etc.). No subscription, no key in Phase 1."},
    {"n": 7, "agent": "order_book_agent", "name": "Order Book Agent", "group": "analysis", "cls": "D", "status": "ACTIVE",
     "note": "Book reconstruction: REST snapshot + diff-depth sync (U/u/pu rules), gap invalidation and resync; REST top-20 fallback when the stream runtime is off."},
    {"n": 8, "agent": "footprint_agent", "name": "Footprint Agent", "group": "analysis", "cls": "D", "status": "PARTIAL",
     "note": "aggTrade stream gives buy/sell volume, delta and CVD (100ms aggregated fills). Per-price footprint bins are not built."},
    {"n": 9, "agent": "cvd_delta_agent", "name": "CVD and Delta Agent", "group": "analysis", "cls": "D", "status": "ACTIVE",
     "note": "Streaming aggTrade buy/sell volume, delta and CVD from the exchange buyer-maker flag; candle taker-buy fallback when the stream is off."},
    {"n": 10, "agent": "absorption_agent", "name": "Absorption Agent", "group": "analysis", "cls": "D", "status": "ACTIVE",
     "note": "Candle heuristic: high volume with small range (QF-014 proxy). Streaming trade+book absorption is not built."},
    {"n": 11, "agent": "liquidity_agent", "name": "Liquidity Agent", "group": "analysis", "cls": "D", "status": "PARTIAL",
     "note": "Depth walls, OBI, liquidity gaps, depth changes and sweep-and-reclaim proxy. Heatmap and replenishment are not built."},
    {"n": 12, "agent": "volume_profile_agent", "name": "Volume Profile Agent", "group": "analysis", "cls": "D", "status": "ACTIVE",
     "note": "Approximate candle volume profile: POC, VAH, VAL (70% value area)."},
    {"n": 13, "agent": "derivatives_agent", "name": "Derivatives Agent", "group": "analysis", "cls": "D", "status": "ACTIVE",
     "note": "Funding, mark/index basis, OI change, long/short account ratio, taker buy/sell ratio. Liquidations are Phase 8."},
    {"n": 14, "agent": "options_gex_agent", "name": "Options and GEX Agent", "group": "analysis", "cls": "D", "status": "FORMULAS_ONLY",
     "note": "Black-Scholes, greeks, IV solver, GEX formula implemented in quant.py with tests. Options chain feed is Phase 8."},
    {"n": 15, "agent": "volatility_agent", "name": "Volatility Agent", "group": "analysis", "cls": "D", "status": "ACTIVE",
     "note": "RV, Parkinson, Garman-Klass, EWMA, ATR, volatility regime (closed candles); outputs carry provenance."},
    {"n": 16, "agent": "statistical_quant_agent", "name": "Statistical Quant Agent", "group": "analysis", "cls": "S", "status": "ACTIVE",
     "note": "Z-score, RSI, ROC, VWAP deviation. Model probabilities are not yet calibrated."},
    {"n": 17, "agent": "cross_exchange_agent", "name": "Cross-Exchange Agent", "group": "analysis", "cls": "D", "status": "ACTIVE",
     "note": "REST only: Binance vs Bybit klines/ticker, Binance perp vs spot, Deribit index. No cross-exchange WebSocket feed in Phase 2."},
    {"n": 18, "agent": "market_regime_agent", "name": "Market Regime Agent", "group": "analysis", "cls": "S", "status": "ACTIVE",
     "note": "Rule-based trend/range/high-vol classification; outputs carry provenance. HMM is Phase 10 research."},
    {"n": 19, "agent": "data_quality_agent", "name": "Data Quality Agent", "group": "analysis", "cls": "D", "status": "ACTIVE",
     "note": "Explicit stream states (CONNECTING/HEALTHY/DEGRADED/STALE/DISCONNECTED/INVALID), feed age, latency, sequence gaps, malformed/duplicate/overflow counters. Blocks non-healthy data."},
    {"n": 20, "agent": "order_flow_strategy_agent", "name": "Order-Flow Strategy Agent", "group": "strategy", "cls": "D/S", "status": "ACTIVE",
     "note": "Book imbalance + microprice + CVD alignment."},
    {"n": 21, "agent": "liquidity_strategy_agent", "name": "Liquidity Strategy Agent", "group": "strategy", "cls": "D", "status": "ACTIVE",
     "note": "Sweep-and-reclaim and depth-wall rejection."},
    {"n": 22, "agent": "momentum_strategy_agent", "name": "Momentum Strategy Agent", "group": "strategy", "cls": "D", "status": "ACTIVE",
     "note": "EMA alignment, trend strength, 10-bar rate of change."},
    {"n": 23, "agent": "mean_reversion_strategy_agent", "name": "Mean-Reversion Strategy Agent", "group": "strategy", "cls": "D/S", "status": "ACTIVE",
     "note": "Z-score + RSI extremes, damped in strong trends."},
    {"n": 24, "agent": "breakout_strategy_agent", "name": "Volatility Breakout Strategy Agent", "group": "strategy", "cls": "D", "status": "ACTIVE",
     "note": "Donchian(20) breakout with volume and range expansion."},
    {"n": 25, "agent": "derivatives_strategy_agent", "name": "Derivatives Strategy Agent", "group": "strategy", "cls": "D", "status": "ACTIVE",
     "note": "Contrarian funding/basis extremes with rising open interest."},
    {"n": 26, "agent": "statistical_strategy_agent", "name": "Statistical Strategy Agent", "group": "strategy", "cls": "S", "status": "PLANNED",
     "note": "Cross-exchange basis and cointegration research. Needs tick data (Phase 10)."},
    {"n": 27, "agent": "signal_council_agent", "name": "Signal Council", "group": "system", "cls": "D", "status": "ACTIVE",
     "note": "Regime-aware weighted aggregation, conflict/abstain rules, no majority voting."},
    {"n": 28, "agent": "portfolio_agent", "name": "Portfolio Agent", "group": "system", "cls": "D", "status": "PARTIAL",
     "note": "Counts open positions and per-symbol exposure. Correlation groups are Phase 13."},
    {"n": 29, "agent": "risk_agent", "name": "Risk Engine (VETO)", "group": "system", "cls": "D", "status": "ACTIVE",
     "note": "Independent deterministic risk engine: sizing, caps, veto rules, kill switch."},
    {"n": 30, "agent": "execution_agent", "name": "Execution Agent", "group": "system", "cls": "D", "status": "PAPER_ONLY",
     "note": "Paper order state machine with idempotent IDs. Live execution is locked (Phase 19 gate)."},
    {"n": 31, "agent": "reconciliation_agent", "name": "Reconciliation Agent", "group": "system", "cls": "D", "status": "NOT_APPLICABLE_PAPER",
     "note": "No exchange orders exist in paper mode, so there is nothing to reconcile."},
    {"n": 32, "agent": "performance_monitoring_agent", "name": "Performance Monitoring Agent", "group": "system", "cls": "D", "status": "ACTIVE",
     "note": "Win rate, expectancy, profit factor, drawdown, equity snapshots."},
    {"n": 33, "agent": "model_drift_agent", "name": "Model Drift Agent", "group": "system", "cls": "S", "status": "PLANNED",
     "note": "Needs a trained model and history (Phase 10-11)."},
    {"n": 34, "agent": "research_agent", "name": "Research Agent", "group": "system", "cls": "O", "status": "HOOK_ONLY",
     "note": "Offline LLM review hook (YQ_LLM_CMD), not configured. Never in the tick-to-order path."},
    {"n": 35, "agent": "security_audit_agent", "name": "Security and Audit Agent", "group": "system", "cls": "D", "status": "ACTIVE",
     "note": "SQLite audit log, secret-free config, live trading hard-locked, kill switch."},
]

AGENT_BY_NUMBER = {a["n"]: a for a in AGENT_REGISTRY}

REGIME_WEIGHTS: dict[str, dict[str, float]] = {
    "TREND": {
        "momentum_strategy_agent": 0.30, "breakout_strategy_agent": 0.25,
        "order_flow_strategy_agent": 0.15, "liquidity_strategy_agent": 0.15,
        "derivatives_strategy_agent": 0.05, "mean_reversion_strategy_agent": 0.10,
    },
    "RANGE": {
        "mean_reversion_strategy_agent": 0.25, "liquidity_strategy_agent": 0.20,
        "order_flow_strategy_agent": 0.15, "momentum_strategy_agent": 0.15,
        "breakout_strategy_agent": 0.15, "derivatives_strategy_agent": 0.10,
    },
    "HIGH_VOL": {
        "breakout_strategy_agent": 0.25, "liquidity_strategy_agent": 0.20,
        "order_flow_strategy_agent": 0.20, "derivatives_strategy_agent": 0.10,
        "momentum_strategy_agent": 0.15, "mean_reversion_strategy_agent": 0.10,
    },
}


def _clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _round_px(px: float | None) -> float | None:
    if px is None:
        return None
    if abs(px) >= 1000:
        return round(px, 2)
    if abs(px) >= 10:
        return round(px, 4)
    if abs(px) >= 1:
        return round(px, 5)
    return round(px, 7)


# --------------------------------------------------------------------------- features
def candle_features(candles: list[dict], cfg: dict) -> dict:
    """Price/flow features from closed candles only. No look-ahead."""
    risk = cfg.get("risk", {})
    empty = {"ok": False, "reason": "insufficient candles"}
    if len(candles) < 60:
        return empty
    closes = [c["close"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]
    opens = [c["open"] for c in candles]
    vols = [c["volume"] for c in candles]
    tb = [c.get("taker_buy_base", 0.0) for c in candles]
    n = len(closes)
    last = closes[-1]
    ema9 = q.ema(closes, 9)[-1]
    ema21 = q.ema(closes, 21)[-1]
    ema50 = q.ema(closes, 50)[-1]
    atr14 = q.atr(highs, lows, closes, 14)
    if atr14 is None or atr14 <= 0 or last <= 0:
        return empty
    rsi14 = q.rsi(closes, 14)
    z20 = q.zscore(closes, 20)
    roc10 = q.roc(closes, 10)
    ema9_series = q.ema(closes, 9)
    ema21_series = q.ema(closes, 21)
    slope9 = q.linreg_slope([x for x in ema9_series[-8:] if x is not None])
    if ema9 > ema21 > ema50:
        trend = "UP"
    elif ema9 < ema21 < ema50:
        trend = "DOWN"
    else:
        trend = "MIXED"
    trend_strength = (ema9 - ema21) / atr14 if atr14 else 0.0
    # realised volatility on log returns
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(max(1, n - 60), n)]
    rv_short = q.realized_volatility(closes[-13:]) or 0.0
    rv_long = q.realized_volatility(closes[-49:]) or 0.0
    rv_ratio = (rv_short / rv_long) if rv_long > 1e-12 else 1.0
    ewma = q.ewma_volatility(rets[-30:]) or 0.0
    park = q.parkinson_vol(highs[-1], lows[-1]) or 0.0
    gk = q.garman_klass_vol(highs[-1], lows[-1], opens[-1], closes[-1]) or 0.0
    vwap_full = None
    for period in (48, 24, 12):
        if n >= period:
            vwap_full = q.vwap([(highs[i] + lows[i] + closes[i]) / 3 for i in range(n - period, n)], vols[n - period:])
            break
    vwap_dev_bps = ((last - vwap_full) / vwap_full * 10_000.0) if vwap_full else None
    # order-flow proxies from candles
    win = 12
    deltas = [q.taker_delta(vols[i], tb[i]) for i in range(n - win, n)]
    delta12 = sum(deltas)
    vol12 = sum(vols[n - win:]) or 1e-12
    cvd_slope = delta12 / vol12
    prev_slope = sum(deltas[: win // 2]) / (sum(vols[n - win: n - win // 2]) or 1e-12)
    recent_slope = sum(deltas[win // 2:]) / (sum(vols[n - win // 2:]) or 1e-12)
    taker_buy_ratio = (tb[-1] / vols[-1]) if vols[-1] > 0 else 0.5
    vol_z_series = None
    if n >= 21:
        hist_vols = vols[-21:-1]
        m = sum(hist_vols) / len(hist_vols)
        sd = math.sqrt(sum((v - m) ** 2 for v in hist_vols) / len(hist_vols)) or 1e-12
        vol_z_series = (vols[-1] - m) / sd
    rng = max(highs[-1] - lows[-1], 1e-12)
    body_ratio = (closes[-1] - opens[-1]) / rng
    absorption = bool((vol_z_series or 0.0) >= 1.3 and rng <= 0.75 * atr14)
    don_window = 20
    prior_highs = highs[-don_window - 1:-1]
    prior_lows = lows[-don_window - 1:-1]
    don_hi = max(prior_highs) if prior_highs else None
    don_lo = min(prior_lows) if prior_lows else None
    profile = q.volume_profile(candles[-96:], 24)
    sweep_down = bool(don_lo is not None and lows[-1] < don_lo and closes[-1] > don_lo)
    sweep_up = bool(don_hi is not None and highs[-1] > don_hi and closes[-1] < don_hi)
    feats: dict[str, Any] = {
        "ok": True,
        "price": last,
        "candles_used": n,
        "last_bar_ts": candles[-1].get("open_time"),
        "last_bar_close_ts": candles[-1].get("close_time"),
        "ema9": ema9, "ema21": ema21, "ema50": ema50, "ema_slope": slope9,
        "trend": trend, "trend_strength": trend_strength,
        "atr": atr14, "atr_pct": atr14 / last * 100.0,
        "rsi": rsi14, "zscore20": z20, "roc10": roc10,
        "vwap": vwap_full, "vwap_dev_bps": vwap_dev_bps,
        "donchian_high": don_hi, "donchian_low": don_lo,
        "rv_short": rv_short, "rv_long": rv_long, "rv_ratio": rv_ratio,
        "ewma_vol": ewma, "parkinson_last": park, "gk_last": gk,
        "delta_12": delta12, "cvd_slope": cvd_slope, "cvd_slope_change": recent_slope - prev_slope,
        "taker_buy_ratio": taker_buy_ratio, "volume_z": vol_z_series,
        "body_ratio": body_ratio, "absorption": absorption,
        "sweep_down": sweep_down, "sweep_up": sweep_up,
        "profile": profile,
        "highs": highs, "lows": lows, "closes": closes,
        "has_book": False, "has_derivs": False,
        "stop_atr_mult": risk.get("stop_atr_mult", 1.2),
        "target_atr_mult": risk.get("target_atr_mult", 1.8),
    }
    # regime (agent 18)
    if rv_ratio >= 1.45:
        feats["regime"] = "HIGH_VOL"
        feats["regime_label"] = "HIGH_VOL"
    elif trend in ("UP", "DOWN") and abs(trend_strength) >= 0.8:
        feats["regime"] = "TREND"
        feats["regime_label"] = f"TREND_{trend}"
    else:
        feats["regime"] = "RANGE"
        feats["regime_label"] = "RANGE"
    # drop long series before sending over API
    feats.pop("highs", None)
    feats.pop("lows", None)
    feats.pop("closes", None)
    return feats


def build_features(snap: dict, cfg: dict, now: int | None = None) -> dict:
    """Candle features + live book / derivatives / cross-exchange / data quality."""
    now = now or now_ms()
    risk = cfg.get("risk", {})
    candles_all = snap.get("candles") or []
    candles = closed_candles(candles_all, now)
    feats = candle_features(candles, cfg)
    if not feats.get("ok"):
        feats = {"ok": False, "reason": "insufficient closed candles for indicators (need 60+ bars)"}
    feats["symbol"] = snap.get("symbol")
    dq_flags: list[str] = []
    errors = list(snap.get("errors") or [])
    if errors:
        dq_flags.append("SNAPSHOT_PARTIAL")
    price = mark_price(snap)
    bt = snap.get("book_ticker") or {}
    book = snap.get("book")
    age_ms = book_freshness_ms(snap)
    stale_after = float(risk.get("stale_after_ms", 15000))
    if age_ms is None:
        dq_flags.append("BOOK_TS_MISSING")
    elif age_ms > stale_after:
        dq_flags.append("STALE")
    book_status = "OK"
    book_feats: dict[str, Any] = {"book_status": "MISSING"}
    if not feats.get("ok"):
        feats["dq"] = {"status": "INVALID", "flags": dq_flags + ["NO_CANDLES"], "confidence": 0.0, "age_ms": age_ms}
        return feats
    feats["price"] = price or feats["price"]
    feats["candles_used"] = len(candles)
    feats["candles_raw"] = len(candles_all)
    if book and book.get("bids") and book.get("asks"):
        bids, asks = book["bids"], book["asks"]
        bid, bid_q = bids[0]
        ask, ask_q = asks[0]
        if ask <= bid:
            book_status = "INVALID"
            dq_flags.append("CROSSED_BOOK")
        else:
            sp_bps = q.relative_spread_bps(bid, ask)
            mp = q.microprice(bid, bid_q, ask, ask_q)
            mid = (bid + ask) / 2.0
            b5 = sum(qty for _, qty in bids[:5])
            a5 = sum(qty for _, qty in asks[:5])
            b20 = sum(qty for _, qty in bids)
            a20 = sum(qty for _, qty in asks)
            bid_sizes = [qty for _, qty in bids]
            ask_sizes = [qty for _, qty in asks]
            med_b = sorted(bid_sizes)[len(bid_sizes) // 2] or 1e-12
            med_a = sorted(ask_sizes)[len(ask_sizes) // 2] or 1e-12
            bid_wall_level = max(bids, key=lambda x: x[1])
            ask_wall_level = max(asks, key=lambda x: x[1])
            book_feats.update({
                "book_status": "OK", "source": "rest_snapshot", "data_level": "L2_AGGREGATED",
                "bid": bid, "ask": ask, "bid_qty": bid_q, "ask_qty": ask_q,
                "mid": mid, "spread_bps": sp_bps,
                "microprice": mp,
                "micro_dev_bps": ((mp - mid) / mid * 10_000.0) if mp is not None else None,
                "obi5": q.order_book_imbalance(b5, a5),
                "obi20": q.order_book_imbalance(b20, a20),
                "bid_depth5": b5, "ask_depth5": a5,
                "bid_wall_price": bid_wall_level[0], "bid_wall_qty": bid_wall_level[1],
                "ask_wall_price": ask_wall_level[0], "ask_wall_qty": ask_wall_level[1],
                "bid_wall_ratio": bid_wall_level[1] / med_b,
                "ask_wall_ratio": ask_wall_level[1] / med_a,
                "depth_limit": len(bids),
            })
    else:
        book_status = "MISSING"
        dq_flags.append("BOOK_MISSING")
    feats["book"] = book_feats
    feats["has_book"] = book_status == "OK"
    feats["flow_source"] = "binance_candle_taker_buy" if (snap.get("candles") or [{}])[-1].get("taker_buy_base") is not None else "none"

    # derivatives (agent 13)
    prem = snap.get("premium") or {}
    ticker = snap.get("ticker") or {}
    oi_hist = snap.get("oi_hist") or []
    funding_rate = safe_float(prem.get("funding_rate"))
    if funding_rate is None:
        rate_t = (snap.get("bybit_ticker") or {}).get("funding_rate")
        funding_rate = rate_t
    mark = safe_float(prem.get("mark")) or safe_float((snap.get("bybit_ticker") or {}).get("mark"))
    index_px = safe_float(prem.get("index")) or safe_float((snap.get("bybit_ticker") or {}).get("index"))
    oi_now = safe_float((snap.get("open_interest") or {}).get("open_interest")) or safe_float(ticker.get("open_interest_contracts"))
    oi_change_pct = None
    if len(oi_hist) >= 2:
        a = safe_float(oi_hist[0].get("oi"))
        b = safe_float(oi_hist[-1].get("oi"))
        if a and b:
            oi_change_pct = (b / a - 1.0) * 100.0
    ls = snap.get("long_short") or {}
    tr = snap.get("taker_ratio") or {}
    spot_px = safe_float((snap.get("spot") or {}).get("close"))
    derivs = {
        "funding_rate": funding_rate,
        "funding_apr_pct": funding_apr_pct(funding_rate, float(risk.get("funding_intervals_per_day", 3))),
        "next_funding_time": prem.get("next_funding_time"),
        "mark": mark, "index": index_px,
        "mark_basis_bps": ((mark - index_px) / index_px * 10_000.0) if mark and index_px else None,
        "oi": oi_now, "oi_change_pct": oi_change_pct,
        "long_short_ratio": safe_float(ls.get("long_short_ratio")),
        "long_account": safe_float(ls.get("long_account")),
        "taker_buy_sell_ratio": safe_float(tr.get("buy_sell_ratio")),
        "oi_window_bars": len(oi_hist),
    }
    feats["derivatives"] = derivs
    feats["has_derivs"] = funding_rate is not None and mark is not None

    # cross-exchange (agent 17)
    bybit_k = snap.get("bybit_klines") or []
    bybit_last = safe_float(bybit_k[-1].get("close")) if bybit_k else None
    deribit_idx = safe_float((snap.get("deribit_index") or {}).get("index"))
    cross = {
        "bybit_last": bybit_last,
        "bybit_diff_bps": ((bybit_last - feats["price"]) / feats["price"] * 10_000.0) if bybit_last and feats.get("price") else None,
        "binance_spot": spot_px,
        "spot_perp_basis_bps": annualized_basis_bps(feats.get("price"), spot_px),
        "deribit_index": deribit_idx,
        "deribit_diff_bps": ((deribit_idx - feats["price"]) / feats["price"] * 10_000.0) if deribit_idx and feats.get("price") else None,
    }
    feats["cross"] = cross

    # ---- Phase 2 streaming overlay (WebSocket L2 book + aggTrade flow)
    stream = snap.get("stream") if isinstance(snap.get("stream"), dict) else None
    stream_flow: dict | None = None
    stream_status_name: str | None = None
    stream_trusted = False
    stream_block_reasons: list[str] = []
    if stream is not None:
        stream_status_name = stream.get("feed_status")
        sfeats = stream.get("features") or {}
        sbook = stream.get("book") or {}
        stream_flow = stream.get("flow_now") or stream.get("flow") or {}
        feats["stream"] = {
            "symbol": stream.get("symbol") or snap.get("symbol"),
            "venue": stream.get("venue") or "BINANCE",
            "market_type": stream.get("market_type") or "PERP_USDT",
            "mode": stream.get("mode"),
            "source": stream.get("source") or "ws_native",
            "label": stream.get("label"),
            "feed_status": stream_status_name,
            "reasons": list(stream.get("reasons") or []),
            "flags": list(stream.get("flags") or []),
            "book_status": (stream.get("book_status") or {}).get("status"),
            "last_event_ts_ms": stream.get("last_event_ts_ms"),
            "last_receive_ts_ms": stream.get("last_receive_ts_ms"),
            "feed_age_ms": stream.get("feed_age_ms"),
            "dropped_events": stream.get("dropped_events"),
            "calc_version": sfeats.get("calc_version"),
            "storage": stream.get("storage"),
            "data_level": stream.get("data_level"),
        }
        if stream_status_name == "HEALTHY":
            # Defense in depth: a HEALTHY label alone is not enough. Reject replay,
            # missing/mismatched provenance, a non-VALID book, or empty depth.
            stream_mode = str(stream.get("mode") or "")
            stream_src = str(stream.get("source") or "")
            stream_label = str(stream.get("label") or "")
            stream_prov = stream.get("provenance") if isinstance(stream.get("provenance"), dict) else None
            bstat = stream.get("book_status") if isinstance(stream.get("book_status"), dict) else {}
            if ("REPLAY" in stream_mode.upper() or "REPLAY" in stream_label.upper()
                    or stream_src == "replay" or (stream_prov or {}).get("source") == "replay"):
                stream_block_reasons.append("NOT_LIVE_REPLAY")
            if stream_src != "ws_native" or stream_mode != "LIVE_PUBLIC_STREAM":
                stream_block_reasons.append("NOT_LIVE")
            if (not stream_prov or stream_prov.get("source") != "ws_native"
                    or not stream_prov.get("venue") or not stream_prov.get("symbol")
                    or str(stream_prov.get("data_quality")) != "HEALTHY"):
                stream_block_reasons.append("PROVENANCE_MISSING")
            if str(stream_prov.get("symbol") if stream_prov else "").upper() != str(snap.get("symbol") or "").upper() \
                    or str(stream.get("symbol") or "").upper() != str(snap.get("symbol") or "").upper():
                stream_block_reasons.append("SYMBOL_MISMATCH")
            if bstat.get("status") != "VALID" or bstat.get("valid") is not True \
                    or sbook.get("valid") is not True or not sbook.get("bids") or not sbook.get("asks"):
                stream_block_reasons.append("BOOK_INVALID")
            if not stream_block_reasons:
                # Streaming L2 book is the trusted book; REST book staleness flags are not applicable.
                dq_flags = [f for f in dq_flags if f not in
                            ("SNAPSHOT_PARTIAL", "STALE", "BOOK_TS_MISSING", "BOOK_MISSING", "CROSSED_BOOK")]
                book_feats = {
                    "book_status": "OK",
                    "source": "ws_native_l2",
                    "data_level": "L2_AGGREGATED",
                    "bid": sbook["bids"][0][0], "bid_qty": sbook["bids"][0][1],
                    "ask": sbook["asks"][0][0], "ask_qty": sbook["asks"][0][1],
                    "mid": sbook.get("mid"), "spread_bps": sbook.get("spread_bps"),
                    "microprice": sfeats.get("microprice"),
                    "micro_dev_bps": sfeats.get("microprice_dev_bps"),
                    "obi5": sfeats.get("obi_5"), "obi20": sfeats.get("obi_20"),
                    "weighted_imbalance_20": sfeats.get("weighted_imbalance_20"),
                    "bid_depth5": sfeats.get("bid_depth_5"), "ask_depth5": sfeats.get("ask_depth_5"),
                    "bid_depth20": sfeats.get("bid_depth_20"), "ask_depth20": sfeats.get("ask_depth_20"),
                    "gap_max_bps": sfeats.get("gap_max_bps"),
                    "gap_count_over_threshold": sfeats.get("gap_count_over_threshold"),
                    "ofi_last": sfeats.get("ofi_last"),
                    "ofi_steps_20": sfeats.get("ofi_steps_20"),
                    "ofi_cumulative": sfeats.get("ofi_cumulative"),
                    "depth_changes": sfeats.get("depth_changes"),
                    "update_rate_per_sec": (sfeats.get("update_rate") or {}).get("update_rate_per_sec"),
                    "book_last_update_id": sbook.get("last_update_id"),
                    "depth_limit": sbook.get("level_count_bid"),
                    "stream_ts_ms": stream.get("last_event_ts_ms"),
                }
                book_status = "OK"
                stream_trusted = True
                feats["book"] = book_feats
                feats["has_book"] = True
                if sbook.get("mid"):
                    feats["price"] = sbook["mid"]
                st60 = (stream_flow.get("windows") or {}).get("60000") or {}
                feats["stream_flow"] = {
                    "source": "binance_agg_trade_stream",
                    "instrument_note": stream_flow.get("instrument_note"),
                    "buy_volume_60s": st60.get("buy_volume"), "sell_volume_60s": st60.get("sell_volume"),
                    "delta_60s": st60.get("delta"), "trade_count_60s": st60.get("trade_count"),
                    "trade_intensity_60s": st60.get("trade_intensity_per_sec"),
                    "buy_sell_ratio_60s": stream_flow.get("buy_sell_ratio"),
                    "cvd": stream_flow.get("cvd"),
                    "windows": stream_flow.get("windows"),
                    "last_trade_ts_ms": stream_flow.get("last_trade_ts_ms"),
                    "sequence_gaps": stream_flow.get("sequence_gaps"),
                }
                feats["flow_source"] = "binance_agg_trade_stream"
        if not stream_trusted:
            # A configured stream that is not HEALTHY, or claims HEALTHY while its
            # book/provenance is not trustworthy, blocks trusted features. REST data
            # is never silently substituted as fresh evidence.
            dq_flags = [f for f in dq_flags if f not in ("SNAPSHOT_PARTIAL", "STALE")]
            if stream_block_reasons:
                dq_flags.append("STREAM_INVALID")
                for rsn in stream_block_reasons:
                    dq_flags.append("STREAM_" + str(rsn))
                status_label = "STREAM_INVALID"
            else:
                dq_flags.append("STREAM_" + str(stream_status_name or "UNKNOWN"))
                for rsn in (stream.get("reasons") or [])[:4]:
                    dq_flags.append("STREAM_" + str(rsn))
                status_label = f"STREAM_{stream_status_name or 'UNKNOWN'}"
            book_feats = {**book_feats, "book_status": status_label,
                          "stale": True, "rest_fallback_not_trusted": True}
            feats["book"] = book_feats
            feats["has_book"] = False
            book_status = "INVALID"

    # data quality (agent 19)
    status = "OK"
    age_ms = None
    if stream is not None:
        age_ms = stream.get("feed_age_ms")
        if stream_trusted and book_status == "OK":
            status = "OK"
        elif stream_status_name == "DEGRADED" and not stream_block_reasons:
            status = "DEGRADED"
        else:
            status = "INVALID"
        if stream_flow and stream_flow.get("sequence_gaps"):
            if status == "OK":
                status = "DEGRADED"
            dq_flags.append("TRADE_SEQUENCE_GAP")
    else:
        if "CROSSED_BOOK" in dq_flags or "NO_CANDLES" in dq_flags or book_status != "OK":
            status = "INVALID"
        elif "STALE" in dq_flags or "SNAPSHOT_PARTIAL" in dq_flags:
            status = "DEGRADED"
    flags = sorted(set(dq_flags))
    conf = 1.0
    if status == "DEGRADED":
        conf = 0.6
    if status == "INVALID":
        conf = 0.0
    feats["dq"] = {"status": status, "flags": flags, "confidence": conf, "age_ms": age_ms,
                   "book_status": book_status, "errors": errors,
                   "optional_errors": list(snap.get("optional_errors") or []),
                   "source": ("ws_native" if stream_trusted else
                              ("stream_blocked" if stream is not None else "rest_snapshot")),
                   "stream_status": stream_status_name}
    feats["snapshot_ts_ms"] = snap.get("fetched_at_ms")
    feats["as_of_ts_ms"] = (stream.get("last_event_ts_ms")
                            if stream_trusted
                            else (snap.get("fetched_at_ms") or now))
    feats["provenance"] = _provenance(feats)
    return feats


# --------------------------------------------------------------------------- helpers
def _proposal(agent: str, number: int, signal: str, score: float, confidence: float,
              codes: list[str], extra: dict | None = None) -> dict:
    out = {
        "agent": agent, "number": number, "agent_version": AGENT_VERSION,
        "signal": signal, "score": round(float(score), 4),
        "confidence": round(float(max(0.0, min(1.0, confidence))), 4),
        "rationale_codes": codes,
    }
    if extra:
        out.update(extra)
    return out


def _absent(agent: str, number: int, reason: str) -> dict:
    return _proposal(agent, number, "ABSTAIN", 0.0, 0.0, [reason])


def _provenance(feats: dict | None) -> dict:
    """Data provenance attached to every agent output (Phase 2 requirement)."""
    feats = feats or {}
    dq = feats.get("dq") or {}
    stream = feats.get("stream") or {}
    healthy_stream = bool(stream) and stream.get("feed_status") == "HEALTHY"
    return {
        "source": "ws_native" if healthy_stream else "rest_snapshot",
        "venue": stream.get("venue") or "BINANCE",
        "symbol": feats.get("symbol") or stream.get("symbol"),
        "event_ts_ms": (stream.get("last_event_ts_ms") if stream else
                        (feats.get("last_bar_close_ts") or feats.get("snapshot_ts_ms"))),
        "receive_ts_ms": (stream.get("last_receive_ts_ms") if stream else feats.get("snapshot_ts_ms")),
        "data_quality": dq.get("status", "UNKNOWN"),
        "stream_status": stream.get("feed_status"),
        "feature_ts_ms": feats.get("as_of_ts_ms") or feats.get("snapshot_ts_ms"),
        "calc_version": CALC_VERSION,
    }


# --------------------------------------------------------------------------- analysis agents
def run_analysis_agents(feats: dict) -> list[dict]:
    """Agents 7-19 observational summaries for the dashboard."""
    out: list[dict] = []
    prov = _provenance(feats)
    if not feats.get("ok"):
        for n in range(7, 20):
            a = AGENT_BY_NUMBER[n]
            out.append({"agent": a["agent"], "number": n, "status": "ABSTAIN",
                        "summary": "No valid feature snapshot yet.", "features": {},
                        "provenance": prov})
        return out
    book = feats.get("book") or {}
    deriv = feats.get("derivatives") or {}
    cross = feats.get("cross") or {}
    prof = feats.get("profile") or {}
    stream = feats.get("stream") or {}
    sf = feats.get("stream_flow") or {}

    def add(n: int, summary: str, data: dict, status: str = "OK") -> None:
        a = AGENT_BY_NUMBER[n]
        out.append({"agent": a["agent"], "number": n, "status": status, "summary": summary,
                    "features": data, "provenance": prov})

    if feats.get("has_book"):
        book_payload = {
            "spread_bps": book.get("spread_bps"), "obi5": book.get("obi5"), "obi20": book.get("obi20"),
            "micro_dev_bps": book.get("micro_dev_bps"), "bid_wall_ratio": book.get("bid_wall_ratio"),
            "ask_wall_ratio": book.get("ask_wall_ratio"), "source": book.get("source") or "rest_snapshot",
        }
        stream_note = ""
        if book.get("source") == "ws_native_l2":
            book_payload.update({
                "data_level": "L2_AGGREGATED", "book_last_update_id": book.get("book_last_update_id"),
                "ofi_last": book.get("ofi_last"), "ofi_steps_20": book.get("ofi_steps_20"),
                "gap_max_bps": book.get("gap_max_bps"),
                "update_rate_per_sec": book.get("update_rate_per_sec"),
            })
            stream_note = f" Streaming L2 book (update {book.get('book_last_update_id')})."
        add(7, f"Spread {safe_float(book.get('spread_bps'), 0.0):.2f} bps, OBI(5) {safe_float(book.get('obi5'), 0.0):+.2f}, "
               f"microprice dev {safe_float(book.get('micro_dev_bps'), 0.0):+.2f} bps.{stream_note}", book_payload)
    else:
        if stream and stream.get("feed_status") != "HEALTHY":
            add(7, f"Stream {stream.get('feed_status')}: book is not trusted ({', '.join(stream.get('reasons') or []) or 'not synced'}).",
                {"stream_status": stream.get("feed_status"), "reasons": stream.get("reasons")}, "ABSTAIN")
        else:
            add(7, "Book snapshot missing; book agents abstain.", {}, "ABSTAIN")
    if sf.get("windows"):
        w60 = (sf.get("windows") or {}).get("60000") or {}
        add(8, f"aggTrade stream (100ms aggregated fills): buy {safe_float(w60.get('buy_volume'), 0.0):.4f} / "
               f"sell {safe_float(w60.get('sell_volume'), 0.0):.4f} in 60s, {w60.get('trade_count', 0)} trades. "
               f"Per-price footprint bins are not built.", {
                   "buy_volume_60s": w60.get("buy_volume"), "sell_volume_60s": w60.get("sell_volume"),
                   "delta_60s": w60.get("delta"), "trade_count_60s": w60.get("trade_count"),
                   "source": "binance_agg_trade_stream", "body_ratio": feats.get("body_ratio"),
               }, "PARTIAL")
    else:
        add(8, f"Candle proxy only: taker-buy ratio {safe_float(feats.get('taker_buy_ratio'), 0.0):.2f}. True footprint needs trade stream.", {
            "taker_buy_ratio": feats.get("taker_buy_ratio"), "body_ratio": feats.get("body_ratio"),
        }, "PARTIAL")
    if sf.get("delta_60s") is not None:
        add(9, f"Stream delta(60s) {safe_float(sf.get('delta_60s'), 0.0):+.4f}, CVD {safe_float(sf.get('cvd'), 0.0):+.4f}, "
               f"trades {sf.get('trade_count_60s', 0)} in 60s.", {
                   "delta_60s": sf.get("delta_60s"), "cvd": sf.get("cvd"),
                   "buy_volume_60s": sf.get("buy_volume_60s"), "sell_volume_60s": sf.get("sell_volume_60s"),
                   "trade_count_60s": sf.get("trade_count_60s"),
                   "trade_intensity_60s": sf.get("trade_intensity_60s"),
                   "source": "binance_agg_trade_stream",
                   "delta_12": feats.get("delta_12"), "cvd_slope": feats.get("cvd_slope"),
               })
    else:
        add(9, f"Delta(12 bars) {safe_float(feats.get('delta_12'), 0.0):+.2f}, CVD slope {safe_float(feats.get('cvd_slope'), 0.0):+.3f}.", {
            "delta_12": feats.get("delta_12"), "cvd_slope": feats.get("cvd_slope"),
            "cvd_slope_change": feats.get("cvd_slope_change"),
        })
    add(10, "Absorption detected (high volume, small range)." if feats.get("absorption") else "No absorption signal.", {
        "absorption": feats.get("absorption"), "volume_z": feats.get("volume_z"),
        "note": "Candle heuristic only; streaming trade+book absorption is not built.",
    })
    add(11, ("Bullish sweep-and-reclaim." if feats.get("sweep_down") else "Bearish sweep-and-reject." if feats.get("sweep_up")
             else f"No sweep. Depth OBI(20) {book.get('obi20') if feats.get('has_book') else 'n/a'}."), {
        "sweep_down": feats.get("sweep_down"), "sweep_up": feats.get("sweep_up"),
        "bid_wall_ratio": book.get("bid_wall_ratio"), "ask_wall_ratio": book.get("ask_wall_ratio"),
        "gap_max_bps": book.get("gap_max_bps"), "depth_changes": book.get("depth_changes"),
    })
    if prof:
        add(12, f"POC {prof.get('poc'):.4g}, VAH {prof.get('vah'):.4g}, VAL {prof.get('val'):.4g}.", prof)
    else:
        add(12, "Profile unavailable.", {}, "ABSTAIN")
    add(13, (f"Funding {deriv.get('funding_apr_pct'):+.2f}% APR, OI change {deriv.get('oi_change_pct')}%, L/S {deriv.get('long_short_ratio')}."
             if feats.get("has_derivs") else "Derivatives data missing."), deriv,
        "OK" if feats.get("has_derivs") else "ABSTAIN")
    add(14, "Formulas ready (BS, greeks, IV, GEX). No live options chain feed in Phase 1.", {}, "FORMULAS_ONLY")
    add(15, f"RV short/long ratio {feats.get('rv_ratio'):.2f}, ATR {feats.get('atr_pct'):.2f}%, EWMA {feats.get('ewma_vol'):.4f}.", {
        "rv_short": feats.get("rv_short"), "rv_long": feats.get("rv_long"), "rv_ratio": feats.get("rv_ratio"),
        "ewma_vol": feats.get("ewma_vol"), "parkinson_last": feats.get("parkinson_last"),
        "garman_klass_last": feats.get("gk_last"), "atr_pct": feats.get("atr_pct"),
    })
    add(16, f"Z-score {feats.get('zscore20'):+.2f}, RSI {feats.get('rsi'):.1f}, ROC(10) {feats.get('roc10'):+.2f}%, VWAP dev {feats.get('vwap_dev_bps')} bps.", {
        "zscore20": feats.get("zscore20"), "rsi": feats.get("rsi"), "roc10": feats.get("roc10"),
        "vwap_dev_bps": feats.get("vwap_dev_bps"),
    })
    add(17, f"Bybit diff {cross.get('bybit_diff_bps')} bps, spot-perp basis {cross.get('spot_perp_basis_bps')} bps.", cross)
    add(18, f"Regime: {feats.get('regime_label')} (trend {feats.get('trend')}, strength {feats.get('trend_strength'):+.2f}).", {
        "regime": feats.get("regime"), "regime_label": feats.get("regime_label"),
        "trend": feats.get("trend"), "trend_strength": feats.get("trend_strength"),
    })
    dq = feats.get("dq") or {}
    dq_summary = f"Data quality {dq.get('status')} (source {dq.get('source', 'rest_snapshot')}"
    if stream:
        dq_summary += f", stream {stream.get('feed_status')}, feed age {stream.get('feed_age_ms')} ms"
    dq_summary += f"); flags: {', '.join(dq.get('flags') or []) or 'none'}."
    add(19, dq_summary, dq, "OK" if dq.get("status") == "OK" else dq.get("status", "DEGRADED"))
    return out


# --------------------------------------------------------------------------- strategy agents
def momentum_strategy(f: dict) -> dict:
    name, num = "momentum_strategy_agent", 22
    if not f.get("ok"):
        return _absent(name, num, "NO_DATA")
    strength = f["trend_strength"]
    roc = f.get("roc10") or 0.0
    rsi = f.get("rsi") or 50.0
    if f["trend"] == "UP" and roc > 0.05 and rsi < 82:
        score = _clamp(0.35 + 0.22 * min(2.0, abs(strength)) + 0.02 * min(10.0, roc), 0, 0.95)
        return _proposal(name, num, "BUY", score, score, ["EMA_ALIGNED_UP", "POSITIVE_ROC", "RSI_NOT_OVERBOUGHT"])
    if f["trend"] == "DOWN" and roc < -0.05 and rsi > 18:
        score = -_clamp(0.35 + 0.22 * min(2.0, abs(strength)) + 0.02 * min(10.0, abs(roc)), 0, 0.95)
        return _proposal(name, num, "SELL", score, abs(score), ["EMA_ALIGNED_DOWN", "NEGATIVE_ROC", "RSI_NOT_OVERSOLD"])
    return _absent(name, num, "NO_CLEAR_TREND")


def mean_reversion_strategy(f: dict) -> dict:
    name, num = "mean_reversion_strategy_agent", 23
    if not f.get("ok"):
        return _absent(name, num, "NO_DATA")
    z = f.get("zscore20")
    rsi = f.get("rsi")
    if z is None or rsi is None:
        return _absent(name, num, "NO_DATA")
    damp = 0.5 if abs(f.get("trend_strength") or 0) > 1.5 else 1.0
    if z <= -1.5 and rsi < 38:
        score = min(0.9, 0.30 + 0.22 * (abs(z) - 1.5) + 0.008 * (38 - rsi)) * damp
        return _proposal(name, num, "BUY", score, score, ["NEGATIVE_ZSCORE", "OVERSOLD_RSI", "FADE_EXTENSION"])
    if z >= 1.5 and rsi > 62:
        score = min(0.9, 0.30 + 0.22 * (abs(z) - 1.5) + 0.008 * (rsi - 62)) * damp
        return _proposal(name, num, "SELL", -score, score, ["POSITIVE_ZSCORE", "OVERBOUGHT_RSI", "FADE_EXTENSION"])
    return _absent(name, num, "PRICE_NEAR_FAIR_VALUE")


def order_flow_strategy(f: dict) -> dict:
    name, num = "order_flow_strategy_agent", 20
    if not f.get("ok") or not f.get("has_book"):
        return _absent(name, num, "BOOK_NOT_AVAILABLE")
    book = f["book"]
    obi = book.get("obi5")
    mp = book.get("micro_dev_bps")
    cvd_slope = f.get("cvd_slope") or 0.0
    if obi is None or mp is None:
        return _absent(name, num, "NO_DATA")
    flow = 0.50 * _clamp(obi / 0.40) + 0.30 * _clamp(cvd_slope / 0.30) + 0.20 * _clamp(mp / 2.0)
    if flow >= 0.28:
        conf = min(0.9, 0.35 + 0.6 * abs(flow))
        return _proposal(name, num, "BUY", conf, conf, ["BID_DOMINANT_DEPTH", "POSITIVE_CVD_SLOPE", "MICROPRICE_PREMIUM"])
    if flow <= -0.28:
        conf = min(0.9, 0.35 + 0.6 * abs(flow))
        return _proposal(name, num, "SELL", -conf, conf, ["ASK_DOMINANT_DEPTH", "NEGATIVE_CVD_SLOPE", "MICROPRICE_DISCOUNT"])
    return _absent(name, num, "FLOW_BALANCED")


def liquidity_strategy(f: dict) -> dict:
    name, num = "liquidity_strategy_agent", 21
    if not f.get("ok"):
        return _absent(name, num, "NO_DATA")
    close = f["price"]
    prof = f.get("profile") or {}
    if f.get("sweep_down") and (not prof or close >= prof.get("val", 0) * 0.98):
        return _proposal(name, num, "BUY", 0.62, 0.62, ["SWEEP_BELOW_LOWS", "RECLAIMED_LEVEL"])
    if f.get("sweep_up") and (not prof or close <= prof.get("vah", 1e18) * 1.02):
        return _proposal(name, num, "SELL", -0.62, 0.62, ["SWEEP_ABOVE_HIGHS", "REJECTED_LEVEL"])
    if f.get("has_book"):
        book = f["book"]
        obi = book.get("obi5") or 0.0
        if (book.get("bid_wall_ratio") or 0) >= 4.0 and obi > 0.25:
            return _proposal(name, num, "BUY", 0.50, 0.50, ["BID_WALL_SUPPORT", "BID_DOMINANT_DEPTH"])
        if (book.get("ask_wall_ratio") or 0) >= 4.0 and obi < -0.25:
            return _proposal(name, num, "SELL", -0.50, 0.50, ["ASK_WALL_RESISTANCE", "ASK_DOMINANT_DEPTH"])
    return _absent(name, num, "NO_LIQUIDITY_EVENT")


def breakout_strategy(f: dict) -> dict:
    name, num = "breakout_strategy_agent", 24
    if not f.get("ok"):
        return _absent(name, num, "NO_DATA")
    hi, lo, close = f.get("donchian_high"), f.get("donchian_low"), f["price"]
    vol_z = f.get("volume_z") or 0.0
    if hi is None or lo is None:
        return _absent(name, num, "NO_DATA")
    expansion = (f.get("rv_ratio") or 1.0) >= 1.05 or vol_z >= 0.5
    if close > hi and expansion:
        conf = min(0.9, 0.45 + 0.10 * min(2.0, max(0.0, vol_z)))
        return _proposal(name, num, "BUY", conf, conf, ["DONCHIAN_BREAKOUT_UP", "VOLUME_EXPANSION"])
    if close < lo and expansion:
        conf = min(0.9, 0.45 + 0.10 * min(2.0, max(0.0, vol_z)))
        return _proposal(name, num, "SELL", -conf, conf, ["DONCHIAN_BREAKOUT_DOWN", "VOLUME_EXPANSION"])
    return _absent(name, num, "NO_BREAKOUT")


def derivatives_strategy(f: dict) -> dict:
    name, num = "derivatives_strategy_agent", 25
    if not f.get("ok") or not f.get("has_derivs"):
        return _absent(name, num, "DERIVATIVES_NOT_AVAILABLE")
    d = f["derivatives"]
    apr = d.get("funding_apr_pct")
    oi_chg = d.get("oi_change_pct")
    basis_bps = d.get("mark_basis_bps") or 0.0
    if apr is None or oi_chg is None:
        return _absent(name, num, "NO_DATA")
    if apr <= -10.0 and oi_chg > 0.05:
        return _proposal(name, num, "BUY", 0.55, 0.55, ["NEGATIVE_FUNDING_EXTREME", "OI_RISING_SHORT_CROWD"])
    if apr >= 20.0 and oi_chg > 0.05:
        return _proposal(name, num, "SELL", -0.55, 0.55, ["POSITIVE_FUNDING_EXTREME", "OI_RISING_LONG_CROWD"])
    if basis_bps <= -8.0 and apr < 0:
        return _proposal(name, num, "BUY", 0.45, 0.45, ["PERP_DISCOUNT", "NEGATIVE_FUNDING"])
    if basis_bps >= 8.0 and apr > 0.10:
        return _proposal(name, num, "SELL", -0.45, 0.45, ["PERP_PREMIUM", "POSITIVE_FUNDING"])
    return _absent(name, num, "DERIVATIVES_NEUTRAL")


STRATEGY_FUNCS = [
    momentum_strategy, mean_reversion_strategy, order_flow_strategy,
    liquidity_strategy, breakout_strategy, derivatives_strategy,
]


def evaluate_strategies(feats: dict) -> list[dict]:
    proposals = []
    for fn in STRATEGY_FUNCS:
        t0 = time.perf_counter()
        try:
            p = fn(feats)
        except Exception as exc:  # never let an agent exception cross the boundary
            p = _proposal(fn.__name__, 0, "ABSTAIN", 0.0, 0.0, ["AGENT_ERROR", str(exc)[:80]])
        p["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        p["provenance"] = _provenance(feats)
        proposals.append(p)
    return proposals


# --------------------------------------------------------------------------- council (27)
def council_decision(feats: dict, cfg: dict, proposals: list[dict] | None = None, *, gate_dq: bool = True) -> dict:
    """Regime-aware, weight-based aggregation with conflict and abstain rules."""
    risk_cfg = cfg.get("risk", {})
    proposals = proposals if proposals is not None else evaluate_strategies(feats)
    t0 = time.perf_counter()
    now = now_ms()
    decision: dict[str, Any] = {
        "agent": "signal_council_agent", "number": 27, "agent_version": AGENT_VERSION,
        "as_of_ts_ms": now, "side": "NO_TRADE", "action": "FLAT", "confidence": 0.0,
        "score": 0.0, "regime": "UNKNOWN", "entry": None, "stop": None, "target": None,
        "stop_distance": None, "target_distance": None, "rr_gross": None,
        "rationale_codes": [], "votes": proposals, "weights": {}, "supporters": 0,
        "opponents": 0, "notes": [], "latency_ms": 0.0,
        "provenance": _provenance(feats),
    }
    if not feats.get("ok"):
        decision["rationale_codes"] = ["NO_FEATURE_DATA"]
        return decision
    dq = feats.get("dq") or {}
    if gate_dq and (dq.get("status") != "OK" or not feats.get("has_book")):
        decision["regime"] = feats.get("regime_label", "UNKNOWN")
        decision["rationale_codes"] = ["DATA_QUALITY_GATE"] + list(dq.get("flags") or [])
        return decision
    stream = feats.get("stream")
    if gate_dq and isinstance(stream, dict) and stream.get("feed_status") not in (None, "HEALTHY"):
        decision["regime"] = feats.get("regime_label", "UNKNOWN")
        decision["rationale_codes"] = ["DATA_QUALITY_GATE", "STREAM_" + str(stream.get("feed_status"))] + \
            [str(r) for r in (stream.get("reasons") or [])][:3]
        return decision
    regime = feats.get("regime", "RANGE")
    weights_for_regime = REGIME_WEIGHTS.get(regime, REGIME_WEIGHTS["RANGE"])
    active = {p["agent"]: p for p in proposals if p["agent"] in weights_for_regime}
    w_total = sum(weights_for_regime[a] for a in active) or 1.0
    net = 0.0
    w_by_agent: dict[str, float] = {}
    for agent, p in active.items():
        w = weights_for_regime[agent] / w_total
        w_by_agent[agent] = round(w, 4)
        net += w * p["score"]
    direction = 1 if net > 0 else -1
    supporters = [p for p in active.values() if direction * p["score"] >= 0.20]
    opponents = [p for p in active.values() if direction * p["score"] <= -0.20]
    max_sup = max([abs(p["score"]) for p in supporters], default=0.0)
    max_opp = max([abs(p["score"]) for p in opponents], default=0.0)
    dq_conf = float(dq.get("confidence", 1.0))
    support_weighted = sum(w_by_agent[a] * p["score"] for a, p in active.items() if direction * p["score"] > 0)
    oppose_weighted = -sum(w_by_agent[a] * p["score"] for a, p in active.items() if direction * p["score"] < 0)
    confidence = _clamp(abs(net) * 2.4 * (0.65 + 0.12 * min(3, len(supporters))) * dq_conf, 0.0, 0.95)
    entry = feats.get("price")
    atr = feats.get("atr")
    stop_mult = float(risk_cfg.get("stop_atr_mult", 1.2))
    target_mult = float(risk_cfg.get("target_atr_mult", 1.8))
    stop_dist = atr * stop_mult if atr else None
    target_dist = atr * target_mult if atr else None
    decision.update({
        "regime": feats.get("regime_label", regime), "score": round(net, 4),
        "confidence": round(confidence, 4), "supporters": len(supporters),
        "opponents": len(opponents), "weights": w_by_agent,
        "support_weighted": round(support_weighted, 4), "oppose_weighted": round(oppose_weighted, 4),
        "entry": _round_px(entry) if entry else None,
        "stop_distance": stop_dist, "target_distance": target_dist,
        "rr_gross": round(target_dist / stop_dist, 3) if stop_dist else None,
        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    })
    codes: list[str] = []
    if len(supporters) < 2:
        codes.append("INSUFFICIENT_AGREEMENT")
    if oppose_weighted > 0 and oppose_weighted >= 0.6 * max(support_weighted, 1e-9):
        codes.append("CONFLICTING_SIGNALS")
    if abs(net) < 0.18:
        codes.append("WEAK_EDGE")
    if confidence < float(risk_cfg.get("min_confidence", 0.55)):
        codes.append("CONFIDENCE_BELOW_MIN")
    if entry is None or not stop_dist or not target_dist:
        codes.append("MISSING_ENTRY_OR_ATR")
    if codes:
        decision["rationale_codes"] = codes
        return decision
    side = "BUY" if net > 0 else "SELL"
    if side == "BUY":
        stop = entry - stop_dist
        target = entry + target_dist
    else:
        stop = entry + stop_dist
        target = entry - target_dist
    decision.update({
        "side": side, "action": "LONG" if side == "BUY" else "SHORT",
        "stop": _round_px(stop), "target": _round_px(target),
        "rationale_codes": ["COUNCIL_APPROVED", f"REGIME_{regime}"] + [
            c for p in supporters for c in p["rationale_codes"][:1]
        ][:4],
    })
    return decision


def council_weights_for_ui(feats: dict) -> dict:
    regime = feats.get("regime", "RANGE") if feats.get("ok") else "RANGE"
    return {"regime": regime, "weights": REGIME_WEIGHTS.get(regime, REGIME_WEIGHTS["RANGE"])}


def registry_with_status(feats: dict | None = None, proposals: list[dict] | None = None) -> list[dict]:
    prop_by_agent = {p["agent"]: p for p in (proposals or [])}
    rows = []
    for a in AGENT_REGISTRY:
        row = dict(a)
        p = prop_by_agent.get(a["agent"])
        if p:
            row["signal"] = p["signal"]
            row["score"] = p["score"]
            row["confidence"] = p["confidence"]
            row["rationale_codes"] = p["rationale_codes"]
        else:
            row["signal"] = None
        rows.append(row)
    return rows
