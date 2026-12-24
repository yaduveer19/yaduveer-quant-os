"""Phase 14.6 — strictly causal 5m -> 15m / 1h order-flow bar resampler.

Aggregates stored Binance Vision ``aggtrades_5m`` order-flow bars into exact
higher-timeframe bars with zero extra network downloads:

    open, high, low, close, volume, quote_volume, buy_vol, sell_vol, delta,
    cvd, volume_imbalance, vwap, poc_price, vah, val, absorption_score,
    large_trade_delta (+ trade counts and provenance).

Rules:
  - Only bars whose ``open_time`` falls in the target bucket are used.
  - No future bar can change an earlier resampled bucket (causal by construction).
  - No synthetic bars are created. ``source_bars`` records how many 5m bars
    contributed to the bucket, so partial buckets are visible, not hidden.
  - CVD is a running cumulative sum of resampled delta across the series.
  - Value area is deterministic: POC is the POC/close of the highest-volume
    constituent bar; VAH/VAL are volume-weighted 85th/15th percentile prices,
    widened when needed so that VAL <= POC <= VAH.
"""
from __future__ import annotations

from typing import Any, Sequence

RESAMPLER_VERSION = "vision_resampler_v1"
FIVE_MIN_MS = 300_000
SUPPORTED_TIMEFRAMES: dict[str, int] = {"15m": 15, "1h": 60, "4h": 240}


def _num(v: Any, default: float = 0.0) -> float:
    if v is None or isinstance(v, bool):
        return default
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return x if x == x and abs(x) != float("inf") else default


def _weighted_quantile(pairs: Sequence[tuple[float, float]], q: float) -> float:
    """Volume-weighted quantile over (price, weight) pairs."""
    clean = sorted((float(p), float(w)) for p, w in pairs if w > 0)
    if not clean:
        vals = sorted(float(p) for p, _ in pairs)
        if not vals:
            return 0.0
        return vals[min(len(vals) - 1, max(0, int(round(q * (len(vals) - 1)))))]
    total = sum(w for _, w in clean)
    target = total * q
    acc = 0.0
    for price, w in clean:
        acc += w
        if acc >= target:
            return price
    return clean[-1][0]


def resample_orderflow_bars(
    bars_5m: Sequence[dict[str, Any]],
    target_minutes: int,
    *,
    symbol: str | None = None,
    initial_cvd: float = 0.0,
) -> list[dict[str, Any]]:
    """Aggregate 5-minute order-flow bars into ``target_minutes`` bars causally."""
    tm = int(target_minutes)
    if tm < 5 or tm % 5 != 0:
        raise ValueError("target_minutes must be a positive multiple of 5")
    target_ms = tm * 60_000
    ordered = sorted(
        (b for b in bars_5m if b.get("open_time") is not None),
        key=lambda b: int(b["open_time"]),
    )
    if not ordered:
        return []

    buckets: dict[int, list[dict[str, Any]]] = {}
    for b in ordered:
        ot = int(b["open_time"])
        bucket = (ot // target_ms) * target_ms
        buckets.setdefault(bucket, []).append(b)

    out: list[dict[str, Any]] = []
    cvd = float(initial_cvd)
    for bucket in sorted(buckets):
        group = buckets[bucket]
        first, last = group[0], group[-1]
        sym = str(symbol or first.get("symbol") or "").upper()

        open_p = _num(first.get("open"))
        close_p = _num(last.get("close"))
        high_p = max(_num(b.get("high"), open_p) for b in group)
        low_p = min(_num(b.get("low"), open_p) for b in group)

        volumes = [_num(b.get("volume")) for b in group]
        volume = sum(volumes)
        quote_volume = sum(
            _num(b.get("quote_volume"), _num(b.get("close")) * _num(b.get("volume")))
            for b in group
        )
        buy_vol = sum(_num(b.get("buy_vol")) for b in group)
        sell_vol = sum(_num(b.get("sell_vol")) for b in group)
        delta = buy_vol - sell_vol
        cvd += delta
        volume_imbalance = (delta / volume) if volume > 0 else 0.0
        vwap = (quote_volume / volume) if volume > 0 else close_p

        # Value area from constituent bars, weighted by their volume.
        poc_pairs: list[tuple[float, float]] = []
        for b, v in zip(group, volumes):
            price = _num(b.get("poc_price")) or _num(b.get("close")) or _num(b.get("vwap"))
            poc_pairs.append((price, v))
        if any(w > 0 for _, w in poc_pairs):
            # POC = POC price of the highest-volume constituent bar.
            heaviest = max(range(len(group)), key=lambda i: volumes[i])
            hb = group[heaviest]
            poc = _num(hb.get("poc_price")) or _num(hb.get("close")) or _num(hb.get("vwap"))
            q15 = _weighted_quantile(poc_pairs, 0.15)
            q85 = _weighted_quantile(poc_pairs, 0.85)
            val = min(q15, poc)
            vah = max(q85, poc)
        else:
            close_pairs = [(_num(b.get("close")), 1.0) for b in group]
            poc = _weighted_quantile(close_pairs, 0.5)
            val = _weighted_quantile(close_pairs, 0.15)
            vah = _weighted_quantile(close_pairs, 0.85)
            val, vah = min(val, poc), max(vah, poc)

        abs_weights = [(i, _num(b.get("absorption_score"))) for i, b in enumerate(group)]
        if volume > 0:
            absorption = sum(_num(b.get("absorption_score")) * v for b, v in zip(group, volumes)) / volume
        else:
            absorption = sum(v for _, v in abs_weights) / max(1, len(abs_weights))
        footprint_imb = (
            sum(_num(b.get("footprint_imbalance")) * v for b, v in zip(group, volumes)) / volume
            if volume > 0 else 0.0
        )

        out.append({
            "symbol": sym,
            "venue": first.get("venue") or "BINANCE",
            "market_type": first.get("market_type") or "PERP_USDT",
            "interval_minutes": tm,
            "open_time": int(bucket),
            "close_time": int(bucket + target_ms - 1),
            "open": round(open_p, 8),
            "high": round(high_p, 8),
            "low": round(low_p, 8),
            "close": round(close_p, 8),
            "volume": round(volume, 8),
            "quote_volume": round(quote_volume, 4),
            "buy_vol": round(buy_vol, 8),
            "sell_vol": round(sell_vol, 8),
            "delta": round(delta, 8),
            "cvd": round(cvd, 8),
            "volume_imbalance": round(volume_imbalance, 6),
            "trade_count": int(sum(_num(b.get("trade_count")) for b in group)),
            "buy_count": int(sum(_num(b.get("buy_count")) for b in group)),
            "sell_count": int(sum(_num(b.get("sell_count")) for b in group)),
            "vwap": round(vwap, 8),
            "poc_price": round(poc, 8),
            "vah": round(vah, 8),
            "val": round(val, 8),
            "large_trade_delta": round(sum(_num(b.get("large_trade_delta")) for b in group), 8),
            "large_trade_count": int(sum(_num(b.get("large_trade_count")) for b in group)),
            "absorption_score": round(absorption, 6),
            "footprint_imbalance": round(footprint_imb, 6),
            "source_bars": len(group),
            "data_mode": "HISTORICAL_BINANCE_VISION",
            "source": "binance_vision_aggtrades_resampled",
            "resampled_from": "aggtrades_5m",
            "source_interval_minutes": 5,
            "resampler_version": RESAMPLER_VERSION,
        })
    return out


def resample_to_timeframe(
    bars_5m: Sequence[dict[str, Any]],
    timeframe: str,
    *,
    symbol: str | None = None,
) -> list[dict[str, Any]]:
    """Resample 5m bars to a named timeframe ('15m', '1h', '4h')."""
    key = str(timeframe).strip().lower()
    if key not in SUPPORTED_TIMEFRAMES:
        # allow arbitrary e.g. "30m" / "2h"
        if key.endswith("m") and key[:-1].isdigit():
            return resample_orderflow_bars(bars_5m, int(key[:-1]), symbol=symbol)
        if key.endswith("h") and key[:-1].isdigit():
            return resample_orderflow_bars(bars_5m, int(key[:-1]) * 60, symbol=symbol)
        raise ValueError(f"Unsupported timeframe: {timeframe}")
    return resample_orderflow_bars(bars_5m, SUPPORTED_TIMEFRAMES[key], symbol=symbol)
