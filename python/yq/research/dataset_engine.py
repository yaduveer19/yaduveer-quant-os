"""Phase 14.3 — Historical Dataset Engine for quantitative validation.

Loads and normalizes datasets from existing storage without merging different
sources as if they were one feed:
  - Binance historical klines (Parquet under data/historical)
  - Binance historical funding (Parquet under data/historical)
  - Existing normalized raw market store inventory (data/market/norm)
  - Order Flow MCP captured events (JSON/JSONL, historical capture only)

Every dataset keeps symbol, venue, market type, event/receive timestamps,
source, event type, data mode, data quality, feature version and dataset
version. Integrity checks cover duplicates, missing intervals/candles,
out-of-order events, timestamp consistency, staleness, source conflicts,
coverage and deterministic checksums.

Also builds point-in-time order-flow feature snapshots using the Phase 14.2
fusion engine. Future events/candles are never used at an evaluation time.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

import pyarrow.parquet as pq

DATASET_ENGINE_VERSION = "dataset_engine_v1"
DATASET_SCHEMA_VERSION = "phase14_3_dataset_v1"
POINT_IN_TIME_VERSION = "orderflow_pit_v1"

from ..paths import REPO_ROOT as ROOT, HISTORICAL_ROOT, MARKET_STORE_ROOT, REPORTS_ROOT
MCP_CAPTURE_DEFAULT = REPORTS_ROOT / "phase14_2" / "CAPTURED_MCP_EVENTS.json"

INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000,
    "6h": 21_600_000, "12h": 43_200_000, "1d": 86_400_000,
}


# --------------------------------------------------------------------- helpers
def _canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def sha256_obj(obj: Any) -> str:
    return hashlib.sha256(_canon(obj).encode("utf-8")).hexdigest()


def ts_to_ms(v: Any) -> int | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        x = float(v)
        if not math.isfinite(x):
            return None
        # seconds -> ms when the value is too small to be ms
        return int(x if abs(x) >= 1e11 else x * 1000.0)
    if isinstance(v, datetime):
        if v.tzinfo is None:
            v = v.replace(tzinfo=timezone.utc)
        return int(v.timestamp() * 1000.0)
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        try:
            # Numeric strings are epoch values, not ISO dates.
            return ts_to_ms(float(s))
        except ValueError:
            pass
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp() * 1000.0)
        except ValueError:
            try:
                return ts_to_ms(float(s))
            except ValueError:
                return None
    return None


def _f(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _dataset_id(kind: str, symbol: str, extra: str = "") -> str:
    base = f"{kind}:{symbol.upper()}"
    return f"{base}:{extra}" if extra else base


def events_checksum(events: Sequence[dict]) -> str:
    """Deterministic checksum over event identity and content (order-independent)."""
    rows = []
    for e in events:
        rows.append({
            "event_id": e.get("event_id"),
            "event_type": e.get("event_type"),
            "symbol": e.get("symbol"),
            "exchange_ts_ms": e.get("exchange_ts_ms"),
            "receive_ts_ms": e.get("receive_ts_ms"),
            "payload_sha": sha256_obj(e.get("payload") or {}),
        })
    rows.sort(key=lambda r: (str(r["exchange_ts_ms"]), str(r["event_type"]), str(r["event_id"])))
    return sha256_obj(rows)


def rows_checksum(rows: Sequence[dict], key: str = "event_ts_ms") -> str:
    ordered = sorted((dict(r) for r in rows), key=lambda r: (r.get(key) or 0, _canon(r)))
    return sha256_obj(ordered)


# ------------------------------------------------------------------ loaders
def load_klines(symbol: str, interval: str = "1h", *, root: Path | None = None) -> dict[str, Any]:
    """Load Binance historical klines from the existing Parquet layout."""
    base = Path(root or HISTORICAL_ROOT)
    sym = symbol.upper()
    files = sorted((base / "klines" / sym / interval).glob("*.parquet"))
    records: list[dict[str, Any]] = []
    sources: set[str] = set()
    for fp in files:
        table = pq.read_table(fp)
        for row in table.to_pylist():
            ot = ts_to_ms(row.get("open_time"))
            ct = ts_to_ms(row.get("close_time"))
            src = str(row.get("source") or "binance_historical_klines")
            sources.add(src)
            records.append({
                "event_type": "KLINE",
                "symbol": sym,
                "venue": "BINANCE",
                "market_type": "PERP_USDT",
                "interval": interval,
                "open_time": ot,
                "close_time": ct,
                "event_ts_ms": ot,
                "receive_ts_ms": ct,
                "open": _f(row.get("open")),
                "high": _f(row.get("high")),
                "low": _f(row.get("low")),
                "close": _f(row.get("close")),
                "volume": _f(row.get("volume")),
                "quote_volume": _f(row.get("quote_volume")),
                "trades": int(row["trades"]) if row.get("trades") is not None else None,
                "taker_buy_base": _f(row.get("taker_buy_base")),
                "source": src,
                "data_mode": "HISTORICAL",
                "data_quality": "OK",
                "dataset_version": DATASET_SCHEMA_VERSION,
            })
    records.sort(key=lambda r: (r.get("open_time") or 0))
    return {
        "dataset_id": _dataset_id("klines", sym, interval),
        "kind": "klines",
        "symbol": sym,
        "venue": "BINANCE",
        "market_type": "PERP_USDT",
        "interval": interval,
        "source": ",".join(sorted(sources)) if sources else "binance_historical_klines",
        "source_count": len(sources),
        "data_mode": "HISTORICAL",
        "data_quality": "OK" if records else "UNAVAILABLE",
        "dataset_version": DATASET_SCHEMA_VERSION,
        "feature_version": None,
        "files": [str(p.relative_to(ROOT)).replace("\\", "/") for p in files],
        "rows": len(records),
        "records": records,
        "checksum": rows_checksum(records, "open_time"),
        "start_ms": records[0]["open_time"] if records else None,
        "end_ms": records[-1]["close_time"] if records else None,
    }


def load_funding(symbol: str, *, root: Path | None = None) -> dict[str, Any]:
    """Load Binance historical funding rows from Parquet."""
    base = Path(root or HISTORICAL_ROOT)
    sym = symbol.upper()
    files = sorted((base / "funding" / sym).glob("*.parquet"))
    records: list[dict[str, Any]] = []
    sources: set[str] = set()
    for fp in files:
        for row in pq.read_table(fp).to_pylist():
            ts = ts_to_ms(row.get("fundingTime"))
            src = str(row.get("source") or "binance_funding")
            sources.add(src)
            records.append({
                "event_type": "FUNDING",
                "symbol": sym,
                "venue": "BINANCE",
                "market_type": "PERP_USDT",
                "event_ts_ms": ts,
                "receive_ts_ms": ts,
                "funding_rate": _f(row.get("fundingRate")),
                "mark_price": _f(row.get("markPrice")),
                "rate_type": row.get("rateType"),
                "source": src,
                "data_mode": "HISTORICAL",
                "data_quality": "OK",
                "dataset_version": DATASET_SCHEMA_VERSION,
            })
    records.sort(key=lambda r: (r.get("event_ts_ms") or 0))
    return {
        "dataset_id": _dataset_id("funding", sym, "8h"),
        "kind": "funding",
        "symbol": sym,
        "venue": "BINANCE",
        "market_type": "PERP_USDT",
        "interval": "8h",
        "source": ",".join(sorted(sources)) if sources else "binance_funding",
        "source_count": len(sources),
        "data_mode": "HISTORICAL",
        "data_quality": "OK" if records else "UNAVAILABLE",
        "dataset_version": DATASET_SCHEMA_VERSION,
        "feature_version": None,
        "files": [str(p.relative_to(ROOT)).replace("\\", "/") for p in files],
        "rows": len(records),
        "records": records,
        "checksum": rows_checksum(records, "event_ts_ms"),
        "start_ms": records[0]["event_ts_ms"] if records else None,
        "end_ms": records[-1]["event_ts_ms"] if records else None,
    }


def normalize_mcp_event(ev: dict[str, Any]) -> dict[str, Any]:
    """Keep captured MCP event fields; mark captured data as HISTORICAL."""
    ets = ts_to_ms(ev.get("exchange_ts_ms"))
    rts = ts_to_ms(ev.get("receive_ts_ms"))
    qs = ev.get("quality_status")
    flags = ev.get("quality_flags")
    if isinstance(flags, str):
        flags = [x for x in flags.split(",") if x]
    dq = ev.get("data_quality")
    if isinstance(dq, dict):
        qs = qs or dq.get("status")
        if not flags:
            flags = dq.get("flags") or []
    payload = ev.get("payload")
    if not isinstance(payload, dict):
        payload = {}
    return {
        **ev,
        "event_type": ev.get("event_type"),
        "symbol": str(ev.get("symbol") or "").upper(),
        "venue": ev.get("venue") or "ORDERFLOW_MCP",
        "market_type": ev.get("market_type") or "PERP_USDT",
        "exchange_ts_ms": ets,
        "receive_ts_ms": rts,
        "source": ev.get("source") or "mcp_orderflow",
        "quality_status": qs,
        "quality_flags": list(flags or []),
        "payload": payload,
        "data_mode": str(ev.get("data_mode") or "HISTORICAL"),
        "dataset_version": DATASET_SCHEMA_VERSION,
    }


def load_mcp_events(paths: Sequence[str | Path] | str | Path | None = None) -> dict[str, Any]:
    """Load captured Order Flow MCP events from JSON/JSONL files (no live mix)."""
    if isinstance(paths, (str, Path)):
        paths = [paths]
    paths = list(paths) if paths else [MCP_CAPTURE_DEFAULT]
    events: list[dict[str, Any]] = []
    files: list[str] = []
    for p in paths:
        raw = str(p)
        fp = Path(raw.replace("\\", "/"))
        if not fp.is_absolute():
            fp = (ROOT / fp).resolve()
        if not fp.exists():
            continue
        files.append(str(fp.relative_to(ROOT)).replace("\\", "/") if fp.is_relative_to(ROOT) else str(fp))
        if fp.suffix.lower() == ".jsonl":
            for line in fp.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    events.append(normalize_mcp_event(json.loads(line)))
        else:
            obj = json.loads(fp.read_text(encoding="utf-8"))
            raw_events = obj.get("events") if isinstance(obj, dict) else obj
            if isinstance(raw_events, list):
                events.extend(normalize_mcp_event(e) for e in raw_events if isinstance(e, dict))
    if not events:
        return {
            "dataset_id": "mcp_orderflow:EMPTY", "kind": "mcp_orderflow", "symbols": [],
            "symbol": "NONE", "venue": "ORDERFLOW_MCP", "market_type": "PERP_USDT",
            "event_types": [], "source": "orderflow_mcp_capture", "source_count": 1,
            "data_mode": "HISTORICAL", "data_quality": "UNAVAILABLE",
            "dataset_version": DATASET_SCHEMA_VERSION, "rows": 0, "events": [],
            "files": [str(Path(str(x).replace("\\", "/"))) for x in paths],
            "checksum": sha256_obj({}), "start_ms": None, "end_ms": None, "last_receive_ts_ms": None,
        }
    events.sort(key=lambda e: (e.get("exchange_ts_ms") or 0, str(e.get("event_type") or ""), str(e.get("event_id") or "")))
    symbols = sorted({e["symbol"] for e in events if e.get("symbol")})
    types = sorted({str(e.get("event_type")) for e in events if e.get("event_type")})
    return {
        "dataset_id": "mcp_orderflow:" + ("+".join(symbols) if symbols else "EMPTY"),
        "kind": "mcp_orderflow",
        "symbols": symbols,
        "symbol": symbols[0] if len(symbols) == 1 else "MULTI",
        "venue": "ORDERFLOW_MCP",
        "market_type": "PERP_USDT",
        "event_types": types,
        "source": "orderflow_mcp_capture",
        "source_count": 1,
        "data_mode": "HISTORICAL",
        "data_quality": "OK" if events else "UNAVAILABLE",
        "dataset_version": DATASET_SCHEMA_VERSION,
        "feature_version": "orderflow_features_v1",
        "files": files,
        "rows": len(events),
        "events": events,
        "checksum": events_checksum(events),
        "start_ms": min((ts for ts in (e.get("exchange_ts_ms") for e in events) if ts is not None), default=None),
        "end_ms": max((ts for ts in (e.get("exchange_ts_ms") for e in events) if ts is not None), default=None),
        "last_receive_ts_ms": max((ts for ts in (e.get("receive_ts_ms") for e in events) if ts is not None), default=None),
    }


def _parquet_partition_info(fp: Path) -> dict[str, Any]:
    """Fast metadata-only info: row count + timestamp min/max from row-group stats."""
    pf = pq.ParquetFile(fp)
    rows = int(pf.metadata.num_rows)
    mn = mx = None
    schema = pf.schema_arrow
    names = list(schema.names)
    target = None
    for col in ("exchange_ts_ms", "receive_ts_ms", "open_time", "fundingTime"):
        if col in names:
            target = names.index(col)
            break
    if target is not None:
        for rg in range(pf.metadata.num_row_groups):
            col_meta = pf.metadata.row_group(rg).column(target)
            st = col_meta.statistics
            if st is not None and st.has_min_max:
                lo, hi = st.min, st.max
                lo_ms, hi_ms = ts_to_ms(lo), ts_to_ms(hi)
                if lo_ms is not None:
                    mn = lo_ms if mn is None else min(mn, lo_ms)
                if hi_ms is not None:
                    mx = hi_ms if mx is None else max(mx, hi_ms)
    return {"rows": rows, "min_ts_ms": mn, "max_ts_ms": mx}


def inventory_market_store(store_root: Path | None = None) -> dict[str, Any]:
    """Inventory existing normalized market-store parquet partitions (metadata only)."""
    root = Path(store_root or MARKET_STORE_ROOT)
    norm = root / "norm"
    datasets: list[dict[str, Any]] = []
    if not norm.exists():
        return {"dataset_version": DATASET_SCHEMA_VERSION, "datasets": [], "total_rows": 0,
                "total_bytes": 0, "note": "normalized market store not found"}
    for et_dir in sorted(norm.glob("event_type=*")):
        et = et_dir.name.split("=", 1)[1]
        group_files: dict[tuple[str, str, str], list[Path]] = {}
        for fp in et_dir.rglob("*.parquet"):
            venue = sym = date = "UNKNOWN"
            for part in fp.parts:
                if part.startswith("venue="):
                    venue = part.split("=", 1)[1]
                elif part.startswith("symbol="):
                    sym = part.split("=", 1)[1]
                elif part.startswith("date="):
                    date = part.split("=", 1)[1]
            group_files.setdefault((venue, sym, date), []).append(fp)
        for (venue, sym, date), files in sorted(group_files.items()):
            rows = 0
            min_ts = max_ts = None
            size = 0
            for fp in sorted(files):
                try:
                    info = _parquet_partition_info(fp)
                    rows += info["rows"]
                    if info["min_ts_ms"] is not None:
                        min_ts = info["min_ts_ms"] if min_ts is None else min(min_ts, info["min_ts_ms"])
                    if info["max_ts_ms"] is not None:
                        max_ts = info["max_ts_ms"] if max_ts is None else max(max_ts, info["max_ts_ms"])
                except Exception:
                    continue
                try:
                    size += fp.stat().st_size
                except OSError:
                    pass
            datasets.append({
                "dataset_id": f"market_store:{et}:{venue}:{sym}:{date}",
                "kind": "normalized_store",
                "event_type": et,
                "symbol": sym,
                "venue": venue,
                "market_type": "PERP_USDT",
                "date": date,
                "source": "yq_market_data_store",
                "source_count": 1,
                "data_mode": "HISTORICAL",
                "data_quality": "OK" if rows > 0 else "UNAVAILABLE",
                "dataset_version": DATASET_SCHEMA_VERSION,
                "feature_version": None,
                "files": len(files),
                "rows": rows,
                "bytes": size,
                "start_ms": min_ts,
                "end_ms": max_ts,
                "checksum_note": "partition inventory only; full row checksum not computed for large store",
            })
    return {
        "dataset_version": DATASET_SCHEMA_VERSION,
        "datasets": datasets,
        "total_rows": sum(d["rows"] for d in datasets),
        "total_bytes": sum(d["bytes"] for d in datasets),
        "note": "metadata-only inventory; different event types/venues stay separate",
    }


# ------------------------------------------------------------------ integrity
def _missing_intervals(times: list[int], interval_ms: int) -> tuple[int, list[list[int]]]:
    if len(times) < 2 or interval_ms <= 0:
        return 0, []
    gaps: list[list[int]] = []
    count = 0
    for a, b in zip(times, times[1:]):
        if b - a > interval_ms:
            missing = int((b - a) // interval_ms) - 1
            if missing > 0:
                count += missing
                if len(gaps) < 10:
                    gaps.append([a, b, missing])
    return count, gaps


def check_dataset_integrity(
    dataset: dict[str, Any],
    *,
    expected_interval_ms: int | None = None,
    reference_now_ms: int | None = None,
    max_age_ms: int = 86_400_000,
) -> dict[str, Any]:
    """Integrity report for one dataset. Never mixes sources silently."""
    kind = dataset.get("kind")
    records = dataset.get("records") or dataset.get("events") or []
    issues: list[str] = []
    timestamps: list[int] = []
    missing_ts = 0
    dup_count = 0
    out_of_order = 0
    ts_inconsistent = 0
    missing_intervals = 0
    gap_samples: list[list[int]] = []
    missing_candles = 0
    source_conflict = False
    symbol_conflict = False

    sources = {str(r.get("source") or dataset.get("source") or "") for r in records}
    if len(sources) > 1:
        source_conflict = True
        issues.append("SOURCE_CONFLICT_MULTIPLE_SOURCES")
    symbols = {str(r.get("symbol") or "").upper() for r in records if r.get("symbol")}
    if len(symbols) > 1 and kind in ("klines", "funding"):
        symbol_conflict = True
        issues.append("SYMBOL_CONFLICT_IN_SINGLE_FEATURE_FEED")

    seen_ids: set[str] = set()
    seen_keys: set[tuple] = set()
    prev_ts: int | None = None
    for r in records:
        ts = r.get("event_ts_ms") if kind in ("funding",) else r.get("exchange_ts_ms")
        if ts is None and "open_time" in r:
            ts = r.get("open_time")
        if ts is None:
            missing_ts += 1
        else:
            ts = int(ts)
            timestamps.append(ts)
            if prev_ts is not None and ts < prev_ts:
                out_of_order += 1
            prev_ts = ts
        # duplicate keys
        if kind == "klines":
            key = ("open_time", r.get("open_time"))
        elif "event_id" in r and r.get("event_id"):
            key = ("event_id", r.get("event_id"))
        else:
            key = ("ts", r.get("event_ts_ms"), r.get("event_type"))
        if key in seen_keys:
            dup_count += 1
        else:
            seen_keys.add(key)
        if kind == "klines":
            o, h, l, c = (_f(r.get(k)) for k in ("open", "high", "low", "close"))
            if None in (o, h, l, c) or not (h >= max(o, c, l) and l <= min(o, c, h)) or (o or 0) <= 0:
                ts_inconsistent += 1
            if r.get("open_time") is not None and r.get("close_time") is not None:
                if int(r["close_time"]) <= int(r["open_time"]):
                    ts_inconsistent += 1
        elif kind in ("funding",):
            if r.get("event_ts_ms") is None:
                missing_ts += 1
        else:
            ets, rts = r.get("exchange_ts_ms"), r.get("receive_ts_ms")
            if ets is not None and rts is not None and int(rts) < int(ets):
                # receive before exchange is a clock anomaly; count as inconsistency
                ts_inconsistent += 1

    interval_ms = expected_interval_ms or INTERVAL_MS.get(str(dataset.get("interval") or ""), 0)
    if kind == "klines" and interval_ms:
        uniq_times = sorted(set(timestamps))
        missing_intervals, gap_samples = _missing_intervals(uniq_times, interval_ms)
        missing_candles = missing_intervals
        if missing_candles:
            issues.append("MISSING_CANDLES")
    elif kind == "mcp_orderflow" and interval_ms:
        uniq_times = sorted(set(timestamps))
        missing_intervals, gap_samples = _missing_intervals(uniq_times, interval_ms)

    stale = False
    age_ms = None
    if reference_now_ms is not None and timestamps:
        age_ms = max(0, int(reference_now_ms) - max(timestamps))
        stale = age_ms > max_age_ms
        if stale:
            issues.append("STALE_DATA")
    if dup_count:
        issues.append("DUPLICATES")
    if out_of_order:
        issues.append("OUT_OF_ORDER_EVENTS")
    if missing_ts:
        issues.append("MISSING_TIMESTAMP")
    if ts_inconsistent:
        issues.append("TIMESTAMP_OR_OHLC_INCONSISTENCY")

    expected_rows = len(records) + missing_candles
    coverage_pct = round(len(records) / expected_rows * 100.0, 2) if expected_rows else 0.0
    if not records:
        status = "UNAVAILABLE"
    elif dup_count or ts_inconsistent or source_conflict or missing_candles or out_of_order:
        status = "DEGRADED"
    elif stale:
        status = "DEGRADED"
    else:
        status = "OK"
    return {
        "dataset_id": dataset.get("dataset_id"),
        "kind": kind,
        "symbol": dataset.get("symbol"),
        "venue": dataset.get("venue"),
        "interval": dataset.get("interval"),
        "data_mode": dataset.get("data_mode"),
        "data_quality": dataset.get("data_quality"),
        "rows": len(records),
        "unique_timestamps": len(set(timestamps)),
        "duplicates": dup_count,
        "missing_timestamps": missing_ts,
        "out_of_order": out_of_order,
        "timestamp_or_ohlc_inconsistent": ts_inconsistent,
        "missing_intervals": missing_intervals,
        "gap_samples": gap_samples,
        "missing_candles": missing_candles,
        "source_count": len(sources),
        "source_conflict": source_conflict,
        "symbol_conflict": symbol_conflict,
        "start_ms": min(timestamps) if timestamps else None,
        "end_ms": max(timestamps) if timestamps else None,
        "age_ms": age_ms,
        "stale": stale,
        "coverage_pct": coverage_pct,
        "issues": sorted(set(issues)),
        "status": status,
        "checksum": dataset.get("checksum"),
        "dataset_version": dataset.get("dataset_version") or DATASET_SCHEMA_VERSION,
        "limit_note": "MCP event rows marked INVALID may have no exchange_ts_ms; they stay in the count but not in timestamps.",
    }


def coverage_report(datasets: Sequence[dict[str, Any]], integrity: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Coverage summary grouped by kind / symbol / interval / event type."""
    by_kind: dict[str, dict[str, Any]] = {}
    for d, q in zip(datasets, integrity):
        k = by_kind.setdefault(str(d.get("kind")), {"datasets": 0, "rows": 0, "symbols": set(),
                                                     "min_start_ms": None, "max_end_ms": None})
        k["datasets"] += 1
        k["rows"] += int(d.get("rows") or 0)
        sym = d.get("symbol")
        if sym and sym != "MULTI" and sym not in k["symbols"]:
            k["symbols"].add(sym)
        for s in d.get("symbols") or []:
            k["symbols"].add(s)
        st, en = q.get("start_ms"), q.get("end_ms")
        if st is not None:
            k["min_start_ms"] = st if k["min_start_ms"] is None else min(k["min_start_ms"], st)
        if en is not None:
            k["max_end_ms"] = en if k["max_end_ms"] is None else max(k["max_end_ms"], en)
    out = {}
    for kind, v in by_kind.items():
        out[kind] = {**v, "symbols": sorted(v["symbols"])}
    return {
        "dataset_version": DATASET_SCHEMA_VERSION,
        "by_kind": out,
        "note": "MCP order-flow coverage is limited to the actual captured sample; no synthetic history is counted here.",
    }


# ------------------------------------------------------ point-in-time datasets
def closed_candles_asof(candles: Sequence[dict[str, Any]], as_of_ms: int) -> list[dict[str, Any]]:
    """Return only candles that closed at or before as_of_ms (point-in-time)."""
    out = []
    for c in candles:
        ct = c.get("close_time")
        if ct is None:
            ct = c.get("open_time")
        if ct is not None and int(ct) <= int(as_of_ms):
            out.append(c)
    return out


def fuse_pit_snapshot(
    symbol: str,
    events: Sequence[dict[str, Any]],
    cutoff_ms: int,
    *,
    candles: Sequence[dict[str, Any]] | None = None,
    strategy_config: dict[str, Any] | None = None,
    quality_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fusion + regime + strategy evaluation using ONLY events at/before cutoff."""
    from .orderflow_features import fuse_orderflow_features
    from .orderflow_strategies import evaluate_research_pipeline

    sym = symbol.upper()
    cutoff = int(cutoff_ms)
    usable: list[dict[str, Any]] = []
    for e in events:
        if str(e.get("symbol") or "").upper() != sym:
            continue
        ets = e.get("exchange_ts_ms")
        if ets is None or int(ets) > cutoff:
            continue
        usable.append(e)
    usable.sort(key=lambda e: (int(e.get("exchange_ts_ms") or 0), str(e.get("event_id") or "")))
    ctx = closed_candles_asof(candles or [], cutoff)
    fused = fuse_orderflow_features(
        sym, usable, now_ms_=cutoff, candles=ctx,
        symbol_events_are_mcp=True, provider_connected=False,
        data_mode="HISTORICAL", config=quality_config,
    )
    res = evaluate_research_pipeline(fused, now_ms=cutoff, config=strategy_config or {})
    feats = fused.get("features") or {}
    sigs = res.get("signals") or []
    cands = [s for s in sigs if s.get("status") == "CANDIDATE"]
    digest = sha256_obj({
        "symbol": sym, "cutoff_ms": cutoff,
        "feature_version": fused.get("feature_version"),
        "features": feats,
        "quality": fused.get("quality"),
        "regime": (res.get("regime") or {}).get("regime"),
    })
    return {
        "symbol": sym,
        "ts_ms": cutoff,
        "events_used": len(usable),
        "feature_version": fused.get("feature_version"),
        "feature_count": len(feats),
        "features": feats,
        "feature_digest": digest,
        "quality": fused.get("quality"),
        "data_mode": fused.get("data_mode"),
        "availability": fused.get("availability"),
        "regime": (res.get("regime") or {}).get("regime"),
        "regime_detail": res.get("regime"),
        "verdict": (res.get("council") or {}).get("verdict"),
        "signals": sigs,
        "candidates": cands,
        "provenance": fused.get("provenance"),
        "receive_ts_ms": max((int(e.get("receive_ts_ms") or 0) for e in usable), default=None),
    }


def build_orderflow_pit_dataset(
    symbol: str,
    events: Sequence[dict[str, Any]],
    *,
    candles: Sequence[dict[str, Any]] | None = None,
    strategy_config: dict[str, Any] | None = None,
    quality_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate point-in-time snapshots at each unique MCP exchange timestamp."""
    sym = symbol.upper()
    sym_events = [e for e in events if str(e.get("symbol") or "").upper() == sym and e.get("exchange_ts_ms") is not None]
    cutoffs = sorted({int(e["exchange_ts_ms"]) for e in sym_events})
    snapshots: list[dict[str, Any]] = []
    for t in cutoffs:
        snap = fuse_pit_snapshot(sym, events, t, candles=candles,
                                 strategy_config=strategy_config, quality_config=quality_config)
        snapshots.append(snap)
    candidate_signals: list[dict[str, Any]] = []
    for snap in snapshots:
        for s in snap["candidates"]:
            candidate_signals.append({
                "strategy_id": s.get("strategy_id"), "symbol": sym, "ts_ms": snap["ts_ms"],
                "side": s.get("direction"), "entry": s.get("entry"), "stop": s.get("stop"),
                "target": s.get("target"), "time_exit_minutes": s.get("time_exit_minutes"),
                "signal_expiry_ms": s.get("signal_expiry_ms"), "confidence": s.get("confidence_score"),
                "reason_codes": s.get("reason_codes"), "expected_net_bps": s.get("expected_net_bps"),
                "data_mode": snap["data_mode"],
            })
    # latest snapshot acts as the final point-in-time feature row inventory
    flat_digest = sha256_obj([{"ts_ms": s["ts_ms"], "digest": s["feature_digest"]} for s in snapshots])
    return {
        "dataset_id": f"orderflow_pit:{sym}",
        "kind": "orderflow_pit",
        "symbol": sym,
        "venue": "ORDERFLOW_MCP",
        "market_type": "PERP_USDT",
        "source": "phase14_2_mcp_events",
        "data_mode": "HISTORICAL",
        "dataset_version": DATASET_SCHEMA_VERSION,
        "feature_version": snapshots[-1].get("feature_version") if snapshots else "orderflow_features_v1",
        "pit_version": POINT_IN_TIME_VERSION,
        "snapshots": snapshots,
        "candidate_signals": candidate_signals,
        "unique_timestamps": cutoffs,
        "start_ms": cutoffs[0] if cutoffs else None,
        "end_ms": cutoffs[-1] if cutoffs else None,
        "checksum": flat_digest,
        "note": ("Point-in-time snapshots use only MCP events with exchange_ts_ms <= cutoff and "
                 "candles closed at/before cutoff. Missing warm-up features are omitted, not zero-filled."),
    }


def build_candle_feature_dataset(
    candles: Sequence[dict[str, Any]],
    symbol: str,
    *,
    warmup: int = 60,
    max_snapshots: int | None = None,
) -> dict[str, Any]:
    """Causal candle feature snapshots (point-in-time at closed bar close_time)."""
    from .features import compute_feature_vector
    snapshots: list[dict[str, Any]] = []
    n = len(candles)
    start = max(1, int(warmup))
    for i in range(start, n):
        fv = compute_feature_vector(candles[: i + 1], symbol=symbol, data_mode="HISTORICAL",
                                    source="binance_historical_klines")
        snapshots.append({
            "ts_ms": int(candles[i].get("close_time") or candles[i].get("open_time")),
            "bars_used": i + 1,
            "as_of_ts_ms": fv.get("as_of_ts_ms"),
            "feature_version": fv.get("feature_version"),
            "feature_digest": sha256_obj(fv.get("features") or {}),
            "ok": fv.get("ok"),
        })
    if max_snapshots is not None and len(snapshots) > max_snapshots:
        step = max(1, len(snapshots) // max_snapshots)
        snapshots = snapshots[::step][:max_snapshots]
    return {
        "dataset_id": f"candle_features:{symbol.upper()}",
        "kind": "candle_features",
        "symbol": symbol.upper(),
        "venue": "BINANCE",
        "data_mode": "HISTORICAL",
        "dataset_version": DATASET_SCHEMA_VERSION,
        "feature_version": snapshots[-1].get("feature_version") if snapshots else None,
        "snapshots": len(snapshots),
        "checksum": sha256_obj([s["feature_digest"] for s in snapshots]),
        "start_ms": snapshots[0]["ts_ms"] if snapshots else None,
        "end_ms": snapshots[-1]["ts_ms"] if snapshots else None,
    }
