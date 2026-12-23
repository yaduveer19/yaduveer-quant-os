"""Canonical normalization for Order Flow MCP tool payloads.

Turns verified tool responses into the existing YADUVEER QUANT OS event envelope
(yq.core.make_event) with explicit provenance. Validation, timestamp checks,
dedupe, out-of-order and stale detection, quality scoring and source-conflict
preservation live here.

Inferred absorption / iceberg detections are labelled as estimates and are never
represented as confirmed hidden orders.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from collections import OrderedDict, deque
from datetime import datetime, timezone
from typing import Any, Callable

from ...core import make_event, now_ms

PROVIDER_NAME = "orderflow_mcp"
SOURCE_NAME = "mcp_orderflow"

TOOL_EVENT_TYPES = {
    "get_market_snapshot": "MCP_SNAPSHOT",
    "get_order_book": "MCP_ORDER_BOOK",
    "get_footprint": "FOOTPRINT",
    "get_volume_profile": "VOLUME_PROFILE",
    "get_flow_series": "FLOW_SERIES",
    "get_derivatives": "DERIVATIVES",
    "get_liquidations": "LIQUIDATIONS",
    "get_big_trades": "BIG_TRADES",
    "get_microstructure_events": "MICROSTRUCTURE_EVENTS",
    "get_venue_comparison": "VENUE_COMPARISON",
    "get_liquidity_heatmap": "LIQUIDITY_HEATMAP",
    "get_spot_perp_flow": "SPOT_PERP_FLOW",
    "get_liquidation_levels": "LIQUIDATION_LEVELS",
    "get_surface": "SURFACE",
    "scan_markets": "SCAN_ROW",
    "get_trades": "TRADE",
}
CONTROL_TOOLS = frozenset({"list_markets", "watch_markets", "list_active_markets"})

# Expected keys are reconciled against the live order-flow-mcp v0.1.0 payloads
# (probed 2026-12-23). Legacy key names used by earlier tests are accepted too.
EXPECTED_KEYS = {
    "get_market_snapshot": ("price", "session", "flow"),
    "get_order_book": ("bids", "asks", "mid"),
    "get_footprint": ("candles",),
    "get_volume_profile": ("rows", "poc"),
    "get_flow_series": ("bars",),
    "get_derivatives": ("aggregate", "venues"),
    "get_liquidations": ("summary", "venues_with_liquidation_feed"),
    "get_big_trades": ("summary", "trades"),
    "get_microstructure_events": ("events",),
    "get_venue_comparison": ("venues",),
    "get_liquidity_heatmap": ("rows", "persistent_walls"),
    "get_spot_perp_flow": ("windows", "rows"),
    "get_liquidation_levels": ("totals", "magnet_above", "magnet_below"),
    "scan_markets": ("rows",),
    "get_trades": ("trades",),
}
# Alternative key present in payloads for a few tools (legacy or nested form).
EXPECTED_ALT_KEYS = {
    "get_derivatives": ("derivatives",),
    "get_liquidations": ("liquidations",),
}

MAX_RAW_CHARS = 16000
INPUTS_MAX_ROWS = 500
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


def canonical_symbol(raw: Any, symbol_map: dict[str, str] | None = None) -> str | None:
    """Map an MCP symbol ('BTC', 'BTCUSDT', 'ETH-PERP') to canonical 'BTCUSDT'."""
    if raw is None:
        return None
    s = str(raw).strip().upper()
    if not s:
        return None
    s = re.sub(r"[-_/](PERP|PERPETUAL|SWAP|USDT)$", "", s)
    if symbol_map and s in symbol_map:
        return symbol_map[s]
    if s.endswith("USDT"):
        return s
    if s.endswith("USDC"):
        base = s[:-4]
        return (symbol_map or {}).get(s, f"{base}USDT")
    if symbol_map and f"{s}USDT" in symbol_map.values():
        return symbol_map[f"{s}USDT"]
    if s in ("XAU", "XAG"):
        return f"{s}USDT"
    return f"{s}USDT"


def parse_timestamp_ms(value: Any) -> int | None:
    """Parse ISO-8601 string or epoch seconds/milliseconds into epoch ms."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        if v <= 0:
            return None
        return int(v if v > 1e12 else v * 1000)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            return int(s) * (1 if int(s) > 1e12 else 1000)
        except ValueError:
            pass
        try:
            iso = s.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp() * 1000)
        except ValueError:
            return None
    return None


def extract_timestamp_ms(payload: dict) -> int | None:
    for key in ("as_of", "timestamp", "ts", "time", "ts_ms", "event_ts_ms", "time_ms"):
        if key in payload:
            ts = parse_timestamp_ms(payload.get(key))
            if ts is not None:
                return ts
    market = payload.get("market")
    if isinstance(market, dict):
        for key in ("as_of", "timestamp", "ts"):
            if key in market:
                ts = parse_timestamp_ms(market.get(key))
                if ts is not None:
                    return ts
    return None


def _safe_float(v: Any) -> float | None:
    try:
        if v is None or isinstance(v, bool):
            return None
        x = float(v)
        return x if x == x and abs(x) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _cap_raw(payload: dict) -> tuple[str, bool]:
    try:
        text = json.dumps(payload, separators=(",", ":"), sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = str(payload)
    if len(text) > MAX_RAW_CHARS:
        return text[:MAX_RAW_CHARS], True
    return text, False


def _digest(obj: Any) -> str:
    try:
        raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    except Exception:
        raw = str(obj)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:24]


class DataQualityScorer:
    """Simple, auditable 0..1 quality score: validity, completeness, freshness."""

    @staticmethod
    def score(*, valid: bool, completeness: float, age_ms: int | None, stale_ms: int) -> float:
        if not valid:
            return 0.0
        comp = max(0.0, min(1.0, completeness))
        if age_ms is None:
            fresh = 0.0
        elif age_ms <= stale_ms:
            fresh = 1.0
        elif age_ms >= stale_ms * 3:
            fresh = 0.0
        else:
            fresh = 1.0 - (age_ms - stale_ms) / (2.0 * stale_ms)
        return round(0.4 * 1.0 + 0.3 * comp + 0.3 * fresh, 3)


class EventDeduplicator:
    def __init__(self, max_keys: int = 5000) -> None:
        self._seen: OrderedDict[str, None] = OrderedDict()
        self.max_keys = max(10, int(max_keys))

    def check(self, key: str) -> bool:
        """Return True when key was already seen (duplicate)."""
        if key in self._seen:
            return True
        self._seen[key] = None
        while len(self._seen) > self.max_keys:
            self._seen.popitem(last=False)
        return False


class OutOfOrderTracker:
    def __init__(self) -> None:
        self._last: dict[tuple[str, str], int] = {}

    def check(self, tool: str, symbol: str, ts_ms: int) -> bool:
        """Return True when ts_ms is older than the last accepted timestamp."""
        key = (tool, symbol)
        last = self._last.get(key)
        if last is not None and ts_ms < last:
            return True
        self._last[key] = ts_ms
        return False

    def last_ts(self, tool: str, symbol: str) -> int | None:
        return self._last.get((tool, symbol))


class ConflictDetector:
    """Preserve conflicting observations from two sources; never overwrite silently."""

    def __init__(self, max_records: int = 500) -> None:
        self._records: deque[dict] = deque(maxlen=max(10, int(max_records)))
        self.count = 0
        self._lock = __import__("threading").Lock()

    def observe(self, symbol: str, *, source_a: str, price_a: float | None,
                source_b: str, price_b: float | None, threshold_bps: float,
                ts_ms: int | None = None) -> dict | None:
        a, b = _safe_float(price_a), _safe_float(price_b)
        if a is None or b is None or a <= 0 or b <= 0:
            return None
        mid = (a + b) / 2.0
        diff_bps = abs(a - b) / mid * 10000.0
        if diff_bps <= float(threshold_bps):
            return None
        rec = {
            "symbol": symbol, "ts_ms": int(ts_ms or now_ms()), "source_a": source_a,
            "price_a": a, "source_b": source_b, "price_b": b,
            "diff_bps": round(diff_bps, 3), "threshold_bps": float(threshold_bps),
            "resolution": "both_preserved_no_overwrite",
        }
        with self._lock:
            self._records.appendleft(rec)
            self.count += 1
        return rec

    def recent(self, limit: int = 50) -> list[dict]:
        with self._lock:
            return list(self._records)[:limit]

    def for_symbol(self, symbol: str, limit: int = 20) -> list[dict]:
        with self._lock:
            return [r for r in self._records if r.get("symbol") == symbol][:limit]


class CanonicalNormalizer:
    """Validate and normalize MCP tool payloads into canonical events."""

    def __init__(self, *, stale_ms: int = 30000, clock_skew_ms: int = 5000,
                 symbol_map: dict[str, str] | None = None,
                 clock: Callable[[], int] | None = None,
                 dedupe_max: int = 5000) -> None:
        self.stale_ms = int(stale_ms)
        self.clock_skew_ms = int(clock_skew_ms)
        self.symbol_map = dict(symbol_map or {})
        self.clock = clock or now_ms
        self.dedupe = EventDeduplicator(dedupe_max)
        self.ooo = OutOfOrderTracker()
        self.counts = {"normalized": 0, "invalid": 0, "duplicates": 0, "out_of_order": 0,
                       "stale": 0, "missing_ts": 0, "future_ts": 0, "provider_errors": 0,
                       "no_data_yet": 0}

    def normalize(self, tool: str, arguments: dict | None, payload: Any, *,
                  receive_ts_ms: int | None = None,
                  symbol_hint: str | None = None) -> dict:
        """Return {events: [...], flags: [...], errors: [...], quality: float, meta: {...}}."""
        args = dict(arguments or {})
        rx = int(receive_ts_ms) if receive_ts_ms is not None else int(self.clock())
        out: dict[str, Any] = {"events": [], "flags": [], "errors": [], "quality": 0.0, "meta": {}}
        if tool in CONTROL_TOOLS:
            out["flags"].append("CONTROL_TOOL_NOT_STORED")
            return out
        if not isinstance(payload, dict):
            out["errors"].append("PAYLOAD_NOT_OBJECT")
            self.counts["invalid"] += 1
            return out
        if payload.get("error") is not None:
            out["errors"].append(f"PROVIDER_ERROR:{str(payload.get('error'))[:160]}")
            self.counts["provider_errors"] += 1
            return out
        status = str(payload.get("status") or "")
        if status in ("started_streaming_no_data_yet", "no_data_yet"):
            out["flags"].append("NO_DATA_YET")
            self.counts["no_data_yet"] += 1
            out["meta"]["provider_status"] = status
            return out

        market = payload.get("market") if isinstance(payload.get("market"), dict) else {}
        raw_sym = (payload.get("symbol") or market.get("symbol") or args.get("symbol")
                   or symbol_hint)
        if tool == "scan_markets" and not raw_sym:
            return self._normalize_scan(payload, args, rx, out)
        if tool == "get_trades":
            return self._normalize_trades(payload, args, rx, raw_sym, out)

        sym = canonical_symbol(raw_sym, self.symbol_map)
        if not sym:
            out["errors"].append("MISSING_SYMBOL")
            self.counts["invalid"] += 1
            return out
        market_type = self._market_type(market, args)

        ts = extract_timestamp_ms(payload)
        flags = list(out["flags"])
        valid = True
        if ts is None:
            ts = rx
            flags.append("MISSING_EVENT_TS")
            self.counts["missing_ts"] += 1
        elif ts > rx + self.clock_skew_ms:
            flags.append("FUTURE_EVENT_TS")
            self.counts["future_ts"] += 1
            valid = False
        age_ms = max(0, rx - ts)
        if age_ms > self.stale_ms:
            flags.append("STALE_DATA")
            self.counts["stale"] += 1
        if valid and self.ooo.check(tool, sym, ts):
            flags.append("OUT_OF_ORDER")
            self.counts["out_of_order"] += 1

        expected = EXPECTED_KEYS.get(tool, ())
        alt = EXPECTED_ALT_KEYS.get(tool, ())
        present = sum(1 for k in expected if payload.get(k) not in (None, [], {}))
        if present == 0 and alt:
            alt_present = sum(1 for k in alt if payload.get(k) not in (None, [], {}))
            if alt_present:
                expected = alt
                present = alt_present
        completeness = (present / len(expected)) if expected else 1.0
        if expected and present < len(expected):
            flags.append("INCOMPLETE_DATA")

        event_type = TOOL_EVENT_TYPES.get(tool)
        if not event_type:
            out["errors"].append(f"UNSUPPORTED_TOOL:{tool}")
            return out

        raw_text, truncated = _cap_raw(payload)
        body = {k: v for k, v in payload.items() if k not in ("as_of",)}
        body.update({
            "provider": PROVIDER_NAME, "tool": tool, "original_symbol": str(raw_sym or ""),
            "symbol": sym, "venue_selection": args.get("venue", "all"),
            "raw": raw_text, "raw_truncated": truncated, "raw_sha256": _digest(payload),
        })
        if tool == "get_microstructure_events":
            body["inferred"] = True
            body["inference_note"] = ("Absorption and iceberg detections are estimates from "
                                      "observed order flow; they are not confirmed hidden orders.")
        if any(k in payload for k in ("warming_up",)):
            body["warming_up"] = payload.get("warming_up")

        dedupe_key = f"{tool}|{sym}|{ts}|{_digest({'t': ts, 'd': body.get('raw_sha256')})}"
        if self.dedupe.check(dedupe_key):
            flags.append("DUPLICATE")
            self.counts["duplicates"] += 1
            out["flags"] = flags
            out["meta"].update({"duplicate": True, "symbol": sym, "event_ts_ms": ts})
            return out

        quality = DataQualityScorer.score(valid=valid, completeness=completeness,
                                          age_ms=age_ms, stale_ms=self.stale_ms)
        if "OUT_OF_ORDER" in flags or "STALE_DATA" in flags:
            quality = round(quality * 0.5, 3)
        q_status = "OK"
        if not valid:
            q_status = "INVALID"
        elif "OUT_OF_ORDER" in flags:
            q_status = "OUT_OF_ORDER"
        elif "STALE_DATA" in flags or (quality < 0.75 and valid):
            q_status = "DEGRADED"

        ev = make_event(
            event_type, "ORDERFLOW_MCP", market_type, sym, body,
            stream=f"mcp:{tool}", source=SOURCE_NAME,
            exchange_ts_ms=ts if valid else None, receive_ts_ms=rx,
            quality_status=q_status, quality_flags=flags, confidence=quality,
        )
        ev["provider"] = PROVIDER_NAME
        out["events"] = [ev]
        out["flags"] = flags
        out["quality"] = quality
        out["meta"].update({"symbol": sym, "event_ts_ms": ts, "event_type": event_type,
                            "original_symbol": str(raw_sym or ""), "completeness": completeness})
        self.counts["normalized"] += 1
        return out

    # ------------------------------------------------------------- specific tools
    def _market_type(self, market: dict, args: dict) -> str:
        mt = str(market.get("market_type") or args.get("market_type") or "perp").lower()
        return "SPOT" if mt in ("spot",) else "PERP_USDT"

    def _normalize_trades(self, payload: dict, args: dict, rx: int, raw_sym: Any,
                          out: dict) -> dict:
        sym = canonical_symbol(raw_sym, self.symbol_map)
        if not sym:
            out["errors"].append("MISSING_SYMBOL")
            self.counts["invalid"] += 1
            return out
        rows = payload.get("trades")
        columns = payload.get("columns") or ["time", "venue", "aggressor", "price", "qty", "notional_usd"]
        if not isinstance(rows, list):
            out["errors"].append("MALFORMED_TRADES")
            self.counts["invalid"] += 1
            return out
        market_type = self._market_type(payload.get("market") or {}, args)
        events = []
        for idx, row in enumerate(rows[:INPUTS_MAX_ROWS]):
            rec = dict(zip(columns, row)) if isinstance(row, list) else (row if isinstance(row, dict) else {})
            if not rec:
                continue
            ts = parse_timestamp_ms(rec.get("time")) or extract_timestamp_ms(payload) or rx
            price = _safe_float(rec.get("price"))
            qty = _safe_float(rec.get("qty"))
            if price is None or qty is None or price <= 0 or qty <= 0:
                out["errors"].append("MALFORMED_TRADE_ROW")
                self.counts["invalid"] += 1
                continue
            side = str(rec.get("aggressor") or "").lower()
            venue = str(rec.get("venue") or "unknown")
            tid_src = f"{ts}|{venue}|{price}|{qty}|{idx}"
            trade_id = int.from_bytes(hashlib.sha256(tid_src.encode()).digest()[:8], "big") & 0x7FFFFFFFFFFFFFFF
            key = f"TRADE|{sym}|{trade_id}"
            if self.dedupe.check(key):
                self.counts["duplicates"] += 1
                continue
            body = {
                "provider": PROVIDER_NAME, "tool": "get_trades", "symbol": sym,
                "original_symbol": str(raw_sym or ""), "exchange": venue,
                "trade_id": trade_id, "agg_trade_id": trade_id, "px": price, "qty": qty,
                "quote_qty": _safe_float(rec.get("notional_usd")) or price * qty,
                "aggressor": "BUY" if side == "buy" else ("SELL" if side == "sell" else None),
                "aggressor_source": "mcp_side", "buyer_maker": side == "sell",
                "event_ts_ms": ts, "venue_selection": args.get("venue", "all"),
                "raw_sha256": _digest(rec),
            }
            ev = make_event("TRADE", "ORDERFLOW_MCP", market_type, sym, body,
                            stream="mcp:get_trades", source=SOURCE_NAME, exchange_ts_ms=ts,
                            receive_ts_ms=rx, quality_status="OK", confidence=1.0)
            ev["provider"] = PROVIDER_NAME
            events.append(ev)
        out["events"] = events
        out["quality"] = 1.0 if events else 0.0
        out["meta"].update({"symbol": sym, "event_type": "TRADE", "count": len(events)})
        if events:
            self.counts["normalized"] += len(events)
        return out

    def _normalize_scan(self, payload: dict, args: dict, rx: int, out: dict) -> dict:
        rows = payload.get("rows")
        cols = payload.get("columns") or []
        if not isinstance(rows, list):
            out["errors"].append("MALFORMED_SCAN")
            self.counts["invalid"] += 1
            return out
        ts = extract_timestamp_ms(payload) or rx
        events = []
        for row in rows[:INPUTS_MAX_ROWS]:
            rec = dict(zip(cols, row)) if isinstance(row, list) else (row if isinstance(row, dict) else {})
            raw_sym = rec.get("symbol")
            sym = canonical_symbol(raw_sym, self.symbol_map)
            if not sym:
                continue
            body = dict(rec)
            body.update({"provider": PROVIDER_NAME, "tool": "scan_markets", "symbol": sym,
                         "original_symbol": str(raw_sym or ""),
                         "venue_selection": args.get("venue", "all"),
                         "as_of": payload.get("as_of"), "raw_sha256": _digest(rec)})
            ev = make_event("SCAN_ROW", "ORDERFLOW_MCP", self._market_type({}, args), sym, body,
                            stream="mcp:scan_markets", source=SOURCE_NAME, exchange_ts_ms=ts,
                            receive_ts_ms=rx, quality_status="OK", confidence=1.0)
            ev["provider"] = PROVIDER_NAME
            events.append(ev)
        out["events"] = events
        out["quality"] = 1.0 if events else 0.0
        out["meta"].update({"event_type": "SCAN_ROW", "count": len(events),
                            "as_of": payload.get("as_of"),
                            "errors": payload.get("errors") or {}})
        self.counts["normalized"] += len(events)
        return out


class SlidingQualityWindow:
    """Bounded per-symbol quality samples for the monitor."""

    def __init__(self, maxlen: int = 100) -> None:
        self._samples: deque[float] = deque(maxlen=max(10, int(maxlen)))

    def add(self, score: float) -> None:
        self._samples.append(float(score))

    def mean(self) -> float | None:
        return round(sum(self._samples) / len(self._samples), 3) if self._samples else None
