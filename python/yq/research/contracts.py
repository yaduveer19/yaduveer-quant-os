"""Versioned interfaces, data modes, provenance records and feature catalog metadata.

All Phase 4 research outputs carry explicit provenance and mode labels so that
HISTORICAL, REPLAY, PAPER, TESTNET and LIVE data are never silently mixed.
LIVE_AUTHORIZED is explicitly unreachable in Phase 4.
"""
from __future__ import annotations

from enum import Enum
from typing import Any

from . import RESEARCH_CALC_VERSION, RESEARCH_SCHEMA_VERSION


class ExecutionMode(str, Enum):
    HISTORICAL = "HISTORICAL"
    REPLAY = "REPLAY"
    PAPER = "PAPER"
    TESTNET = "TESTNET"
    LIVE_LOCKED = "LIVE_LOCKED"
    LIVE_AUTHORIZED = "LIVE_AUTHORIZED"


REACHABLE_MODES: frozenset[str] = frozenset({
    ExecutionMode.HISTORICAL.value,
    ExecutionMode.REPLAY.value,
    ExecutionMode.PAPER.value,
    ExecutionMode.TESTNET.value,
    ExecutionMode.LIVE_LOCKED.value,
})

DATA_MODE_LABELS: dict[str, str] = {
    ExecutionMode.HISTORICAL.value: "HISTORICAL - NOT LIVE",
    ExecutionMode.REPLAY.value: "REPLAY - NOT LIVE",
    ExecutionMode.PAPER.value: "PAPER - SIMULATED",
    ExecutionMode.TESTNET.value: "TESTNET - NOT REAL MONEY",
    ExecutionMode.LIVE_LOCKED.value: "LIVE LOCKED (DISABLED)",
    ExecutionMode.LIVE_AUTHORIZED.value: "FORBIDDEN_IN_PHASE4",
}

NON_LIVE_MODES: frozenset[str] = frozenset({
    ExecutionMode.HISTORICAL.value,
    ExecutionMode.REPLAY.value,
    ExecutionMode.PAPER.value,
    ExecutionMode.TESTNET.value,
    ExecutionMode.LIVE_LOCKED.value,
})


def assert_mode_allowed(mode: str | ExecutionMode) -> str:
    """Validate execution/data mode; LIVE_AUTHORIZED is hard-blocked in Phase 4."""
    val = mode.value if isinstance(mode, ExecutionMode) else str(mode or "").upper().strip()
    if val == ExecutionMode.LIVE_AUTHORIZED.value:
        raise PermissionError("LIVE_AUTHORIZED is unreachable in Phase 4; explicit future phase approval required.")
    if val not in REACHABLE_MODES:
        raise ValueError(f"Unknown or unsupported mode: {val!r}")
    return val


def make_provenance(
    *,
    venue: str = "BINANCE",
    symbol: str = "UNKNOWN",
    market_type: str = "PERP_USDT",
    source: str = "historical_candles",
    event_ts_ms: int | None = None,
    receive_ts_ms: int | None = None,
    feature_ts_ms: int | None = None,
    data_quality: str = "OK",
    data_mode: str | ExecutionMode = ExecutionMode.HISTORICAL,
    schema_version: str = RESEARCH_SCHEMA_VERSION,
    calc_version: str = RESEARCH_CALC_VERSION,
) -> dict[str, Any]:
    """Build a canonical Phase 4 provenance envelope for every research output."""
    mode = assert_mode_allowed(data_mode)
    return {
        "venue": str(venue or "UNKNOWN").upper(),
        "symbol": str(symbol or "UNKNOWN").upper(),
        "market_type": str(market_type or "UNKNOWN").upper(),
        "source": str(source or "unknown"),
        "event_ts_ms": int(event_ts_ms) if event_ts_ms is not None else None,
        "receive_ts_ms": int(receive_ts_ms) if receive_ts_ms is not None else None,
        "feature_ts_ms": int(feature_ts_ms) if feature_ts_ms is not None else None,
        "data_quality": str(data_quality or "UNKNOWN").upper(),
        "data_mode": mode,
        "mode_label": DATA_MODE_LABELS[mode],
        "schema_version": schema_version,
        "calc_version": calc_version,
    }


def validate_provenance(prov: dict[str, Any] | None) -> list[str]:
    """Return list of missing/invalid provenance issues (empty list = valid)."""
    if not isinstance(prov, dict):
        return ["PROVENANCE_MISSING"]
    issues: list[str] = []
    for key in ("venue", "symbol", "market_type", "source", "data_quality",
                "data_mode", "schema_version", "calc_version"):
        if not prov.get(key):
            issues.append(f"MISSING_{key.upper()}")
    mode = str(prov.get("data_mode") or "").upper()
    if mode == ExecutionMode.LIVE_AUTHORIZED.value:
        issues.append("MODE_LIVE_AUTHORIZED_BLOCKED")
    elif mode and mode not in REACHABLE_MODES:
        issues.append("MODE_UNKNOWN")
    ev_ts = prov.get("event_ts_ms")
    ft_ts = prov.get("feature_ts_ms")
    if ev_ts is not None and ft_ts is not None and ft_ts < ev_ts:
        issues.append("FEATURE_BEFORE_EVENT_TS")
    return issues


def check_mode_mixing(modes: list[str]) -> dict[str, Any]:
    """Detect whether a batch silently mixes HISTORICAL/REPLAY/PAPER/LIVE data."""
    unique = sorted({str(m).upper() for m in modes if m})
    mixed = len(unique) > 1
    return {
        "mixed": mixed,
        "modes": unique,
        "ok": not mixed,
        "reason": "MIXED_DATA_MODES" if mixed else "OK",
    }


# Canonical metadata catalog matching docs/FEATURE_ENGINEERING_CATALOG.md.
FEATURE_CATALOG: list[dict[str, Any]] = [
    {"id": "FE-001", "name": "simple_return", "group": "price_return", "formula": "(P_t / P_{t-1}) - 1",
     "units": "fraction", "window": "1 bar", "complexity": "O(1)", "version": "features_v1"},
    {"id": "FE-002", "name": "log_return", "group": "price_return", "formula": "ln(P_t / P_{t-1})",
     "units": "log-fraction", "window": "1 bar", "complexity": "O(1)", "version": "features_v1"},
    {"id": "FE-003", "name": "multi_horizon_returns", "group": "price_return", "formula": "P_t / P_{t-h} - 1",
     "units": "fraction", "window": "h in {1,3,5,10,20,60}", "complexity": "O(H)", "version": "features_v1"},
    {"id": "FE-004", "name": "rolling_volatility", "group": "price_return", "formula": "std(r_{t-w+1..t}, ddof=1)",
     "units": "per-bar fraction", "window": "w=20", "complexity": "O(w)", "version": "features_v1"},
    {"id": "FE-005", "name": "realized_volatility", "group": "price_return", "formula": "sqrt(sum(r_i^2))",
     "units": "window fraction", "window": "w=20", "complexity": "O(w)", "version": "features_v1"},
    {"id": "FE-006", "name": "ewma_volatility", "group": "price_return", "formula": "sqrt(lam*v_{t-1}+(1-lam)*r_t^2)",
     "units": "per-bar fraction", "window": "lam=0.94", "complexity": "O(n)", "version": "features_v1"},
    {"id": "FE-007", "name": "atr", "group": "price_return", "formula": "Wilder EMA(TR, 14)",
     "units": "price", "window": "14", "complexity": "O(n)", "version": "features_v1"},
    {"id": "FE-008", "name": "parkinson_vol", "group": "price_return", "formula": "sqrt(mean(ln(H/L)^2)/(4 ln 2))",
     "units": "per-bar fraction", "window": "w=20", "complexity": "O(w)", "version": "features_v1"},
    {"id": "FE-009", "name": "garman_klass_vol", "group": "price_return", "formula": "sqrt(mean(0.5 ln(H/L)^2 - (2 ln 2 - 1) ln(C/O)^2))",
     "units": "per-bar fraction", "window": "w=20", "complexity": "O(w)", "version": "features_v1"},
    {"id": "FE-010", "name": "vol_clustering", "group": "price_return", "formula": "corr(|r_t|, |r_{t-1}|)",
     "units": "[-1,1]", "window": "w=40", "complexity": "O(w)", "version": "features_v1"},
    {"id": "FE-011", "name": "drawdown_recovery", "group": "price_return", "formula": "(P_t - peak)/peak; bars since peak",
     "units": "fraction / bars", "window": "full window", "complexity": "O(n)", "version": "features_v1"},
    {"id": "FE-012", "name": "book_features", "group": "order_book", "formula": "mid, microprice, spread_bps, OBI 5/20, weighted imb, gaps, OFI, impact proxy, queue pressure",
     "units": "mixed (price/bps/[-1,1])", "window": "snapshot + L2 top 20", "complexity": "O(L)", "version": "microstructure_v1+features_v1"},
    {"id": "FE-013", "name": "trade_flow_features", "group": "trade_flow", "formula": "buy/sell vol, delta, CVD, intensity, size stats, imbalance, vol accel, delta divergence, flow persistence",
     "units": "base/ratio/[-1,1]", "window": "rolling trade window", "complexity": "O(T)", "version": "tradeflow_v1+features_v1"},
    {"id": "FE-014", "name": "vwap_suite", "group": "volume_auction", "formula": "session, rolling, anchored sum(P*V)/sum(V)",
     "units": "price", "window": "session / w=20 / explicit anchor", "complexity": "O(w)", "version": "features_v1"},
    {"id": "FE-015", "name": "volume_profile", "group": "volume_auction", "formula": "POC, VAH, VAL (70% VA), HHI concentration, distribution L1 shift",
     "units": "price / [0,1]", "window": "bins=24", "complexity": "O(n+bins)", "version": "features_v1"},
    {"id": "FE-016", "name": "statistical_suite", "group": "statistical", "formula": "z-score, autocorr, PACF, Shannon entropy, skew, kurtosis, quantiles, MAD robust vol, variance ratio, Hurst, OU half-life",
     "units": "dimensionless / bars", "window": "w=20..120", "complexity": "O(w * lag)", "version": "features_v1"},
]
