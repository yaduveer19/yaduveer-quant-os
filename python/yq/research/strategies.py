"""Quantitative Strategy Framework & Multi-Timeframe Analysis (Phase 4).

Common ResearchStrategy interface + 10 independent research strategies + strict
closed-bar Multi-Timeframe (MTF) alignment (no higher-timeframe look-ahead!).

ABSTAIN and INSUFFICIENT_DATA are valid, frequent outcomes. No strategy is
assumed profitable and none may place an order or bypass the Risk Engine.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Sequence

from .. import quant as q
from . import features as fe
from .contracts import ExecutionMode, make_provenance

STRATEGY_FRAMEWORK_VERSION = "strategies_v1"
MTF_TIMEFRAMES = ("1m", "3m", "5m", "15m", "30m", "1h", "4h")
TF_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "4h": 14_400_000,
}


@dataclass
class StrategySpec:
    strategy_id: str
    version: str
    name: str
    required_data: list[str]
    required_features: list[str]
    eligible_regimes: list[str]
    entry_conditions: str
    exit_conditions: str
    stop_loss_logic: str
    take_profit_logic: str
    time_exit_bars: int
    invalidations: list[str]
    expected_cost_bps_rt: float = 14.0
    max_risk_pct: float = 0.5


@dataclass
class StrategySignal:
    strategy_id: str
    version: str
    symbol: str
    signal: str  # LONG | SHORT | ABSTAIN | INSUFFICIENT_DATA
    score: float  # [-1, 1]
    confidence: float  # [0, 1] uncalibrated unless calibrated by ml/validation
    entry: float | None = None
    stop: float | None = None
    target: float | None = None
    time_exit_bars: int | None = None
    expected_cost_bps_rt: float = 14.0
    expected_gross_bps: float | None = None
    expected_net_bps: float | None = None
    reasons: list[str] = field(default_factory=list)
    abstain_reason: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _abstain(spec: StrategySpec, symbol: str, reason: str, prov: dict, *,
             insufficient: bool = False, evidence: dict | None = None) -> StrategySignal:
    return StrategySignal(
        strategy_id=spec.strategy_id, version=spec.version, symbol=symbol,
        signal="INSUFFICIENT_DATA" if insufficient else "ABSTAIN",
        score=0.0, confidence=0.0, time_exit_bars=spec.time_exit_bars,
        expected_cost_bps_rt=spec.expected_cost_bps_rt,
        abstain_reason=reason, reasons=[reason], evidence=evidence or {}, provenance=prov,
    )


def _emit(spec: StrategySpec, symbol: str, side: str, score: float, conf: float,
          price: float, atr_v: float, stop_mult: float, target_mult: float,
          reasons: list[str], evidence: dict, prov: dict) -> StrategySignal:
    s = 1.0 if side == "LONG" else -1.0
    stop_dist = max(atr_v * stop_mult, price * 0.001)
    tgt_dist = atr_v * target_mult
    exp_gross_bps = (tgt_dist / price) * 10_000.0 * conf - (stop_dist / price) * 10_000.0 * (1.0 - conf)
    exp_net_bps = exp_gross_bps - spec.expected_cost_bps_rt
    return StrategySignal(
        strategy_id=spec.strategy_id, version=spec.version, symbol=symbol,
        signal=side, score=round(max(-1.0, min(1.0, score)), 4),
        confidence=round(max(0.0, min(0.90, conf)), 4),
        entry=price, stop=price - s * stop_dist, target=price + s * tgt_dist,
        time_exit_bars=spec.time_exit_bars,
        expected_cost_bps_rt=spec.expected_cost_bps_rt,
        expected_gross_bps=round(exp_gross_bps, 3),
        expected_net_bps=round(exp_net_bps, 3),
        reasons=reasons, evidence=evidence, provenance=prov,
    )


# ------------------------------------------------------------ Multi-Timeframe
def resample_closed_candles(
    candles_1m_or_base: Sequence[dict],
    target_tf: str,
    as_of_ts_ms: int,
) -> list[dict]:
    """Aggregate base candles into ONLY *strictly closed* higher-timeframe candles.

    A higher-timeframe bar [bucket_start, bucket_start + tf_ms) is included ONLY
    when ``bucket_start + tf_ms <= as_of_ts_ms`` — preventing any HTF look-ahead.
    """
    tf_ms = TF_MS.get(target_tf)
    if tf_ms is None:
        raise ValueError(f"Unsupported timeframe: {target_tf!r}")
    buckets: dict[int, list[dict]] = {}
    for c in candles_1m_or_base or []:
        ot = int(c.get("open_time") or 0)
        ct = int(c.get("close_time") or (ot + 1))
        if ct > as_of_ts_ms:
            continue  # drop any base candle not yet closed as of as_of_ts_ms
        b = (ot // tf_ms) * tf_ms
        buckets.setdefault(b, []).append(c)
    out: list[dict] = []
    for b in sorted(buckets):
        b_end = b + tf_ms
        if b_end > as_of_ts_ms:
            continue  # HTF bar still forming -> MUST NOT be used
        grp = sorted(buckets[b], key=lambda x: int(x.get("open_time") or 0))
        out.append({
            "open_time": b,
            "close_time": b_end,
            "open": float(grp[0]["open"]),
            "high": max(float(x["high"]) for x in grp),
            "low": min(float(x["low"]) for x in grp),
            "close": float(grp[-1]["close"]),
            "volume": sum(float(x.get("volume") or 0.0) for x in grp),
        })
    return out


def multi_timeframe_analysis(
    base_candles: Sequence[dict],
    *,
    timeframes: Sequence[str] = ("5m", "15m", "1h", "4h"),
    as_of_ts_ms: int | None = None,
    symbol: str = "BTCUSDT",
    venue: str = "BINANCE",
    data_mode: str | ExecutionMode = ExecutionMode.HISTORICAL,
) -> dict[str, Any]:
    """Compute aligned multi-timeframe direction/volatility signals & flag disagreements."""
    if not base_candles:
        return {"ok": False, "reason": "NO_CANDLES", "timeframes": {}, "disagreements": []}
    as_of = int(as_of_ts_ms if as_of_ts_ms is not None else (base_candles[-1].get("close_time") or base_candles[-1].get("open_time") or 0))
    tf_out: dict[str, dict[str, Any]] = {}
    dirs: dict[str, int] = {}
    for tf in timeframes:
        bars = resample_closed_candles(base_candles, tf, as_of)
        if len(bars) < 25:
            tf_out[tf] = {"ok": False, "bars": len(bars), "direction": "INSUFFICIENT", "reason": "NEED_25_CLOSED_BARS"}
            continue
        closes = [b["close"] for b in bars]
        rets = fe.log_returns(closes)
        e9 = q.ema(closes, 9)[-1]
        e21 = q.ema(closes, 21)[-1]
        vol = fe.rolling_volatility(rets, min(20, len(rets)))
        slope = q.linreg_slope(closes[-15:])
        d = 1 if (e9 and e21 and e9 > e21 and (slope or 0) > 0) else (
            -1 if (e9 and e21 and e9 < e21 and (slope or 0) < 0) else 0
        )
        dirs[tf] = d
        tf_out[tf] = {
            "ok": True,
            "bars": len(bars),
            "last_closed_ts_ms": bars[-1]["close_time"],
            "direction": "BULL" if d > 0 else ("BEAR" if d < 0 else "NEUTRAL"),
            "vol": round(vol, 6) if vol is not None else None,
            "ema_spread_bps": round((e9 - e21) / closes[-1] * 10_000.0, 3) if (e9 and e21 and closes[-1]) else None,
        }
    active_dirs = {k: v for k, v in dirs.items() if v != 0}
    disagreements: list[str] = []
    if len(set(active_dirs.values())) > 1:
        bulls = [k for k, v in active_dirs.items() if v > 0]
        bears = [k for k, v in active_dirs.items() if v < 0]
        disagreements.append(f"MTF_CONFLICT:BULL({','.join(bulls)})_VS_BEAR({','.join(bears)})")
    alignment = (
        "ALIGNED_BULL" if active_dirs and all(v > 0 for v in active_dirs.values())
        else ("ALIGNED_BEAR" if active_dirs and all(v < 0 for v in active_dirs.values())
              else ("CONFLICTING" if disagreements else "NEUTRAL"))
    )
    return {
        "ok": True,
        "as_of_ts_ms": as_of,
        "timeframes": tf_out,
        "alignment": alignment,
        "disagreements": disagreements,
        "no_htf_lookahead": True,
        "provenance": make_provenance(
            venue=venue, symbol=symbol, source="mtf_analyzer",
            event_ts_ms=as_of, receive_ts_ms=as_of, feature_ts_ms=as_of,
            data_quality="OK", data_mode=data_mode, calc_version=STRATEGY_FRAMEWORK_VERSION,
        ),
    }


# ------------------------------------------------------------ 10 strategies
STRATEGY_SPECS: dict[str, StrategySpec] = {
    "stat_momentum": StrategySpec(
        "stat_momentum", "1.0", "Statistical Momentum", ["candles"],
        ["ret_10", "ret_20", "atr_14", "rolling_vol_20"], ["TREND_UP", "TREND_DOWN", "VOL_EXPANSION"],
        "Normalized 10- and 20-bar return z-score aligned > 1.2.", "Opposite momentum or time exit.",
        "1.2 * ATR", "2.4 * ATR", 16, ["HIGH_VOL shock", "RANGE regime"]),
    "mean_reversion": StrategySpec(
        "mean_reversion", "1.0", "Mean Reversion", ["candles"],
        ["zscore_20", "rsi_14", "ou_half_life_bars", "atr_14"], ["RANGE", "LOW_VOL", "VOL_CONTRACTION"],
        "zscore_20 extreme (|z| >= 2.0) with RSI confirmation and non-trending regime.",
        "Return to mean or time exit.", "1.2 * ATR", "1.8 * ATR", 12, ["Strong trend", "Event shock"]),
    "vol_breakout": StrategySpec(
        "vol_breakout", "1.0", "Volatility Breakout", ["candles"],
        ["donchian_20", "atr_14", "vol_ratio"], ["VOL_CONTRACTION", "VOL_EXPANSION", "TREND_UP", "TREND_DOWN"],
        "Close breaks 20-bar high/low with ATR/volume expansion.", "Re-entry inside channel or time exit.",
        "1.4 * ATR", "2.8 * ATR", 20, ["False breakout", "Wide spread"]),
    "orderflow_imbalance": StrategySpec(
        "orderflow_imbalance", "1.0", "Order-Flow Imbalance", ["candles", "l2_book"],
        ["obi_5", "obi_20", "microprice_dev_bps", "atr_14"], ["TREND_UP", "TREND_DOWN", "RANGE"],
        "Aligned L2 OBI(5), OBI(20) and microprice deviation.", "OBI flips sign or time exit.",
        "1.0 * ATR", "1.8 * ATR", 6, ["Book INVALID", "Wide spread"]),
    "liquidity_pressure": StrategySpec(
        "liquidity_pressure", "1.0", "Liquidity Pressure", ["candles", "l2_book"],
        ["queue_pressure_proxy", "depth_change_bid_5", "depth_change_ask_5", "atr_14"],
        ["RANGE", "TREND_UP", "TREND_DOWN"],
        "Sustained top-of-book queue pressure proxy and depth addition.", "Depth pulls away.",
        "1.0 * ATR", "1.8 * ATR", 6, ["Book INVALID", "Spoof risk (L2 only)"]),
    "vwap_reversion": StrategySpec(
        "vwap_reversion", "1.0", "VWAP Deviation & Reversion", ["candles"],
        ["vwap_dev_bps", "atr_14", "zscore_20"], ["RANGE", "LOW_VOL"],
        "Price deviates >= 2.0 sigma/ATR proxy from rolling VWAP in non-shock regime.",
        "Touch rolling VWAP or time exit.", "1.2 * ATR", "1.8 * ATR", 12, ["Strong directional trend"]),
    "volume_profile": StrategySpec(
        "volume_profile", "1.0", "Volume Profile Auction", ["candles"],
        ["poc", "vah", "val", "atr_14"], ["RANGE", "LOW_VOL"],
        "Price rejects outside VAH/VAL back toward POC.", "Acceptance beyond value area.",
        "1.2 * ATR", "2.0 * ATR", 14, ["Low sample bars", "Trend breakout"]),
    "delta_cvd_divergence": StrategySpec(
        "delta_cvd_divergence", "1.0", "Delta / CVD Divergence", ["candles", "trades"],
        ["delta_divergence", "buy_sell_imbalance", "atr_14"], ["RANGE", "TREND_UP", "TREND_DOWN"],
        "Trade-flow delta opposes recent price move (possible exhaustion/absorption).",
        "Price confirms reversal or invalidation.", "1.2 * ATR", "2.0 * ATR", 10, ["Trades missing"]),
    "regime_conditional": StrategySpec(
        "regime_conditional", "1.0", "Regime-Conditional Meta", ["candles"],
        ["regime", "ret_10", "zscore_20", "atr_14"], ["TREND_UP", "TREND_DOWN", "RANGE", "LOW_VOL"],
        "Momentum rules in TREND regimes, mean-reversion in RANGE/LOW_VOL; abstains otherwise.",
        "Regime switch or stop/target.", "1.2 * ATR", "2.2 * ATR", 16, ["CONFLICTING", "EVENT_SHOCK", "LIQUIDITY_STRESS"]),
    "cross_sectional_rs": StrategySpec(
        "cross_sectional_rs", "1.0", "Cross-Sectional Relative Strength", ["multi_symbol_candles"],
        ["peer_returns"], ["TREND_UP", "TREND_DOWN", "RANGE"],
        "Long top-quartile / short bottom-quartile 20-bar return vs peers when dispersion >= 1.5%.",
        "Rank reverts to median or time exit.", "1.5 * ATR", "2.5 * ATR", 20, ["Insufficient peer universe"]),
}


def evaluate_all_strategies(
    ctx: dict[str, Any],
    *,
    symbol: str = "BTCUSDT",
    venue: str = "BINANCE",
    data_mode: str | ExecutionMode = ExecutionMode.HISTORICAL,
) -> list[StrategySignal]:
    """Run all 10 research strategies against a context dict.

    Expected ctx keys:
      candles (required), features (optional precomputed compute_feature_vector()['features']),
      regime (optional classify_regime() dict), peer_returns (optional dict[symbol, float]),
      book_valid (optional bool), data_quality (optional str).
    """
    candles = ctx.get("candles") or []
    dq_status = str(ctx.get("data_quality") or "OK").upper()
    last_ts = int(candles[-1].get("close_time") or candles[-1].get("open_time") or 0) if candles else None
    prov = make_provenance(
        venue=venue, symbol=symbol, source=ctx.get("source") or "research_strategies",
        event_ts_ms=last_ts, receive_ts_ms=last_ts, feature_ts_ms=last_ts,
        data_quality=dq_status, data_mode=data_mode, calc_version=STRATEGY_FRAMEWORK_VERSION,
    )
    if dq_status not in ("OK", "HEALTHY"):
        return [_abstain(sp, symbol, f"DATA_QUALITY_{dq_status}", prov, insufficient=True)
                for sp in STRATEGY_SPECS.values()]
    if len(candles) < 30:
        return [_abstain(sp, symbol, "NEED_30_CANDLES", prov, insufficient=True)
                for sp in STRATEGY_SPECS.values()]

    fv = ctx.get("features")
    if fv is None:
        fv = fe.compute_feature_vector(candles, symbol=symbol, venue=venue, data_mode=data_mode).get("features") or {}
    reg_dict = ctx.get("regime") or {}
    reg_name = str(reg_dict.get("regime") or "RANGE")
    price = float(candles[-1]["close"])
    atr_v = fv.get("atr_14")
    if not atr_v or atr_v <= 0 or price <= 0:
        return [_abstain(sp, symbol, "MISSING_ATR_OR_PRICE", prov, insufficient=True)
                for sp in STRATEGY_SPECS.values()]

    closes = [float(c["close"]) for c in candles]
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
    out: list[StrategySignal] = []

    # 1. Statistical Momentum
    sp = STRATEGY_SPECS["stat_momentum"]
    r10, r20, vol20 = fv.get("ret_10"), fv.get("ret_20"), fv.get("rolling_vol_20")
    if r10 is None or r20 is None or not vol20 or vol20 <= 0:
        out.append(_abstain(sp, symbol, "MISSING_RETURNS_OR_VOL", prov, insufficient=True))
    elif reg_name in ("EVENT_SHOCK", "LIQUIDITY_STRESS", "CONFLICTING"):
        out.append(_abstain(sp, symbol, f"REGIME_INELIGIBLE_{reg_name}", prov))
    else:
        z10 = r10 / (vol20 * math.sqrt(10.0))
        z20 = r20 / (vol20 * math.sqrt(20.0))
        if z10 > 1.2 and z20 > 0.8:
            conf = min(0.75, 0.45 + 0.08 * min(z10, 3.0))
            out.append(_emit(sp, symbol, "LONG", min(1.0, z10 / 2.5), conf, price, atr_v, 1.2, 2.4,
                             ["MOM_Z_ALIGNED_LONG"], {"z10": round(z10, 3), "z20": round(z20, 3)}, prov))
        elif z10 < -1.2 and z20 < -0.8:
            conf = min(0.75, 0.45 + 0.08 * min(abs(z10), 3.0))
            out.append(_emit(sp, symbol, "SHORT", max(-1.0, z10 / 2.5), conf, price, atr_v, 1.2, 2.4,
                             ["MOM_Z_ALIGNED_SHORT"], {"z10": round(z10, 3), "z20": round(z20, 3)}, prov))
        else:
            out.append(_abstain(sp, symbol, "NO_MOMENTUM_THRESHOLD", prov, evidence={"z10": round(z10, 3), "z20": round(z20, 3)}))

    # 2. Mean Reversion
    sp = STRATEGY_SPECS["mean_reversion"]
    z20_px, rsi14 = fv.get("zscore_20"), fv.get("rsi_14")
    if z20_px is None or rsi14 is None:
        out.append(_abstain(sp, symbol, "MISSING_ZSCORE_OR_RSI", prov, insufficient=True))
    elif reg_name in ("TREND_UP", "TREND_DOWN", "EVENT_SHOCK", "LIQUIDITY_STRESS"):
        out.append(_abstain(sp, symbol, f"REGIME_INELIGIBLE_{reg_name}", prov))
    elif z20_px <= -2.0 and rsi14 <= 35:
        out.append(_emit(sp, symbol, "LONG", min(1.0, abs(z20_px) / 3.0), 0.56, price, atr_v, 1.2, 1.8,
                         ["MR_OVERSOLD_LONG"], {"zscore_20": round(z20_px, 3), "rsi_14": round(rsi14, 2)}, prov))
    elif z20_px >= 2.0 and rsi14 >= 65:
        out.append(_emit(sp, symbol, "SHORT", max(-1.0, -abs(z20_px) / 3.0), 0.56, price, atr_v, 1.2, 1.8,
                         ["MR_OVERBOUGHT_SHORT"], {"zscore_20": round(z20_px, 3), "rsi_14": round(rsi14, 2)}, prov))
    else:
        out.append(_abstain(sp, symbol, "NO_MEAN_REVERSION_EXTREME", prov))

    # 3. Volatility Breakout (Donchian 20 on prior closed bars)
    sp = STRATEGY_SPECS["vol_breakout"]
    prior_hi = max(highs[-21:-1])
    prior_lo = min(lows[-21:-1])
    vr = float((reg_dict.get("evidence") or {}).get("vol_ratio") or 1.0)
    if vr < 1.05:
        out.append(_abstain(sp, symbol, "NO_VOL_EXPANSION", prov, evidence={"vol_ratio": round(vr, 3)}))
    elif price > prior_hi:
        out.append(_emit(sp, symbol, "LONG", 0.72, 0.57, price, atr_v, 1.4, 2.8,
                         ["DONCHIAN_BREAK_UP"], {"prior_hi": prior_hi, "vol_ratio": round(vr, 3)}, prov))
    elif price < prior_lo:
        out.append(_emit(sp, symbol, "SHORT", -0.72, 0.57, price, atr_v, 1.4, 2.8,
                         ["DONCHIAN_BREAK_DOWN"], {"prior_lo": prior_lo, "vol_ratio": round(vr, 3)}, prov))
    else:
        out.append(_abstain(sp, symbol, "INSIDE_DONCHIAN_CHANNEL", prov))

    # 4. Order-Flow Imbalance (requires valid L2 book)
    sp = STRATEGY_SPECS["orderflow_imbalance"]
    ob = fv.get("order_book")
    if not isinstance(ob, dict) or not ob.get("valid"):
        out.append(_abstain(sp, symbol, "BOOK_UNAVAILABLE_OR_INVALID", prov, insufficient=True))
    else:
        obi5, obi20, mp_bps = ob.get("obi_5"), ob.get("obi_20"), ob.get("microprice_dev_bps")
        if obi5 is None or obi20 is None or mp_bps is None:
            out.append(_abstain(sp, symbol, "MISSING_BOOK_FEATURES", prov, insufficient=True))
        elif obi5 > 0.25 and obi20 > 0.15 and mp_bps > 0:
            out.append(_emit(sp, symbol, "LONG", min(1.0, obi5), 0.56, price, atr_v, 1.0, 1.8,
                             ["OBI_MICROPRICE_LONG"], {"obi_5": obi5, "obi_20": obi20, "mp_bps": mp_bps}, prov))
        elif obi5 < -0.25 and obi20 < -0.15 and mp_bps < 0:
            out.append(_emit(sp, symbol, "SHORT", max(-1.0, obi5), 0.56, price, atr_v, 1.0, 1.8,
                             ["OBI_MICROPRICE_SHORT"], {"obi_5": obi5, "obi_20": obi20, "mp_bps": mp_bps}, prov))
        else:
            out.append(_abstain(sp, symbol, "OBI_NOT_ALIGNED", prov))

    # 5. Liquidity Pressure (requires valid L2 book)
    sp = STRATEGY_SPECS["liquidity_pressure"]
    if not isinstance(ob, dict) or not ob.get("valid") or ob.get("queue_pressure_proxy") is None:
        out.append(_abstain(sp, symbol, "BOOK_UNAVAILABLE_OR_INVALID", prov, insufficient=True))
    else:
        qp = float(ob["queue_pressure_proxy"])
        dc_b = ob.get("depth_change_bid_5")
        dc_a = ob.get("depth_change_ask_5")
        if qp >= 0.40 and (dc_b is None or dc_b >= 0):
            out.append(_emit(sp, symbol, "LONG", qp, 0.53, price, atr_v, 1.0, 1.8,
                             ["LIQ_BID_PRESSURE_PROXY"], {"queue_pressure_proxy": round(qp, 3)}, prov))
        elif qp <= -0.40 and (dc_a is None or dc_a >= 0):
            out.append(_emit(sp, symbol, "SHORT", qp, 0.53, price, atr_v, 1.0, 1.8,
                             ["LIQ_ASK_PRESSURE_PROXY"], {"queue_pressure_proxy": round(qp, 3)}, prov))
        else:
            out.append(_abstain(sp, symbol, "PRESSURE_NEUTRAL", prov))

    # 6. VWAP Deviation & Reversion
    sp = STRATEGY_SPECS["vwap_reversion"]
    vw_bps = fv.get("vwap_dev_bps")
    atr_bps = atr_v / price * 10_000.0
    if vw_bps is None or atr_bps <= 0:
        out.append(_abstain(sp, symbol, "MISSING_VWAP", prov, insufficient=True))
    elif reg_name in ("TREND_UP", "TREND_DOWN", "EVENT_SHOCK"):
        out.append(_abstain(sp, symbol, f"REGIME_INELIGIBLE_{reg_name}", prov))
    elif vw_bps <= -2.0 * atr_bps:
        out.append(_emit(sp, symbol, "LONG", 0.60, 0.55, price, atr_v, 1.2, 1.8,
                         ["BELOW_VWAP_REVERSION_LONG"], {"vwap_dev_bps": round(vw_bps, 2)}, prov))
    elif vw_bps >= 2.0 * atr_bps:
        out.append(_emit(sp, symbol, "SHORT", -0.60, 0.55, price, atr_v, 1.2, 1.8,
                         ["ABOVE_VWAP_REVERSION_SHORT"], {"vwap_dev_bps": round(vw_bps, 2)}, prov))
    else:
        out.append(_abstain(sp, symbol, "NEAR_VWAP", prov))

    # 7. Volume Profile Auction
    sp = STRATEGY_SPECS["volume_profile"]
    vp = fv.get("volume_profile")
    if not isinstance(vp, dict) or vp.get("vah") is None or vp.get("val") is None:
        out.append(_abstain(sp, symbol, "MISSING_VOLUME_PROFILE", prov, insufficient=True))
    elif reg_name in ("EVENT_SHOCK", "LIQUIDITY_STRESS"):
        out.append(_abstain(sp, symbol, f"REGIME_INELIGIBLE_{reg_name}", prov))
    elif price < vp["val"] and closes[-1] > float(candles[-1]["open"]):
        out.append(_emit(sp, symbol, "LONG", 0.55, 0.54, price, atr_v, 1.2, 2.0,
                         ["VP_BELOW_VAL_REJECTION"], {"val": vp["val"], "poc": vp["poc"]}, prov))
    elif price > vp["vah"] and closes[-1] < float(candles[-1]["open"]):
        out.append(_emit(sp, symbol, "SHORT", -0.55, 0.54, price, atr_v, 1.2, 2.0,
                         ["VP_ABOVE_VAH_REJECTION"], {"vah": vp["vah"], "poc": vp["poc"]}, prov))
    else:
        out.append(_abstain(sp, symbol, "INSIDE_VALUE_AREA_OR_NO_REJECTION", prov))

    # 8. Delta / CVD Divergence (requires trade flow)
    sp = STRATEGY_SPECS["delta_cvd_divergence"]
    tf = fv.get("trade_flow")
    if not isinstance(tf, dict) or tf.get("delta_divergence") is None:
        out.append(_abstain(sp, symbol, "TRADE_FLOW_UNAVAILABLE", prov, insufficient=True))
    elif tf["delta_divergence"] > 0:
        out.append(_emit(sp, symbol, "LONG", 0.55, 0.54, price, atr_v, 1.2, 2.0,
                         ["BULLISH_DELTA_DIVERGENCE"], {"delta_divergence": tf["delta_divergence"]}, prov))
    elif tf["delta_divergence"] < 0:
        out.append(_emit(sp, symbol, "SHORT", -0.55, 0.54, price, atr_v, 1.2, 2.0,
                         ["BEARISH_DELTA_DIVERGENCE"], {"delta_divergence": tf["delta_divergence"]}, prov))
    else:
        out.append(_abstain(sp, symbol, "NO_DELTA_DIVERGENCE", prov))

    # 9. Regime-Conditional Meta
    sp = STRATEGY_SPECS["regime_conditional"]
    if reg_name == "TREND_UP" and (r10 or 0) > 0:
        out.append(_emit(sp, symbol, "LONG", 0.65, 0.58, price, atr_v, 1.2, 2.2,
                         ["REGIME_TREND_UP_FOLLOW"], {"regime": reg_name}, prov))
    elif reg_name == "TREND_DOWN" and (r10 or 0) < 0:
        out.append(_emit(sp, symbol, "SHORT", -0.65, 0.58, price, atr_v, 1.2, 2.2,
                         ["REGIME_TREND_DOWN_FOLLOW"], {"regime": reg_name}, prov))
    elif reg_name in ("RANGE", "LOW_VOL") and z20_px is not None and abs(z20_px) >= 1.8:
        side = "LONG" if z20_px < 0 else "SHORT"
        out.append(_emit(sp, symbol, side, 0.55 if side == "LONG" else -0.55, 0.55, price, atr_v, 1.2, 2.0,
                         [f"REGIME_{reg_name}_MR_{side}"], {"regime": reg_name, "zscore_20": round(z20_px, 3)}, prov))
    else:
        out.append(_abstain(sp, symbol, f"REGIME_NO_SETUP_{reg_name}", prov))

    # 10. Cross-Sectional Relative Strength
    sp = STRATEGY_SPECS["cross_sectional_rs"]
    peers = ctx.get("peer_returns")
    if not isinstance(peers, dict) or len(peers) < 4 or symbol not in peers:
        out.append(_abstain(sp, symbol, "INSUFFICIENT_PEER_UNIVERSE", prov, insufficient=True))
    else:
        vals = sorted(float(v) for v in peers.values() if v is not None and math.isfinite(float(v)))
        if len(vals) < 4 or (vals[-1] - vals[0]) < 0.015:
            out.append(_abstain(sp, symbol, "INSUFFICIENT_DISPERSION", prov))
        else:
            my_r = float(peers[symbol])
            q75 = vals[int(0.75 * (len(vals) - 1))]
            q25 = vals[int(0.25 * (len(vals) - 1))]
            if my_r >= q75 and my_r > 0:
                out.append(_emit(sp, symbol, "LONG", 0.55, 0.54, price, atr_v, 1.5, 2.5,
                                 ["XS_TOP_QUARTILE_LONG"], {"ret": round(my_r, 4), "q75": round(q75, 4)}, prov))
            elif my_r <= q25 and my_r < 0:
                out.append(_emit(sp, symbol, "SHORT", -0.55, 0.54, price, atr_v, 1.5, 2.5,
                                 ["XS_BOTTOM_QUARTILE_SHORT"], {"ret": round(my_r, 4), "q25": round(q25, 4)}, prov))
            else:
                out.append(_abstain(sp, symbol, "XS_MIDDLE_QUARTILE", prov))

    return out
