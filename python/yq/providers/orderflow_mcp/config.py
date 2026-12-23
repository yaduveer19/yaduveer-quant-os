"""Configuration for the Order Flow MCP provider.

Loads config/orderflow.json (new file; additive), merges environment overrides.
Secrets are read from environment variables only and are never stored in the
returned config dict.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

from ...core import CONFIG_DIR, read_json

DEFAULT_UNIVERSE = [
    ("BTCUSDT", "BTC", True), ("ETHUSDT", "ETH", True), ("SOLUSDT", "SOL", True),
    ("XRPUSDT", "XRP", True), ("BNBUSDT", "BNB", True), ("DOGEUSDT", "DOGE", True),
    ("HYPEUSDT", "HYPE", True), ("SUIUSDT", "SUI", True),
    ("AVAXUSDT", "AVAX", False), ("LINKUSDT", "LINK", False), ("ADAUSDT", "ADA", False),
    ("DOTUSDT", "DOT", False), ("LTCUSDT", "LTC", False), ("ATOMUSDT", "ATOM", False),
    ("APTUSDT", "APT", False),
]

DEFAULT_TOOLS = {
    "get_market_snapshot": {"enabled": True, "interval_sec": 10.0},
    "get_order_book": {"enabled": True, "interval_sec": 15.0},
    "get_derivatives": {"enabled": True, "interval_sec": 30.0},
    "get_liquidations": {"enabled": True, "interval_sec": 30.0},
    "get_footprint": {"enabled": False, "interval_sec": 60.0},
    "get_volume_profile": {"enabled": False, "interval_sec": 60.0},
    "get_flow_series": {"enabled": False, "interval_sec": 30.0},
    "get_trades": {"enabled": False, "interval_sec": 15.0},
    "get_big_trades": {"enabled": False, "interval_sec": 30.0},
    "get_microstructure_events": {"enabled": False, "interval_sec": 30.0},
    "get_venue_comparison": {"enabled": False, "interval_sec": 30.0},
    "get_liquidity_heatmap": {"enabled": False, "interval_sec": 30.0},
    "get_spot_perp_flow": {"enabled": False, "interval_sec": 30.0},
    "get_liquidation_levels": {"enabled": False, "interval_sec": 60.0},
}

DEFAULT_TOOL_ARGS: dict[str, dict[str, Any]] = {
    "get_market_snapshot": {"wait_seconds": 2},
    "get_order_book": {"depth": 20, "per_venue": False, "wait_seconds": 2},
    "get_derivatives": {"history_minutes": 30, "wait_seconds": 2},
    "get_liquidations": {"wait_seconds": 2},
    "get_footprint": {"candles": 6, "max_rows": 24, "timeframe": "5m", "wait_seconds": 2},
    "get_volume_profile": {"rows": 40, "value_area_pct": 70, "wait_seconds": 2},
    "get_flow_series": {"wait_seconds": 2, "interval_seconds": 60, "bars": 60},
    "get_trades": {"limit": 50, "wait_seconds": 2},
    "get_big_trades": {"wait_seconds": 2},
    "get_microstructure_events": {"window_minutes": 60, "limit": 20, "wait_seconds": 2},
    "get_venue_comparison": {"wait_seconds": 2},
    "get_liquidity_heatmap": {"wait_seconds": 2, "minutes": 10, "rows": 8, "columns": 8},
    "get_spot_perp_flow": {"wait_seconds": 2, "interval_seconds": 60, "bars": 10},
    "get_liquidation_levels": {"window": "24h", "levels": 5, "columns": 6},
}

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "transport": "http",
    "endpoint": "http://127.0.0.1:3333/mcp",
    "health_endpoint": "http://127.0.0.1:3333/health",
    "token_env": "ORDERFLOW_HTTP_TOKEN",
    "timeout_sec": 8.0,
    "connect_timeout_sec": 3.0,
    "retry_attempts": 2,
    "retry_backoff_ms": [300, 800],
    "reconnect_interval_ms": 5000,
    "reconnect_max_backoff_ms": 60000,
    "poll_interval_sec": 10.0,
    "max_concurrency": 4,
    "max_requests_per_sec": 4.0,
    "queue_maxsize": 5000,
    "stale_ms": 30000,
    "clock_skew_ms": 5000,
    "conflict_threshold_bps": 25.0,
    "health_interval_sec": 10.0,
    "window_warmup_sec": 60,
    "scan_wait_seconds": 1,
    "watch_on_connect": True,
    "max_pairs": 15,
    "pairs": [
        {
            "symbol": sym, "mcp_symbol": mcp, "market_type": "perp",
            "venue": "all", "enabled": enabled,
            "filters": {"min_notional_5m_usd": None, "max_spread_bps": None,
                        "min_realized_vol_pct": None, "require_oi": False},
        }
        for sym, mcp, enabled in DEFAULT_UNIVERSE
    ],
    "tools": copy.deepcopy(DEFAULT_TOOLS),
    "tool_args": copy.deepcopy(DEFAULT_TOOL_ARGS),
    "global_tools": {"scan_markets": {"enabled": True, "interval_sec": 30.0}},
    "storage": {"enabled": True, "root_subdir": "market_orderflow"},
    "stdio": {"command": ["npx", "-y", "github:zadescoxp/order-flow-mcp"]},
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _env_bool(name: str) -> bool | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    return raw.strip().lower() in ("1", "true", "yes", "on")


def load_orderflow_config(path: str | os.PathLike | None = None,
                          overrides: dict | None = None) -> dict:
    """Load config/orderflow.json and apply env overrides (no secrets stored)."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    file_path = Path(path) if path else (CONFIG_DIR / "orderflow.json")
    file_cfg = read_json(file_path, None)
    if isinstance(file_cfg, dict):
        cfg = _deep_merge(cfg, file_cfg)
    if overrides:
        cfg = _deep_merge(cfg, overrides)
    # Env overrides (explicit only)
    enabled = _env_bool("ORDERFLOW_ENABLED")
    if enabled is not None:
        cfg["enabled"] = enabled
    if os.environ.get("ORDERFLOW_MCP_URL"):
        cfg["endpoint"] = os.environ["ORDERFLOW_MCP_URL"]
    if os.environ.get("ORDERFLOW_MCP_HEALTH_URL"):
        cfg["health_endpoint"] = os.environ["ORDERFLOW_MCP_HEALTH_URL"]
    if os.environ.get("ORDERFLOW_TRANSPORT"):
        cfg["transport"] = os.environ["ORDERFLOW_TRANSPORT"].strip().lower()
    max_pairs = int(cfg.get("max_pairs", 15) or 15)
    cfg["max_pairs"] = max(1, min(15, max_pairs))
    pairs = cfg.get("pairs") or []
    if len(pairs) > cfg["max_pairs"]:
        cfg["pairs"] = pairs[:cfg["max_pairs"]]
    return cfg


def get_token(cfg: dict) -> str | None:
    """Read the bearer token from environment only (never logged or returned in status)."""
    token_env = str(cfg.get("token_env") or "ORDERFLOW_HTTP_TOKEN")
    value = os.environ.get(token_env)
    return value if value else None


def redact(text: Any, cfg: dict | None = None) -> str:
    """Remove token values and bearer headers from a message."""
    s = str(text)
    token = get_token(cfg or {})
    if token:
        s = s.replace(token, "***")
    import re
    s = re.sub(r"Bearer\s+[A-Za-z0-9._\-]+", "Bearer ***", s)
    return s
