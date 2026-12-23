"""Configurable multi-pair market universe (up to 15 pairs).

Pairs are configured in config/orderflow.json. Each pair is independent:
enable/disable, discovery validation, subscription state, provider health,
freshness, liquidity/spread filters and data-quality state are tracked per
symbol. One unavailable symbol never stops the other 14.
"""
from __future__ import annotations

import threading
from typing import Any

MAX_PAIRS = 15


class MarketUniverse:
    def __init__(self, cfg: dict) -> None:
        self.cfg = dict(cfg or {})
        self.max_pairs = max(1, min(MAX_PAIRS, int(self.cfg.get("max_pairs", MAX_PAIRS) or MAX_PAIRS)))
        self._lock = threading.RLock()
        self._pairs: dict[str, dict] = {}
        raw_pairs = self.cfg.get("pairs") or []
        for entry in raw_pairs[: self.max_pairs]:
            if not isinstance(entry, dict):
                continue
            sym = str(entry.get("symbol") or "").strip().upper()
            if not sym:
                continue
            mcp = str(entry.get("mcp_symbol") or sym).strip().upper()
            if mcp.endswith("USDT"):
                mcp = mcp[:-4]
            self._pairs[sym] = {
                "symbol": sym,
                "mcp_symbol": mcp,
                "market_type": str(entry.get("market_type") or "perp").lower(),
                "venue": str(entry.get("venue") or "all"),
                "enabled": bool(entry.get("enabled", False)),
                "filters": dict(entry.get("filters") or {}),
                "discovered": None,       # None=not checked, True/False after list_markets
                "supported": None,
                "perp_venues": [],
                "spot_venues": [],
                "subscription": "UNSUBSCRIBED",
                "filter_result": None,
            }
        self.symbol_map = {p["mcp_symbol"]: sym for sym, p in self._pairs.items()}
        self.symbol_map.update({sym: sym for sym in self._pairs})

    # ------------------------------------------------------------- accessors
    def all_symbols(self) -> list[str]:
        with self._lock:
            return list(self._pairs.keys())

    def enabled_symbols(self) -> list[str]:
        with self._lock:
            return [s for s, p in self._pairs.items() if p["enabled"]]

    def enabled_pairs(self) -> list[dict]:
        with self._lock:
            return [dict(p) for p in self._pairs.values() if p["enabled"]]

    def get_pair(self, symbol: str) -> dict | None:
        with self._lock:
            p = self._pairs.get(str(symbol).upper())
            return dict(p) if p else None

    def set_enabled(self, symbol: str, enabled: bool) -> bool:
        sym = str(symbol).upper()
        with self._lock:
            p = self._pairs.get(sym)
            if p is None:
                return False
            p["enabled"] = bool(enabled)
            if not enabled:
                p["subscription"] = "DISABLED"
            return True

    def set_subscription(self, symbol: str, state: str) -> None:
        sym = str(symbol).upper()
        with self._lock:
            p = self._pairs.get(sym)
            if p is not None:
                p["subscription"] = state

    # ------------------------------------------------------------- discovery
    def apply_discovery(self, list_markets_payload: dict) -> dict:
        """Validate configured pairs against list_markets assets (dynamic, not invented)."""
        assets = list_markets_payload.get("assets") if isinstance(list_markets_payload, dict) else None
        cols = list_markets_payload.get("columns") if isinstance(list_markets_payload, dict) else None
        if not isinstance(assets, list):
            return {"ok": False, "error": "list_markets missing assets"}
        if not isinstance(cols, list) or not cols:
            cols = ["symbol", "name", "kind", "perp_venues", "spot_venues"]
        by_symbol: dict[str, dict] = {}
        by_base: dict[str, dict] = {}
        for row in assets:
            if isinstance(row, list):
                rec = dict(zip(cols, row))
            elif isinstance(row, dict):
                rec = dict(row)
            else:
                continue
            sym = str(rec.get("symbol") or "").upper()
            if not sym:
                continue
            by_symbol[sym] = rec
            by_base[sym[:-4] if sym.endswith("USDT") else sym] = rec
        summary = {"checked": 0, "supported": 0, "unsupported": []}
        with self._lock:
            for sym, p in self._pairs.items():
                rec = by_symbol.get(sym) or by_base.get(p["mcp_symbol"])
                p["discovered"] = rec is not None
                summary["checked"] += 1
                if rec is None:
                    p["supported"] = False
                    p["perp_venues"] = []
                    p["spot_venues"] = []
                    summary["unsupported"].append(sym)
                    continue
                perp = [v.strip() for v in str(rec.get("perp_venues") or "").split(",") if v.strip()]
                spot = [v.strip() for v in str(rec.get("spot_venues") or "").split(",") if v.strip()]
                p["perp_venues"] = perp
                p["spot_venues"] = spot
                supported = bool(perp) if p["market_type"] == "perp" else bool(spot)
                p["supported"] = supported
                if supported:
                    summary["supported"] += 1
                else:
                    summary["unsupported"].append(sym)
        return {"ok": True, **summary}

    # ------------------------------------------------------------- filters
    def evaluate_filters(self, symbol: str, metrics: dict) -> dict:
        """Liquidity/spread/volatility/OI checks based on observed metrics only."""
        with self._lock:
            p = self._pairs.get(str(symbol).upper())
            if p is None:
                return {"pass": False, "reasons": ["UNKNOWN_SYMBOL"]}
            f = dict(p.get("filters") or {})
        reasons: list[str] = []
        min_notional = f.get("min_notional_5m_usd")
        notional = metrics.get("notional_5m_usd")
        if min_notional is not None and notional is not None and notional < float(min_notional):
            reasons.append("MIN_VOLUME_NOT_MET")
        max_spread = f.get("max_spread_bps")
        spread = metrics.get("spread_bps")
        if max_spread is not None and spread is not None and spread > float(max_spread):
            reasons.append("SPREAD_TOO_WIDE")
        min_vol = f.get("min_realized_vol_pct")
        rv = metrics.get("realized_vol_5m_ann_pct")
        if min_vol is not None and rv is not None and rv < float(min_vol):
            reasons.append("VOLATILITY_TOO_LOW")
        if f.get("require_oi") and metrics.get("open_interest") in (None, 0):
            reasons.append("OI_NOT_AVAILABLE")
        result = {"pass": not reasons, "reasons": reasons}
        with self._lock:
            if str(symbol).upper() in self._pairs:
                self._pairs[str(symbol).upper()]["filter_result"] = result
        return result

    # ------------------------------------------------------------- snapshot
    def snapshot(self) -> dict:
        with self._lock:
            return {
                "max_pairs": self.max_pairs,
                "configured": len(self._pairs),
                "enabled": sum(1 for p in self._pairs.values() if p["enabled"]),
                "pairs": {s: dict(p) for s, p in self._pairs.items()},
            }
