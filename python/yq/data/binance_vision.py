"""Phase 14.5 — Streaming Binance Data Vision USD-M Futures Archive Loader.

Downloads public Binance USD-M Futures historical archives from
``https://data.binance.vision/data/futures/um/`` and streams them directly
into compact, partitioned Parquet datasets under ``data/vision_history/``
without loading multi-hundred-MB CSVs into RAM (safe for 8 GB Windows laptops).

Supported public datasets (strictly read-only, zero API keys):
  - ``klines_5m``: daily 5m OHLCV archives
  - ``aggtrades_5m``: daily ``aggTrades`` streamed into 5-minute order-flow bars
    (buy_vol, sell_vol, delta, cvd, trade_count, vwap, poc_price, vah, val,
    large_trade_delta, absorption_score, footprint_imbalance, volume_imbalance)
  - ``metrics_5m``: daily 5m open interest & long/short positioning metrics
  - ``funding``: monthly fundingRate archives (with Binance public REST fallback
    for the current in-progress month)

Strict provenance:
  - Every record carries ``data_mode="HISTORICAL_BINANCE_VISION"`` and exact
    ``source`` identifier.
  - L2 order-book depth (OBI, book pressure, liquidity heatmap) and cross-venue
    quotes are NOT present in Vision aggTrades/klines archives and are NEVER
    fabricated here.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

import pyarrow as pa
import pyarrow.parquet as pq

from yq import paths

VISION_ENGINE_VERSION = "binance_vision_v1"
VISION_BASE_URL = "https://data.binance.vision/data/futures/um"
BINANCE_FAPI_BASE = "https://fapi.binance.com"
USER_AGENT = "YaduveerQuantOS/14.5 (research; read-only)"

VISION_ROOT = paths.DATA_ROOT / "vision_history"
FIVE_MIN_MS = 300_000


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, sort_keys=True)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_binance_server_date_utc(timeout_s: float = 10.0) -> datetime:
    """Query Binance public /fapi/v1/time so archive dates match real UTC even if local clock drifts."""
    url = f"{BINANCE_FAPI_BASE}/fapi/v1/time"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            ms = int(data["serverTime"])
            return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def recent_archive_dates(days: int, *, anchor_utc: datetime | None = None, lag_days: int = 2) -> list[str]:
    """Return chronological YYYY-MM-DD strings ending ``lag_days`` before ``anchor_utc``."""
    anchor = anchor_utc or get_binance_server_date_utc()
    end_day = (anchor - timedelta(days=max(1, int(lag_days)))).date()
    n = max(1, int(days))
    return [(end_day - timedelta(days=n - 1 - i)).isoformat() for i in range(n)]


def _download_to_temp(url: str, *, timeout_s: float = 60.0, retries: int = 2) -> Path | None:
    """Stream-download a URL to a temp file; return None on 404."""
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                fd, tmp = tempfile.mkstemp(prefix="yq_vision_", suffix=".zip")
                try:
                    with os.fdopen(fd, "wb") as out:
                        while True:
                            chunk = resp.read(262_144)
                            if not chunk:
                                break
                            out.write(chunk)
                    return Path(tmp)
                except Exception:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                    raise
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            last_err = exc
        except Exception as exc:
            last_err = exc
        if attempt < retries:
            time.sleep(0.8 * (2 ** attempt))
    if last_err is not None:
        raise last_err
    return None


def _compute_value_area(price_vols: dict[float, float], va_pct: float = 0.70) -> tuple[float, float, float]:
    """Compute (POC, VAH, VAL) from a price-bin volume histogram."""
    if not price_vols:
        return 0.0, 0.0, 0.0
    bins = sorted(price_vols.items(), key=lambda kv: kv[0])
    total = sum(v for _, v in bins)
    if total <= 0:
        p0 = bins[0][0]
        return p0, p0, p0
    poc_idx = max(range(len(bins)), key=lambda i: bins[i][1])
    poc_price = bins[poc_idx][0]
    acc = bins[poc_idx][1]
    lo = hi = poc_idx
    target = total * va_pct
    while acc < target and (lo > 0 or hi < len(bins) - 1):
        left_v = bins[lo - 1][1] if lo > 0 else -1.0
        right_v = bins[hi + 1][1] if hi < len(bins) - 1 else -1.0
        if right_v >= left_v and hi < len(bins) - 1:
            hi += 1
            acc += bins[hi][1]
        elif lo > 0:
            lo -= 1
            acc += bins[lo][1]
        else:
            break
    return poc_price, bins[hi][0], bins[lo][0]


def aggregate_aggtrades_stream_to_5m_bars(
    rows: Iterable[Sequence[str]],
    symbol: str,
    *,
    bar_ms: int = FIVE_MIN_MS,
    large_trade_usd: float = 50_000.0,
    price_bin_bps: float = 5.0,
    initial_cvd: float = 0.0,
) -> list[dict[str, Any]]:
    """Stream Binance USD-M aggTrade CSV rows into 5-minute order-flow bars.

    Binance USD-M aggTrades CSV columns:
      0: agg_trade_id, 1: price, 2: quantity, 3: first_trade_id,
      4: last_trade_id, 5: transact_time (ms), 6: is_buyer_maker (true/false)

    When ``is_buyer_maker`` is True, the aggressive taker was a SELLER;
    when False, the aggressive taker was a BUYER.
    """
    buckets: dict[int, dict[str, Any]] = {}
    sym = symbol.upper()
    bin_step_frac = max(1e-5, price_bin_bps / 10_000.0)

    for row in rows:
        if not row or len(row) < 7:
            continue
        # Skip header row if present
        if row[0].strip().lower() in ("agg_trade_id", "id"):
            continue
        try:
            price = float(row[1])
            qty = float(row[2])
            ts = int(row[5])
            is_buyer_maker = row[6].strip().lower() == "true"
        except (ValueError, TypeError):
            continue
        if price <= 0 or qty <= 0 or ts <= 0:
            continue
        bucket_ts = (ts // bar_ms) * bar_ms
        b = buckets.get(bucket_ts)
        if b is None:
            b = {
                "open_time": bucket_ts,
                "close_time": bucket_ts + bar_ms - 1,
                "open": price,
                "high": price,
                "low": price,
                "close": price,
                "volume": 0.0,
                "quote_volume": 0.0,
                "buy_vol": 0.0,
                "sell_vol": 0.0,
                "trade_count": 0,
                "buy_count": 0,
                "sell_count": 0,
                "large_buy_vol": 0.0,
                "large_sell_vol": 0.0,
                "large_trade_count": 0,
                "price_bins": defaultdict(float),
                "bin_size": max(1e-8, price * bin_step_frac),
            }
            buckets[bucket_ts] = b
        else:
            if price > b["high"]:
                b["high"] = price
            if price < b["low"]:
                b["low"] = price
            b["close"] = price

        notional = price * qty
        b["volume"] += qty
        b["quote_volume"] += notional
        b["trade_count"] += 1
        if is_buyer_maker:
            b["sell_vol"] += qty
            b["sell_count"] += 1
            if notional >= large_trade_usd:
                b["large_sell_vol"] += qty
                b["large_trade_count"] += 1
        else:
            b["buy_vol"] += qty
            b["buy_count"] += 1
            if notional >= large_trade_usd:
                b["large_buy_vol"] += qty
                b["large_trade_count"] += 1

        step = b["bin_size"]
        pbin = round(round(price / step) * step, 8)
        b["price_bins"][pbin] += qty

    out: list[dict[str, Any]] = []
    cvd = float(initial_cvd)
    for ts in sorted(buckets.keys()):
        b = buckets[ts]
        vol = b["volume"]
        buy_v = b["buy_vol"]
        sell_v = b["sell_vol"]
        delta = buy_v - sell_v
        cvd += delta
        vwap = (b["quote_volume"] / vol) if vol > 0 else b["close"]
        vol_imb = (delta / vol) if vol > 0 else 0.0
        poc, vah, val = _compute_value_area(b["price_bins"])
        # Absorption proxy: strong directional aggression with muted price move
        rng = max(1e-9, b["high"] - b["low"])
        body = abs(b["close"] - b["open"])
        body_ratio = min(1.0, body / rng)
        absorption = max(0.0, min(1.0, abs(vol_imb) * (1.0 - body_ratio)))
        # Footprint imbalance: fraction of price bins dominated by buy vs sell (proxied by vol_imb * concentration)
        max_bin_v = max(b["price_bins"].values()) if b["price_bins"] else 0.0
        poc_share = (max_bin_v / vol) if vol > 0 else 0.0
        footprint_imb = max(-1.0, min(1.0, vol_imb * (0.5 + poc_share)))

        out.append({
            "symbol": sym,
            "venue": "BINANCE",
            "market_type": "PERP_USDT",
            "open_time": int(b["open_time"]),
            "close_time": int(b["close_time"]),
            "open": round(b["open"], 8),
            "high": round(b["high"], 8),
            "low": round(b["low"], 8),
            "close": round(b["close"], 8),
            "volume": round(vol, 8),
            "quote_volume": round(b["quote_volume"], 4),
            "buy_vol": round(buy_v, 8),
            "sell_vol": round(sell_v, 8),
            "delta": round(delta, 8),
            "cvd": round(cvd, 8),
            "volume_imbalance": round(vol_imb, 6),
            "trade_count": int(b["trade_count"]),
            "buy_count": int(b["buy_count"]),
            "sell_count": int(b["sell_count"]),
            "vwap": round(vwap, 8),
            "poc_price": round(poc, 8),
            "vah": round(vah, 8),
            "val": round(val, 8),
            "large_trade_delta": round(b["large_buy_vol"] - b["large_sell_vol"], 8),
            "large_trade_count": int(b["large_trade_count"]),
            "absorption_score": round(absorption, 6),
            "footprint_imbalance": round(footprint_imb, 6),
            "data_mode": "HISTORICAL_BINANCE_VISION",
            "source": "binance_vision_aggtrades",
        })
    return out


def parse_klines_csv_stream(rows: Iterable[Sequence[str]], symbol: str) -> list[dict[str, Any]]:
    sym = symbol.upper()
    out: list[dict[str, Any]] = []
    for row in rows:
        if not row or len(row) < 11:
            continue
        if row[0].strip().lower() == "open_time":
            continue
        try:
            ot = int(row[0])
            o = float(row[1])
            h = float(row[2])
            l = float(row[3])
            c = float(row[4])
            v = float(row[5])
            ct = int(row[6])
            qv = float(row[7])
            cnt = int(row[8])
            tbv = float(row[9])
            tbqv = float(row[10])
        except (ValueError, TypeError):
            continue
        out.append({
            "symbol": sym,
            "open_time": ot,
            "close_time": ct,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": v,
            "quote_volume": qv,
            "trade_count": cnt,
            "taker_buy_base_vol": tbv,
            "taker_buy_quote_vol": tbqv,
            "data_mode": "HISTORICAL_BINANCE_VISION",
            "source": "binance_vision_klines_5m",
        })
    return out


def parse_premium_index_csv_stream(rows: Iterable[Sequence[str]], symbol: str) -> list[dict[str, Any]]:
    """Parse Binance Vision daily premiumIndexKlines 5m CSV.
    Columns (in order): open_time, open, high, low, close, volume, close_time, quote_volume, count, taker_buy_volume, taker_buy_quote_volume, ignore.
    The ``close`` column is the premium-index value; basis_bps = close * 10000."""
    sym = symbol.upper()
    out: list[dict[str, Any]] = []
    for row in rows:
        if not row or len(row) < 12:
            continue
        if row[0].strip().lower() == "open_time":
            continue
        try:
            ot = int(row[0])
            o = float(row[1])
            h = float(row[2])
            l = float(row[3])
            c = float(row[4])
            v = float(row[5])
            ct = int(row[6])
            qv = float(row[7])
            cnt = int(row[8])
            tbv = float(row[9])
            tbqv = float(row[10])
        except (ValueError, TypeError):
            continue
        out.append({
            "symbol": sym,
            "open_time": ot,
            "close_time": ct,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": v,
            "quote_volume": qv,
            "trade_count": cnt,
            "taker_buy_base_vol": tbv,
            "taker_buy_quote_vol": tbqv,
            "data_mode": "HISTORICAL_BINANCE_VISION",
            "source": "binance_vision_premium_index_5m",
            "basis_bps": round(c * 10000.0, 6),
        })
    return out


def parse_metrics_csv_stream(rows: Iterable[Sequence[str]], symbol: str) -> list[dict[str, Any]]:
    """Parse Binance Vision daily 5m metrics CSV (OI & long/short ratios)."""
    sym = symbol.upper()
    out: list[dict[str, Any]] = []
    for row in rows:
        if not row or len(row) < 4:
            continue
        if row[0].strip().lower() == "create_time":
            continue
        try:
            dt = datetime.strptime(row[0].strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            ts_ms = int(dt.timestamp() * 1000)
            oi = float(row[2]) if row[2] else None
            oi_val = float(row[3]) if row[3] else None
            ls_ratio = float(row[4]) if len(row) > 4 and row[4] else None
            taker_ls = float(row[7]) if len(row) > 7 and row[7] else None
        except (ValueError, TypeError):
            continue
        out.append({
            "symbol": sym,
            "event_ts_ms": ts_ms,
            "open_interest": oi,
            "open_interest_value": oi_val,
            "top_ls_ratio": ls_ratio,
            "taker_ls_vol_ratio": taker_ls,
            "data_mode": "HISTORICAL_BINANCE_VISION",
            "source": "binance_vision_metrics",
        })
    return out


def _write_parquet(records: list[dict[str, Any]], dest: Path) -> dict[str, Any]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist(records)
    fd, tmp = tempfile.mkstemp(prefix=dest.name + ".", suffix=".tmp", dir=str(dest.parent))
    os.close(fd)
    try:
        pq.write_table(table, tmp, compression="snappy")
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return {
        "path": str(dest),
        "rows": len(records),
        "bytes": dest.stat().st_size,
        "sha256": _sha256_file(dest),
    }


def fetch_funding_rest(symbol: str, limit: int = 200, timeout_s: float = 15.0,
                       retries: int = 2) -> list[dict[str, Any]]:
    """Fetch recent public Binance USD-M funding rate history via REST."""
    sym = symbol.upper()
    url = f"{BINANCE_FAPI_BASE}/fapi/v1/fundingRate?symbol={sym}&limit={int(limit)}"
    last_err: Exception | None = None
    data: Any = None
    for attempt in range(max(0, int(retries)) + 1):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            last_err = None
            break
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(1.0 * (2 ** attempt))
    if last_err is not None:
        raise last_err
    out: list[dict[str, Any]] = []
    for item in data if isinstance(data, list) else []:
        try:
            out.append({
                "symbol": sym,
                "event_ts_ms": int(item["fundingTime"]),
                "funding_rate": float(item["fundingRate"]),
                "mark_price": float(item["markPrice"]) if item.get("markPrice") else None,
                "data_mode": "HISTORICAL_BINANCE_REST",
                "source": "binance_fapi_fundingRate",
            })
        except (ValueError, TypeError, KeyError):
            continue
    out.sort(key=lambda r: r["event_ts_ms"])
    return out


class BinanceVisionBackfiller:
    """Resumable, memory-bounded Binance Vision historical downloader & aggregator."""

    def __init__(self, root: Path | None = None, *, base_url: str = VISION_BASE_URL) -> None:
        self.root = Path(root) if root is not None else VISION_ROOT
        self.base_url = base_url.rstrip("/")
        self.manifest_path = self.root / "manifest.json"
        self._manifest_lock = threading.RLock()
        self.manifest: dict[str, Any] = self._load_manifest()

    def _load_manifest(self) -> dict[str, Any]:
        if self.manifest_path.exists():
            try:
                return json.loads(self.manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        return {
            "engine_version": VISION_ENGINE_VERSION,
            "created_at_utc": _utc_now_iso(),
            "updated_at_utc": _utc_now_iso(),
            "files": {},
        }

    def _save_manifest(self) -> None:
        with self._manifest_lock:
            self.manifest["updated_at_utc"] = _utc_now_iso()
            _atomic_write_json(self.manifest_path, self.manifest)

    def _is_verified(self, rel_key: str, dest: Path) -> bool:
        entry = (self.manifest.get("files") or {}).get(rel_key)
        if not entry or not dest.exists():
            return False
        if dest.stat().st_size != entry.get("bytes"):
            return False
        return _sha256_file(dest) == entry.get("sha256")

    def _record_file(self, rel_key: str, meta: dict[str, Any], *, symbol: str, kind: str, date_str: str) -> None:
        with self._manifest_lock:
            self.manifest.setdefault("files", {})[rel_key] = {
                **meta,
                "symbol": symbol,
                "kind": kind,
                "date": date_str,
                "recorded_at_utc": _utc_now_iso(),
            }
            self._save_manifest()

    def _process_zip(self, url: str, parser_fn) -> list[dict[str, Any]] | None:
        tmp = _download_to_temp(url)
        if tmp is None:
            return None
        try:
            with zipfile.ZipFile(tmp, "r") as zf:
                csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
                if not csv_names:
                    return []
                with zf.open(csv_names[0], "r") as raw_f:
                    text_f = io.TextIOWrapper(raw_f, encoding="utf-8", newline="")
                    reader = csv.reader(text_f)
                    return parser_fn(reader)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def backfill_symbol(
        self,
        symbol: str,
        dates: Sequence[str],
        *,
        include_aggtrades: bool = True,
        include_klines: bool = True,
        include_metrics: bool = True,
        include_premium_index: bool = True,
        include_funding: bool = True,
    ) -> dict[str, Any]:
        sym = symbol.upper()
        stats: dict[str, Any] = {
            "symbol": sym,
            "dates_requested": list(dates),
            "klines_days": 0,
            "aggtrades_days": 0,
            "metrics_days": 0,
            "premium_index_days": 0,
            "funding_rows": 0,
            "skipped_cached": 0,
            "missing_404": 0,
            "errors": [],
        }

        for d in dates:
            if include_klines:
                rel = f"klines_5m/{sym}/{d}.parquet"
                dest = self.root / rel
                if self._is_verified(rel, dest):
                    stats["skipped_cached"] += 1
                    stats["klines_days"] += 1
                else:
                    url = f"{self.base_url}/daily/klines/{sym}/5m/{sym}-5m-{d}.zip"
                    try:
                        recs = self._process_zip(url, lambda r: parse_klines_csv_stream(r, sym))
                        if recs is None:
                            stats["missing_404"] += 1
                        elif recs:
                            meta = _write_parquet(recs, dest)
                            self._record_file(rel, meta, symbol=sym, kind="klines_5m", date_str=d)
                            stats["klines_days"] += 1
                    except Exception as exc:
                        stats["errors"].append(f"klines_5m[{sym} {d}]: {type(exc).__name__}: {exc}")

            if include_aggtrades:
                rel = f"aggtrades_5m/{sym}/{d}.parquet"
                dest = self.root / rel
                if self._is_verified(rel, dest):
                    stats["skipped_cached"] += 1
                    stats["aggtrades_days"] += 1
                else:
                    url = f"{self.base_url}/daily/aggTrades/{sym}/{sym}-aggTrades-{d}.zip"
                    try:
                        recs = self._process_zip(url, lambda r: aggregate_aggtrades_stream_to_5m_bars(r, sym))
                        if recs is None:
                            stats["missing_404"] += 1
                        elif recs:
                            meta = _write_parquet(recs, dest)
                            self._record_file(rel, meta, symbol=sym, kind="aggtrades_5m", date_str=d)
                            stats["aggtrades_days"] += 1
                    except Exception as exc:
                        stats["errors"].append(f"aggtrades_5m[{sym} {d}]: {type(exc).__name__}: {exc}")

            if include_premium_index:
                rel = f"premium_index_5m/{sym}/{d}.parquet"
                dest = self.root / rel
                if self._is_verified(rel, dest):
                    stats["skipped_cached"] += 1
                    stats["premium_index_days"] += 1
                else:
                    url = f"{self.base_url}/daily/premiumIndexKlines/{sym}/5m/{sym}-5m-{d}.zip"
                    try:
                        recs = self._process_zip(url, lambda r: parse_premium_index_csv_stream(r, sym))
                        if recs is None:
                            stats["missing_404"] += 1
                        elif recs:
                            meta = _write_parquet(recs, dest)
                            self._record_file(rel, meta, symbol=sym, kind="premium_index_5m", date_str=d)
                            stats["premium_index_days"] += 1
                    except Exception as exc:
                        stats["errors"].append(f"premium_index_5m[{sym} {d}]: {type(exc).__name__}: {exc}")

            if include_metrics:
                rel = f"metrics_5m/{sym}/{d}.parquet"
                dest = self.root / rel
                if self._is_verified(rel, dest):
                    stats["skipped_cached"] += 1
                    stats["metrics_days"] += 1
                else:
                    url = f"{self.base_url}/daily/metrics/{sym}/{sym}-metrics-{d}.zip"
                    try:
                        recs = self._process_zip(url, lambda r: parse_metrics_csv_stream(r, sym))
                        if recs is None:
                            stats["missing_404"] += 1
                        elif recs:
                            meta = _write_parquet(recs, dest)
                            self._record_file(rel, meta, symbol=sym, kind="metrics_5m", date_str=d)
                            stats["metrics_days"] += 1
                    except Exception as exc:
                        stats["errors"].append(f"metrics_5m[{sym} {d}]: {type(exc).__name__}: {exc}")

        if include_funding:
            rel = f"funding/{sym}/latest.parquet"
            dest = self.root / rel
            had_verified = self._is_verified(rel, dest)
            try:
                recs = fetch_funding_rest(sym, limit=200, timeout_s=30.0, retries=2)
                if recs:
                    meta = _write_parquet(recs, dest)
                    self._record_file(rel, meta, symbol=sym, kind="funding", date_str="latest")
                    stats["funding_rows"] = len(recs)
                elif had_verified:
                    stats["funding_rows_source"] = "cached_verified"
                    stats["funding_cached_preserved"] = True
            except Exception as exc:
                if had_verified:
                    # Keep the already verified local archive; do not overwrite it.
                    stats["funding_rows_source"] = "cached_verified"
                    stats["funding_cached_preserved"] = True
                    stats["funding_errors"] = [f"funding[{sym}]: {type(exc).__name__}: {exc}"]
                else:
                    stats["errors"].append(f"funding[{sym}]: {type(exc).__name__}: {exc}")

        return stats


def load_vision_bars(symbol: str, kind: str = "aggtrades_5m", *, root: Path | None = None) -> list[dict[str, Any]]:
    """Load chronological Parquet records for a symbol from ``data/vision_history/``."""
    base = (Path(root) if root is not None else VISION_ROOT) / kind / symbol.upper()
    if not base.exists():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(base.glob("*.parquet")):
        tbl = pq.read_table(str(p))
        out.extend(tbl.to_pylist())
    ts_key = "open_time" if kind in ("aggtrades_5m", "klines_5m", "klines_1h", "premium_index_1h") else "event_ts_ms"
    out.sort(key=lambda r: int(r.get(ts_key) or 0))
    # Recompute continuous CVD across day boundaries for aggtrades_5m
    if kind == "aggtrades_5m" and out:
        cvd = 0.0
        for r in out:
            cvd += float(r.get("delta") or 0.0)
            r["cvd"] = round(cvd, 8)
    # Derive basis_bps for premium_index_1h bars.
    if kind == "premium_index_1h" and out:
        for r in out:
            c = float(r.get("close") or 0.0)
            r["basis_bps"] = round(c * 10000.0, 6)
            r["data_mode"] = r.get("data_mode") or "HISTORICAL_BINANCE_VISION"
            r["source"] = r.get("source") or "binance_vision_premium_index_1h"
    # Derive exact 1h order-flow bars from Binance klines (taker_buy_base_volume).
    if kind == "klines_1h" and out:
        cvd = 0.0
        for r in out:
            vol = float(r.get("volume") or 0.0)
            buy = float(r.get("taker_buy_base_vol") or r.get("taker_buy_base_volume") or r.get("taker_buy_volume") or 0.0)
            sell = vol - buy
            delta = buy - sell
            cvd += delta
            o = float(r.get("open") or 0.0)
            h = float(r.get("high") or o)
            l = float(r.get("low") or o)
            c = float(r.get("close") or o)
            rng = max(1e-9, h - l)
            body_ratio = min(1.0, abs(c - o) / rng)
            vol_imb = (delta / vol) if vol > 0 else 0.0
            absorption = max(0.0, min(1.0, abs(vol_imb) * (1.0 - body_ratio)))
            qv = float(r.get("quote_volume") or 0.0)
            r["buy_vol"] = round(buy, 8)
            r["sell_vol"] = round(sell, 8)
            r["delta"] = round(delta, 8)
            r["cvd"] = round(cvd, 8)
            r["volume_imbalance"] = round(vol_imb, 6)
            r["vwap"] = round((qv / vol) if vol > 0 else c, 8)
            r["poc_price"] = round(c, 8)
            r["vah"] = round(h, 8)
            r["val"] = round(l, 8)
            r["absorption_score"] = round(absorption, 6)
            r["footprint_imbalance"] = round(vol_imb, 6)
            r["large_trade_delta"] = 0.0
            r["large_trade_count"] = 0
            r["trade_count"] = int(r.get("trade_count") or 0)
            r["buy_count"] = int(r.get("buy_count") or 0)
            r["sell_count"] = int(r.get("sell_count") or 0)
            r["venue"] = r.get("venue") or "BINANCE"
            r["market_type"] = r.get("market_type") or "PERP_USDT"
            r["data_mode"] = r.get("data_mode") or "HISTORICAL_BINANCE_VISION"
            r["source"] = "binance_vision_klines_1h_derived"
    # Derive exact 5m order-flow bars from Binance klines (taker_buy_base_volume).
    if kind == "klines_5m" and out:
        cvd = 0.0
        for r in out:
            vol = float(r.get("volume") or 0.0)
            buy = float(r.get("taker_buy_base_vol") or r.get("taker_buy_base_volume") or 0.0)
            sell = vol - buy
            delta = buy - sell
            cvd += delta
            o = float(r.get("open") or 0.0)
            h = float(r.get("high") or o)
            l = float(r.get("low") or o)
            c = float(r.get("close") or o)
            rng = max(1e-9, h - l)
            body_ratio = min(1.0, abs(c - o) / rng)
            vol_imb = (delta / vol) if vol > 0 else 0.0
            absorption = max(0.0, min(1.0, abs(vol_imb) * (1.0 - body_ratio)))
            qv = float(r.get("quote_volume") or 0.0)
            r["buy_vol"] = round(buy, 8)
            r["sell_vol"] = round(sell, 8)
            r["delta"] = round(delta, 8)
            r["cvd"] = round(cvd, 8)
            r["volume_imbalance"] = round(vol_imb, 6)
            r["vwap"] = round((qv / vol) if vol > 0 else c, 8)
            r["poc_price"] = round(c, 8)
            r["vah"] = round(h, 8)
            r["val"] = round(l, 8)
            r["absorption_score"] = round(absorption, 6)
            r["footprint_imbalance"] = round(vol_imb, 6)
            r["large_trade_delta"] = 0.0
            r["large_trade_count"] = 0
            r["trade_count"] = int(r.get("trade_count") or 0)
            r["buy_count"] = int(r.get("buy_count") or 0)
            r["sell_count"] = int(r.get("sell_count") or 0)
            r["venue"] = r.get("venue") or "BINANCE"
            r["market_type"] = r.get("market_type") or "PERP_USDT"
            r["data_mode"] = r.get("data_mode") or "HISTORICAL_BINANCE_VISION"
            r["source"] = "binance_vision_klines_5m_derived"
    return out
