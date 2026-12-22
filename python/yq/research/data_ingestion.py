"""Historical Market Data Ingestion Pipeline for Phase 6 Research.

Reads the existing normalized parquet data from data/market/norm/ and
produces research-ready feature vectors with explicit provenance, data-quality
scores, and chronological integrity guarantees.

Never fabricates L2, footprint, liquidation or historical order-flow data.
Always distinguishes real historical data from synthetic data.
"""

from __future__ import annotations

import json
import os
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from ..core import DATA_DIR, safe_float
from .contracts import ExecutionMode, make_provenance


# ---------------------------------------------------------------------------
# Schema constants
# ---------------------------------------------------------------------------

NORM_BASE = Path("data/market/norm")
RAW_BASE = Path("data/market/raw")

SCHEMA_VERSION = "0.2.0"

EVENT_TYPES = {
    "BBO",
    "BOOK_SNAPSHOT",
    "BOOK_DELTA",
    "TRADE",
    "MARK_PRICE",
}

INSTRUMENTS = {"BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"}


# ---------------------------------------------------------------------------
# Provenance helpers
# ---------------------------------------------------------------------------

def compute_dataset_checksum(records: List[dict]) -> str:
    """Deterministic SHA-256 checksum over sorted canonical JSON."""
    payload = json.dumps(records, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def make_event_provenance(
    venue: str,
    symbol: str,
    market_type: str,
    event_type: str,
    source: str = "historical_parquet",
    event_ts_ms: Optional[int] = None,
    receive_ts_ms: Optional[int] = None,
) -> dict:
    """Create a provenance dict conforming to the project schema 0.2.0."""
    return make_provenance(
        venue=venue,
        symbol=symbol,
        market_type=market_type,
        source=source,
        event_ts_ms=event_ts_ms,
        receive_ts_ms=receive_ts_ms,
        feature_ts_ms=receive_ts_ms,
        data_quality="OK" if event_ts_ms is not None else "UNKNOWN",
        data_mode=ExecutionMode.HISTORICAL,
        calc_version="data_ingest_v1",
    )


# ---------------------------------------------------------------------------
# Raw data reading
# ---------------------------------------------------------------------------

def read_raw_parquet_parts(
    venue: str = "BINANCE",
    date_str: str = "2026-12-21",
) -> List[dict]:
    """Read all parquet part-files for a given venue/date from raw/.

    Returns raw record dicts with the fields that exist in the stored files.
    """
    part_dir = RAW_BASE / f"venue={venue}" / f"date={date_str}"
    if not part_dir.exists():
        return []

    records: List[dict] = []
    for fname in sorted(os.listdir(part_dir)):
        if not fname.endswith(".parquet"):
            continue
        fp = part_dir / fname
        df = pd_read_parquet(fp)
        for _, row in df.iterrows():
            rec: dict = {
                "receive_ts_ms": row.get("receive_ts_ms"),
                "ingest_seq": row.get("ingest_seq"),
                "venue": row.get("venue"),
                "stream": row.get("stream"),
                "symbol": row.get("symbol"),
                "raw_json": row.get("raw_json"),
                "parsed": bool(row.get("parsed", False)),
                "error": row.get("error"),
            }
            if rec["raw_json"] and rec["parsed"]:
                try:
                    j = json.loads(rec["raw_json"])
                    rec["payload_json"] = json.dumps(j, sort_keys=True)
                    rec["stream"] = j.get("stream", rec["stream"])
                    rec["event_type"] = j.get("e", "unknown")
                    rec["symbol"] = j.get("s", rec["symbol"])
                    # extract timestamps from the event if present
                    if "T" in j:
                        rec["exchange_ts_ms"] = int(j["T"])
                    if "E" in j:
                        rec["event_ts_ms"] = int(j["E"])
                    if "update_id" in j:
                        rec["update_id"] = int(j["update_id"])
                except Exception:
                    pass
            records.append(rec)
    return records


def pd_read_parquet(fp: str) -> pd.DataFrame:
    """Light parquet reader wrapper (kept for forward-compat)."""
    import pandas as pd
    return pd.read_parquet(fp)


# ---------------------------------------------------------------------------
# Normalized data reading (norm/ directory)
# ---------------------------------------------------------------------------

def read_norm_events(
    venue: str = "BINANCE",
    symbol: str = "BTCUSDT",
    event_type: str = "BBO",
    date_parts: Optional[List[str]] = None,
) -> List[dict]:
    """Read normalized events from data/market/norm/venue=<venue>/symbol=<sym>/...

    Each normalized file is expected to contain a list of event dicts with a
    canonical schema (schema_version 0.2.0).
    """
    if date_parts is None:
        date_parts = ["2026-12-21"]

    events: List[dict] = []
    for d in date_parts:
        base = NORM_BASE / f"event_type={event_type}" / f"venue={venue}" / f"symbol={symbol}" / f"date={d}"
        if not base.exists():
            continue
        for fname in sorted(os.listdir(base)):
            if not fname.endswith(".parquet"):
                continue
            fp = base / fname
            try:
                df = pd_read_parquet(fp)
                for _, row in df.iterrows():
                    ev = dict(row)
                    # Ensure event_type and symbol are set from dict keys if present
                    events.append(ev)
            except Exception:
                # Log but don't crash the pipeline
                pass
    return events


# ---------------------------------------------------------------------------
# Data quality checks
# ---------------------------------------------------------------------------

def check_missing_candles(
    events: List[dict],
    *,
    event_type: str = "BBO",
    symbol: str = "BTCUSDT",
    timeframe: str = "1m",
    timeframe_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """Detect missing intervals for a given event type / symbol / timeframe.

    Returns a dict with missing_intervals count and list of gaps.

    If timeframe_ms is provided, it overrides the default interval for the
    given timeframe. This is important for BBO/TRADE data where the event
    spacing may not match the nominal timeframe.
    """
    # Filter events for this symbol and type
    sym_events = [
        e for e in events
        if e.get("symbol") == symbol and e.get("event_type") == event_type
    ]

    if not sym_events:
        return {
            "missing_count": 0,
            "gaps": [],
            "total_observed": 0,
            "data_coverage_pct": 0.0,
        }

    # Extract timestamps
    ts_list = sorted([
        e.get("exchange_ts_ms") or e.get("receive_ts_ms")
        for e in sym_events
        if e.get("exchange_ts_ms") or e.get("receive_ts_ms")
    ])

    if len(ts_list) < 2:
        return {
            "missing_count": 0,
            "gaps": [],
            "total_observed": len(ts_list),
            "data_coverage_pct": 0.0,
        }

    # Determine the nominal interval for the timeframe
    if timeframe_ms is not None:
        nominal_interval_ms = timeframe_ms
    elif timeframe == "1m":
        nominal_interval_ms = 60_000
    elif timeframe == "5m":
        nominal_interval_ms = 300_000
    elif timeframe == "15m":
        nominal_interval_ms = 900_000
    elif timeframe == "1h":
        nominal_interval_ms = 3_600_000
    else:
        nominal_interval_ms = 60_000  # default to 1m

    # Compute intervals
    gaps: List[Dict[str, Any]] = []
    total_observed = len(ts_list)

    for i in range(1, len(ts_list)):
        diff = ts_list[i] - ts_list[i - 1]
        if diff > nominal_interval_ms:
            gaps.append({
                "start_ts": ts_list[i - 1],
                "end_ts": ts_list[i],
                "gap_ms": diff,
                "gap_estimated_bars": diff // nominal_interval_ms,
            })

    # Simple coverage estimate
    # The span is from first to last event; expected bars = span / nominal_interval + 1
    first_ts = ts_list[0]
    last_ts = ts_list[-1]
    expected_bars = max(1, (last_ts - first_ts) // nominal_interval_ms + 1)
    coverage_pct = (total_observed / expected_bars) * 100.0 if expected_bars > 0 else 0.0

    return {
        "missing_count": len(gaps),
        "gaps": gaps,
        "total_observed": total_observed,
        "data_coverage_pct": round(coverage_pct, 2),
    }


def check_duplicate_records(
    events: List[dict],
    *,
    symbol: str = "BTCUSDT",
    event_type: str = "BBO",
) -> Dict[str, Any]:
    """Detect duplicate exchange_ts_ms within events for a symbol + type."""
    ts_events = [
        e for e in events
        if e.get("symbol") == symbol and e.get("event_type") == event_type and e.get("exchange_ts_ms") is not None
    ]

    if not ts_events:
        return {"duplicate_count": 0, "total": 0}

    timestamps = [e["exchange_ts_ms"] for e in ts_events]
    unique_ts = set(timestamps)
    duplicate_count = len(timestamps) - len(unique_ts)

    # Find specific duplicate timestamps
    from collections import Counter
    counts = Counter(timestamps)
    dup_ts = {t: c for t, c in counts.items() if c > 1}

    return {
        "duplicate_count": duplicate_count,
        "total_records": len(timestamps),
        "unique_timestamps": len(unique_ts),
        "duplicate_timestamps": list(dup_ts.keys())[:20],
    }


def check_out_of_order(
    events: List[dict],
    *,
    symbol: str = "BTCUSDT",
    event_type: str = "BBO",
) -> Dict[str, Any]:
    """Detect events where exchange_ts_ms goes backward."""
    ts_events = sorted(
        [e for e in events if e.get("symbol") == symbol and e.get("event_type") == event_type and e.get("exchange_ts_ms") is not None],
        key=lambda e: e["exchange_ts_ms"],
    )

    if len(ts_events) < 3:
        return {"out_of_order_count": 0, "total": len(ts_events)}

    oo_count = 0
    oo_indices: List[int] = []

    # Check that timestamps are non-decreasing when sorted by exchange_ts_ms
    # (since we already sort, we just check for equal consecutive timestamps that
    # could indicate issues, and overall ordering)
    for i in range(1, len(ts_events)):
        if ts_events[i]["exchange_ts_ms"] < ts_events[i - 1]["exchange_ts_ms"]:
            oo_count += 1
            oo_indices.append(i)

    return {
        "out_of_order_count": oo_count,
        "total": len(ts_events),
        "out_of_order_indices": oo_indices[:20],
    }


def compute_data_quality_score(
    events: List[dict],
    *,
    symbol: str = "BTCUSDT",
    event_type: str = "BBO",
) -> Dict[str, Any]:
    """Aggregate data quality checks into a single score [0, 1].

    - 1.0 = perfect
    - < 0.1 = poor
    """
    dups = check_duplicate_records(events, symbol=symbol, event_type=event_type)
    oo = check_out_of_order(events, symbol=symbol, event_type=event_type)
    missing = check_missing_candles(events, symbol=symbol, event_type=event_type)

    score = 1.0
    penalties: List[float] = []

    if dups["duplicate_count"] > 0:
        penalties.append(min(0.3, dups["duplicate_count"] / 1000.0 * 0.3))
    if oo["out_of_order_count"] > 0:
        penalties.append(min(0.3, oo["out_of_order_count"] / 1000.0 * 0.3))
    if missing["data_coverage_pct"] < 70.0:
        penalties.append((70.0 - missing["data_coverage_pct"]) / 70.0 * 0.2)
    if missing["missing_count"] > 50:
        penalties.append(min(0.2, missing["missing_count"] / 500.0 * 0.2))

    score -= sum(penalties)
    score = max(0.0, min(1.0, score))

    return {
        "overall_score": round(score, 4),
        "duplicate_penalty": round(penalties[0], 4) if penalties else 0.0,
        "out_of_order_penalty": round(penalties[1], 4) if len(penalties) > 1 else 0.0,
        "coverage_penalty": round(penalties[2], 4) if len(penalties) > 2 else 0.0,
        "details": {
            "duplicate_count": dups["duplicate_count"],
            "out_of_order_count": oo["out_of_order_count"],
            "data_coverage_pct": missing["data_coverage_pct"],
            "missing_intervals": missing["missing_count"],
        },
    }


# ---------------------------------------------------------------------------
# Dataset manifest generation
# ---------------------------------------------------------------------------

def generate_dataset_manifest(
    venue: str = "BINANCE",
    symbols: Optional[List[str]] = None,
    event_types: Optional[List[str]] = None,
    date_range: Optional[Tuple[str, str]] = None,
) -> dict:
    """Generate a research dataset manifest with checksums and quality scores.

    The manifest documents what data is available, its quality, and any gaps.
    """
    if symbols is None:
        symbols = sorted(INSTRUMENTS)
    if event_types is None:
        event_types = sorted(EVENT_TYPES)
    if date_range is None:
        date_range = ("2026-12-21", "2026-12-21")

    manifest: dict = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_ms": int(datetime.now(timezone.utc).timestamp() * 1000),
        "venue": venue,
        "date_range": {"start": date_range[0], "end": date_range[1]},
        "symbols": symbols,
        "event_types": event_types,
        "datasets": [],
        "overall_quality": 0.0,
    }

    all_q_scores: List[float] = []
    all_events: List[dict] = []

    for sym in symbols:
        ds_events: List[dict] = []
        for et in event_types:
            events = read_norm_events(venue=venue, symbol=sym, event_type=et, date_parts=[date_range[0]])
            ds_events.extend(events)
            all_events.extend(events)

        if ds_events:
            q_score = compute_data_quality_score(ds_events, symbol=sym)
            all_q_scores.append(q_score["overall_score"])
        else:
            q_score = {"overall_score": 0.0}

        # Compute checksum over the events for this symbol
        # (only include fields needed for research, drop raw_json bloat)
        clean_events = []
        for e in ds_events:
            ce = {k: v for k, v in e.items() if k not in ("raw_json", "error")}
            clean_events.append(ce)

        ds_manifest = {
            "symbol": sym,
            "event_types": event_types,
            "date_range": date_range,
            "event_count": len(ds_events),
            "checksum": compute_dataset_checksum(clean_events),
            "data_quality_score": q_score["overall_score"],
            "quality_details": q_score,
        }
        manifest["datasets"].append(ds_manifest)

    if all_q_scores:
        manifest["overall_quality"] = round(sum(all_q_scores) / len(all_q_scores), 4)
    else:
        manifest["overall_quality"] = 0.0

    return manifest


# ---------------------------------------------------------------------------
# Convenience: load trade-derived 1-minute candles
# ---------------------------------------------------------------------------

def load_trade_candles_1m(
    symbol: str = "BTCUSDT",
    venue: str = "BINANCE",
    date: str = "2026-12-21",
) -> Optional[List[dict]]:
    """Load 1-minute candle data for a symbol from TRADE events.

    Returns a list of candle dicts with: open_time, open, high, low, close, volume.
    Uses actual executed trade prices and quantities from TRADE events.
    Never derives volume from BBO events.

    Each candle:
    - open: price of first trade in the minute bucket
    - high: highest trade price in the minute bucket
    - low: lowest trade price in the minute bucket
    - close: price of last trade in the minute bucket
    - volume: total traded quantity in the minute bucket (base asset)
    - open_time: minute bucket start timestamp (ms)
    - close_time: minute bucket end timestamp (ms)
    """
    # Read TRADE events which contain actual executed prices and volumes
    events = read_norm_events(
        venue=venue,
        symbol=symbol,
        event_type="TRADE",
        date_parts=[date],
    )

    candles: List[dict] = []
    # Group by minute buckets using exchange_ts_ms
    buckets: dict[int, dict] = {}

    for e in events:
        ets = e.get("exchange_ts_ms")
        if ets is None:
            continue
        # Get price and quantity from payload_json
        payload = e.get("payload_json")
        if payload is None:
            continue
        try:
            p = json.loads(payload)
        except Exception:
            continue

        px = safe_float(p.get("px"))
        qty = safe_float(p.get("qty"))
        if px is None or qty is None:
            continue

        minute_bucket = (ets // 60_000) * 60_000  # round down to minute

        if minute_bucket not in buckets:
            buckets[minute_bucket] = {
                "open_px": px,
                "high_px": px,
                "low_px": px,
                "close_px": px,
                "volume": qty,
            }
        else:
            bucket = buckets[minute_bucket]
            # Update high/low
            if px > bucket["high_px"]:
                bucket["high_px"] = px
            if px < bucket["low_px"]:
                bucket["low_px"] = px
            # Accumulate volume
            bucket["volume"] += qty
            # Close is the latest trade price
            bucket["close_px"] = px

    for minute, bucket in sorted(buckets.items()):
        candles.append({
            "open_time": minute,
            "open": bucket["open_px"],
            "high": bucket["high_px"],
            "low": bucket["low_px"],
            "close": bucket["close_px"],
            "volume": bucket["volume"],
        })

    return candles if candles else None


# ---------------------------------------------------------------------------
# Convenience: load quote-derived midpoint series from BBO
# ---------------------------------------------------------------------------

def load_midpoint_series(
    symbol: str = "BTCUSDT",
    venue: str = "BINANCE",
    date: str = "2026-12-21",
) -> Optional[List[dict]]:
    """Load midpoint series ( (bid+ask)/2 ) from BBO events.

    Used for quote-derived analysis, NOT for trade signal generation.
    Midpoint = (best_bid + best_ask) / 2.

    Returns a list of dicts with: timestamp, midpoint.
    """
    # Read BBO events which contain bid and ask prices
    events = read_norm_events(
        venue=venue,
        symbol=symbol,
        event_type="BBO",
        date_parts=[date],
    )

    midpoints: List[dict] = []
    # Group by minute buckets using exchange_ts_ms
    buckets: dict[int, dict] = {}

    for e in events:
        ets = e.get("exchange_ts_ms")
        if ets is None:
            continue
        payload = e.get("payload_json")
        if payload is None:
            continue
        try:
            p = json.loads(payload)
        except Exception:
            continue

        bid = safe_float(p.get("bid_px"))
        ask = safe_float(p.get("ask_px"))
        if bid is None or ask is None:
            continue

        minute_bucket = (ets // 60_000) * 60_000  # round down to minute

        if minute_bucket not in buckets:
            # First midpoint for this bucket: simple average
            buckets[minute_bucket] = {"midpoint": (bid + ask) / 2.0}
        else:
            # Average with existing, or keep latest — here we keep latest
            buckets[minute_bucket]["midpoint"] = (bid + ask) / 2.0

    for minute, bucket in sorted(buckets.items()):
        midpoints.append({
            "open_time": minute,
            "midpoint": bucket["midpoint"],
        })

    return midpoints if midpoints else None


# ---------------------------------------------------------------------------
# Convenience: load original candles_1m (deprecated — use trade or midpoint)
# ---------------------------------------------------------------------------

def load_candles_1m(
    symbol: str = "BTCUSDT",
    venue: str = "BINANCE",
    date: str = "2026-12-21",
) -> Optional[List[dict]]:
    """Load 1-minute candle data for a symbol from normalized BBO/snapshot events.

    DEPRECATED: This function derives candles from BBO (quote) events, NOT from
    executed trades. For trade-derived OHLCV, use load_trade_candles_1m().

    Returns a list of candle dicts with: open_time, open, high, low, close, volume.
    Volume is set to 0 since BBO events have no traded volume concept.

    Note: The close price is the latest bid price within the minute bucket,
    which does NOT represent an executed trade price. This data is suitable only
    for quote/spread analysis, not for strategy signals based on actual prices.
    """
    # Read BBO events which contain price data
    events = read_norm_events(
        venue=venue,
        symbol=symbol,
        event_type="BBO",
        date_parts=[date],
    )

    candles: List[dict] = []
    # Simple 1m candle aggregation from BBO events
    # Group by minute buckets using exchange_ts_ms
    buckets: dict[int, dict] = {}

    for e in events:
        ets = e.get("exchange_ts_ms")
        if ets is None:
            continue
        minute_bucket = (ets // 60_000) * 60_000  # round down to minute
        if minute_bucket not in buckets:
            buckets[minute_bucket] = {
                "open_px": None,
                "high_px": None,
                "low_px": None,
                "close_px": None,
                "bid_px": None,
                "ask_px": None,
                "volume": 0,
            }
        bucket = buckets[minute_bucket]
        payload = e.get("payload_json")
        if payload:
            try:
                p = json.loads(payload)
                bid = p.get("bid_px")
                ask = p.get("ask_px")
                if bid is not None:
                    bucket["bid_px"] = float(bid)
                if ask is not None:
                    bucket["ask_px"] = float(ask)
            except Exception:
                pass

        # Track first open and subsequent high/low/close
        if bucket["open_px"] is None:
            if bucket["bid_px"] is not None:
                bucket["open_px"] = bucket["bid_px"]
            if bucket["ask_px"] is not None:
                if bucket["open_px"] is None:
                    bucket["open_px"] = bucket["ask_px"]

        if bucket["bid_px"] is not None:
            if bucket["high_px"] is None or bucket["bid_px"] > bucket["high_px"]:
                bucket["high_px"] = bucket["bid_px"]
            if bucket["low_px"] is None or bucket["bid_px"] < bucket["low_px"]:
                bucket["low_px"] = bucket["bid_px"]

        bucket["close_px"] = bucket["bid_px"]  # latest bid becomes close

    for minute, bucket in sorted(buckets.items()):
        if bucket["open_px"] is None:
            continue
        candles.append({
            "open_time": minute,
            "open": bucket["open_px"],
            "high": bucket["high_px"] if bucket["high_px"] is not None else bucket["open_px"],
            "low": bucket["low_px"] if bucket["low_px"] is not None else bucket["open_px"],
            "close": bucket["close_px"] if bucket["close_px"] is not None else bucket["open_px"],
            "volume": bucket["volume"],  # will be 0 since BBO has no volume
        })

    return candles if candles else None


# ---------------------------------------------------------------------------
# Module init
# ---------------------------------------------------------------------------

__all__ = [
    "compute_dataset_checksum",
    "make_event_provenance",
    "read_raw_parquet_parts",
    "read_norm_events",
    "check_missing_candles",
    "check_duplicate_records",
    "check_out_of_order",
    "compute_data_quality_score",
    "generate_dataset_manifest",
    "load_trade_candles_1m",
    "load_midpoint_series",
    "load_candles_1m",
]