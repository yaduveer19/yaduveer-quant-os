"""Phase 14.2 — Order-Flow Quantitative Feature Engine & Feature Fusion.

Consumes normalized Order Flow MCP events (Phase 14.1) plus optional existing
Binance candle context and computes versioned, mathematically defined features.

Design rules:
  - Pure, deterministic functions. Never reads future events (as_of filter).
  - Missing / invalid values stay None (never silently converted to zero).
  - Every feature has catalog metadata: formula, inputs, units, timeframe,
    warm-up, missing behaviour, and CONFIRMED / INFERRED / PROXY class.
  - Absorption, iceberg, exhaustion and liquidity sweeps are INFERRED proxies,
    never confirmed hidden orders.
  - Feature fusion keeps source provenance and timestamps; conflicts between
    Binance and MCP observations are preserved separately, never merged.
"""
from __future__ import annotations

import math
import time
from typing import Any, Iterable, Sequence

from .. import quant as q
from ..providers.orderflow_mcp.normalizer import canonical_symbol
from . import features as fe
from . import strategies as st
from .contracts import DATA_MODE_LABELS, ExecutionMode, make_provenance

OF_FEATURE_VERSION = "orderflow_features_v1"

# Data-mode labels required by Phase 14.2 (explicit, never ambiguous).
MODE_LABELS: dict[str, str] = {
    "LIVE_PUBLIC": "LIVE PUBLIC MARKET DATA — RESEARCH ONLY",
    "HISTORICAL": "HISTORICAL - NOT LIVE",
    "REPLAY": "REPLAY - NOT LIVE",
    "SYNTHETIC": "SYNTHETIC - NOT REAL DATA",
    "PAPER": "PAPER RESEARCH — NOT LIVE",
    "UNAVAILABLE": "UNAVAILABLE DATA",
    **DATA_MODE_LABELS,
}

MCP_EVENT_TYPES = frozenset({
    "MCP_SNAPSHOT", "MCP_ORDER_BOOK", "FOOTPRINT", "VOLUME_PROFILE", "FLOW_SERIES",
    "DERIVATIVES", "LIQUIDATIONS", "BIG_TRADES", "MICROSTRUCTURE_EVENTS",
    "VENUE_COMPARISON", "LIQUIDITY_HEATMAP", "SPOT_PERP_FLOW", "LIQUIDATION_LEVELS",
    "SURFACE", "SCAN_ROW", "TRADE",
})

EVENT_TYPE_TO_GROUP = {
    "MCP_SNAPSHOT": "snapshot",
    "MCP_ORDER_BOOK": "orderbook",
    "FOOTPRINT": "footprint",
    "VOLUME_PROFILE": "volume_profile",
    "FLOW_SERIES": "flow_series",
    "TRADE": "trades",
    "BIG_TRADES": "big_trades",
    "DERIVATIVES": "derivatives",
    "LIQUIDATIONS": "liquidations",
    "MICROSTRUCTURE_EVENTS": "microstructure",
    "VENUE_COMPARISON": "venue_comparison",
    "LIQUIDITY_HEATMAP": "liquidity_heatmap",
    "SPOT_PERP_FLOW": "spot_perp_flow",
    "LIQUIDATION_LEVELS": "liquidation_levels",
    "SCAN_ROW": "scan",
}

GROUP_REQUIRED_TOOLS = {
    "snapshot": "get_market_snapshot",
    "orderbook": "get_order_book",
    "footprint": "get_footprint",
    "volume_profile": "get_volume_profile",
    "flow_series": "get_flow_series",
    "trades": "get_trades",
    "big_trades": "get_big_trades",
    "derivatives": "get_derivatives",
    "liquidations": "get_liquidations",
    "microstructure": "get_microstructure_events",
    "venue_comparison": "get_venue_comparison",
    "liquidity_heatmap": "get_liquidity_heatmap",
    "spot_perp_flow": "get_spot_perp_flow",
    "liquidation_levels": "get_liquidation_levels",
    "scan": "scan_markets",
}

GROUP_WEIGHTS = {
    "snapshot": 1.0, "flow_series": 1.0, "orderbook": 0.9, "trades": 0.8,
    "volume_profile": 0.8, "derivatives": 0.8, "footprint": 0.7,
    "liquidations": 0.6, "liquidity_heatmap": 0.6, "venue_comparison": 0.6,
    "microstructure": 0.4, "big_trades": 0.4, "spot_perp_flow": 0.5,
    "liquidation_levels": 0.5, "scan": 0.7, "price_context": 0.6,
}

# Feature classification for fusion: confirmed observations vs inferred/proxy.
INFERRED_FEATURES = frozenset({
    "absorption_proxy", "exhaustion_proxy", "liquidity_sweep_evidence",
    "absorption_event_count", "iceberg_event_count", "micro_absorption_side",
    "queue_pressure_proxy",
})
PROXY_FEATURES = frozenset({
    "session_vwap", "session_vwap_dev_bps", "atr_14_bars", "realized_vol_bars",
    "realized_vol_ratio", "range_bps", "mtf_alignment", "horizon_alignment",
    "book_pressure", "microprice", "large_trade_concentration",
})


def _catalog_entry(name: str, formula: str, inputs: str, output_type: str, units: str,
                   timeframe: str, warmup: str, missing: str, cls: str,
                   group: str, version: str = OF_FEATURE_VERSION) -> dict[str, Any]:
    return {
        "name": name, "version": version, "formula": formula, "inputs": inputs,
        "output_type": output_type, "units": units, "timeframe": timeframe,
        "warmup": warmup, "missing_behavior": missing, "classification": cls,
        "group": group,
    }


# ---------------------------------------------------------------- metadata catalog
_CAT_SPECS: list[tuple] = [
    # (name, formula, inputs, type, units, timeframe, warmup, missing, class, group)
    ("buy_volume", "sum(buy_vol) over flow_series bars", "flow_series.buy_vol", "float", "base asset", "1m bars (source interval)", "1 bar", "None", "CONFIRMED", "flow_series"),
    ("sell_volume", "sum(sell_vol) over flow_series bars", "flow_series.sell_vol", "float", "base asset", "1m bars (source interval)", "1 bar", "None", "CONFIRMED", "flow_series"),
    ("volume_delta", "buy_volume - sell_volume", "flow_series bars", "float", "base asset", "1m bars", "1 bar", "None", "CONFIRMED", "flow_series"),
    ("cvd", "latest cumulative volume delta from flow_series", "flow_series.cvd", "float", "base asset", "1m bars", "1 bar", "None", "CONFIRMED", "flow_series"),
    ("cvd_slope", "OLS slope of cvd vs bar index", "flow_series.cvd", "float", "base asset / bar", "1m bars", "3 bars", "None", "CONFIRMED", "flow_series"),
    ("cvd_slope_norm", "cvd_slope / mean(volume per bar)", "flow_series.cvd, volume", "float", "ratio / bar", "1m bars", "3 bars", "None", "PROXY", "flow_series"),
    ("cvd_acceleration", "slope(last half cvd) - slope(first half cvd), divided by mean volume", "flow_series.cvd", "float", "ratio / bar", "1m bars", "4 bars", "None", "PROXY", "flow_series"),
    ("delta_divergence", "+1 if price falls and CVD rises, -1 if price rises and CVD falls, else 0", "flow_series close+cvd", "int", "sign (-1,0,1)", "1m bars", "3 bars", "None", "CONFIRMED", "flow_series"),
    ("volume_imbalance", "(buy_volume - sell_volume) / (buy_volume + sell_volume)", "flow_series bars", "float", "ratio [-1,1]", "1m bars", "1 bar", "None", "CONFIRMED", "flow_series"),
    ("bid_ask_volume_ratio", "buy_volume / sell_volume", "flow_series bars", "float", "ratio", "1m bars", "1 bar", "None", "CONFIRMED", "flow_series"),
    ("aggressive_buy_sell_pressure", "(buy_volume - sell_volume) / total_volume", "flow_series bars", "float", "ratio [-1,1]", "1m bars", "1 bar", "None", "CONFIRMED", "flow_series"),
    ("orderflow_momentum", "0.5 * volume_imbalance + 0.5 * (cvd_last - cvd_first)/mean_volume", "flow_series bars", "float", "ratio", "1m bars", "2 bars", "None", "PROXY", "flow_series"),
    ("trade_intensity", "trades per second = sum(trades) / sum(interval_s)", "flow_series.trades", "float", "trades/sec", "1m bars", "1 bar", "None", "CONFIRMED", "flow_series"),
    ("trade_size_mean", "mean(qty) of stored MCP trades", "TRADE events", "float", "base asset", "trade tape", "1 trade", "None", "CONFIRMED", "trades"),
    ("trade_size_median", "median(qty) of stored MCP trades", "TRADE events", "float", "base asset", "trade tape", "1 trade", "None", "CONFIRMED", "trades"),
    ("trade_size_p95", "95th percentile(qty) of stored MCP trades", "TRADE events", "float", "base asset", "trade tape", "2 trades", "None", "CONFIRMED", "trades"),
    ("large_trade_concentration", "big_trade_count / (avg trades per minute * big_trade window)", "BIG_TRADES.summary, flow_series.trades", "float", "ratio", "rolling window", "1 bar", "None", "PROXY", "big_trades"),
    ("big_trade_imbalance", "(buy_usd - sell_usd) / (buy_usd + sell_usd) from big_trades summary", "BIG_TRADES.summary", "float", "ratio [-1,1]", "window_minutes", "1 print", "None", "CONFIRMED", "big_trades"),
    ("absorption_proxy", "|delta_norm| * (1 - price efficiency) from last flow bar; inferred, not a confirmed hidden order", "flow_series bar", "float", "score [0,1]", "1m bar", "2 bars", "None", "INFERRED", "flow_series"),
    ("absorption_event_count", "count of provider absorption events in window", "microstructure.events kind=absorption", "int", "events", "window_minutes", "1 event", "None", "INFERRED", "microstructure"),
    ("iceberg_event_count", "count of provider iceberg events in window; inferred detection", "microstructure.events kind=iceberg", "int", "events", "window_minutes", "1 event", "None", "INFERRED", "microstructure"),
    ("exhaustion_proxy", "|cvd_change_norm| * max(0, 1 - |price_return_bps|/realized_move_bps); inferred", "flow_series bars", "float", "score [0,1]", "1m bars", "4 bars", "None", "INFERRED", "flow_series"),
    ("liquidity_sweep_evidence", "failed breakout wick score: last bar pierces prior N-bar extreme and closes back inside", "flow_series OHLC", "float", "signed score [-1,1]", "1m bars", "6 bars", "None", "INFERRED", "flow_series"),
    ("footprint_price_level_imbalance", "max(|ask_vol - bid_vol| / (ask_vol + bid_vol)) across latest footprint rows, signed by side", "footprint.candles[-1].rows", "float", "ratio [-1,1]", "5m candle", "1 candle", "None", "CONFIRMED", "footprint"),
    ("stacked_imbalance_count", "number of stacked imbalances in latest footprint candle (provider flag)", "footprint.candles[-1].stacked_imbalances", "int", "count", "5m candle", "1 candle", "None", "CONFIRMED", "footprint"),
    ("footprint_delta", "latest footprint candle delta (ask_vol - bid_vol)", "footprint.candles[-1].delta", "float", "base asset", "5m candle", "1 candle", "None", "CONFIRMED", "footprint"),
    ("obi_top", "provider top-of-book / aggregated imbalance (or (bid1-ask1)/(bid1+ask1))", "orderbook.obi, bids/asks", "float", "ratio [-1,1]", "snapshot", "1 snapshot", "None", "CONFIRMED", "orderbook"),
    ("obi_multi", "mean imbalance of depth bands <= 1% of mid", "orderbook.depth_bands", "float", "ratio [-1,1]", "snapshot", "1 snapshot", "None", "CONFIRMED", "orderbook"),
    ("weighted_obi", "sum(w*imbalance)/sum(w), w = 1/(1+band_pct*10)", "orderbook.depth_bands", "float", "ratio [-1,1]", "snapshot", "1 snapshot", "None", "CONFIRMED", "orderbook"),
    ("microprice", "(best_bid*ask_size + best_ask*bid_size)/(bid_size+ask_size); None if book crossed", "orderbook.bids/asks", "float", "quote price", "snapshot", "1 snapshot", "None if crossed", "PROXY", "orderbook"),
    ("spread_bps", "provider median spread in basis points", "orderbook.spread_bps / snapshot.price.spread_bps", "float", "bps", "snapshot", "1 snapshot", "None", "CONFIRMED", "orderbook"),
    ("spread_abs", "mid * spread_bps / 10000", "mid, spread_bps", "float", "quote price", "snapshot", "1 snapshot", "None", "PROXY", "orderbook"),
    ("depth_imbalance", "depth band 0.1% imbalance = (bid_size-ask_size)/(bid_size+ask_size)", "orderbook.depth_bands[0.1]", "float", "ratio [-1,1]", "snapshot", "1 snapshot", "None", "CONFIRMED", "orderbook"),
    ("depth_concentration", "top-of-book size / total top-N depth size", "orderbook.bids/asks", "float", "ratio [0,1]", "snapshot", "1 snapshot", "None", "PROXY", "orderbook"),
    ("liquidity_wall_distance_bps", "min |distance_bps| among provider large resting walls", "orderbook.walls", "float", "bps", "snapshot", "1 snapshot", "None", "CONFIRMED", "orderbook"),
    ("liquidity_concentration", "max wall size / sum wall sizes", "orderbook.walls", "float", "ratio [0,1]", "snapshot", "1 snapshot", "None", "PROXY", "orderbook"),
    ("book_pressure", "0.5*obi_top + 0.5*weighted_obi", "orderbook", "float", "ratio [-1,1]", "snapshot", "1 snapshot", "None", "PROXY", "orderbook"),
    ("book_update_rate_hz", "1 / delta_seconds between two consecutive order-book snapshots", "two orderbook snapshots", "float", "Hz", "snapshot", "2 snapshots", "None", "CONFIRMED", "orderbook"),
    ("book_instability", "|obi_t - obi_t-1| + |mid_t/mid_t-1 - 1|*10000 / 100", "two orderbook snapshots", "float", "score", "snapshot", "2 snapshots", "None", "PROXY", "orderbook"),
    ("liquidity_change_rate", "(band0.1_depth_t - band0.1_depth_t-1) / band0.1_depth_t-1", "two orderbook snapshots", "float", "ratio", "snapshot", "2 snapshots", "None", "CONFIRMED", "orderbook"),
    ("cross_venue_divergence_bps", "max(premium_bps) - min(premium_bps) across venues", "venue_comparison.venues", "float", "bps", "window_s", "1 snapshot", "None", "CONFIRMED", "venue_comparison"),
    ("poc", "provider point of control price", "volume_profile.poc", "float", "quote price", "streamed session", "1 snapshot", "None", "CONFIRMED", "volume_profile"),
    ("vah", "provider value area high", "volume_profile.vah", "float", "quote price", "streamed session", "1 snapshot", "None", "CONFIRMED", "volume_profile"),
    ("val", "provider value area low", "volume_profile.val", "float", "quote price", "streamed session", "1 snapshot", "None", "CONFIRMED", "volume_profile"),
    ("value_area_pct", "provider configured value area percentage", "volume_profile.value_area_pct", "float", "percent", "streamed session", "1 snapshot", "None", "CONFIRMED", "volume_profile"),
    ("volume_distribution_hhi", "sum(p_i^2) over profile row volume shares", "volume_profile.rows", "float", "ratio [1/n,1]", "streamed session", "1 snapshot", "None", "PROXY", "volume_profile"),
    ("high_volume_node_count", "count of provider high_volume_nodes", "volume_profile.high_volume_nodes", "int", "count", "streamed session", "1 snapshot", "None", "CONFIRMED", "volume_profile"),
    ("low_volume_node_count", "count of rows with pct_of_max < 20 (low participation)", "volume_profile.rows", "int", "count", "streamed session", "1 snapshot", "None", "PROXY", "volume_profile"),
    ("developing_poc", "latest session POC (developing value node)", "volume_profile.poc", "float", "quote price", "streamed session", "1 snapshot", "None", "CONFIRMED", "volume_profile"),
    ("poc_migration_bps", "(poc_t - poc_t-1) / mid * 10000", "two volume profiles", "float", "bps", "streamed session", "2 snapshots", "None", "CONFIRMED", "volume_profile"),
    ("distance_from_poc_bps", "(price - poc)/price*10000", "price, poc", "float", "bps", "snapshot", "1 snapshot", "None", "PROXY", "volume_profile"),
    ("distance_from_vah_bps", "(price - vah)/price*10000", "price, vah", "float", "bps", "snapshot", "1 snapshot", "None", "PROXY", "volume_profile"),
    ("distance_from_val_bps", "(price - val)/price*10000", "price, val", "float", "bps", "snapshot", "1 snapshot", "None", "PROXY", "volume_profile"),
    ("va_position", "ABOVE_VAH / BELOW_VAL / INSIDE_VA from price vs [val,vah]", "price, val, vah", "str", "category", "snapshot", "1 snapshot", "None", "CONFIRMED", "volume_profile"),
    ("volume_acceptance_evidence", "price inside value area -> ACCEPTANCE; outside -> REJECTION_CANDIDATE", "price, val, vah", "str", "category", "snapshot", "1 snapshot", "None", "PROXY", "volume_profile"),
    ("open_interest", "provider aggregate open interest", "derivatives.aggregate.open_interest", "float", "contracts/base", "snapshot", "1 snapshot", "None", "CONFIRMED", "derivatives"),
    ("oi_change_pct", "provider 5m (or nearest) open-interest percent change", "derivatives.oi_changes", "float", "percent", "5m", "1 snapshot", "None", "CONFIRMED", "derivatives"),
    ("funding_8h_pct", "provider aggregate funding rate per 8h", "derivatives.aggregate.funding_8h_pct", "float", "percent", "8h", "1 snapshot", "None", "CONFIRMED", "derivatives"),
    ("funding_change", "funding_8h_pct_t - funding_8h_pct_t-1", "two derivative snapshots", "float", "percent", "8h", "2 snapshots", "None", "CONFIRMED", "derivatives"),
    ("basis_bps", "provider aggregate perpetual basis in bps", "derivatives.aggregate.basis_bps", "float", "bps", "snapshot", "1 snapshot", "None", "CONFIRMED", "derivatives"),
    ("spot_perp_divergence", "(perp_delta_usd - spot_delta_usd)/(|perp_delta_usd|+|spot_delta_usd|) over 5m", "spot_perp_flow.windows.5m", "float", "ratio [-1,1]", "5m", "1 snapshot", "None", "CONFIRMED", "spot_perp_flow"),
    ("spot_perp_leader", "provider leader (spot/perp) over 5m", "spot_perp_flow.windows.5m.leader", "str", "category", "5m", "1 snapshot", "None", "CONFIRMED", "spot_perp_flow"),
    ("liquidation_volume_usd", "long + short liquidation notional in window", "liquidations.summary", "float", "USD", "window_minutes", "1 snapshot", "None", "CONFIRMED", "liquidations"),
    ("long_short_liquidation_imbalance", "(short_liq - long_liq)/(short_liq + long_liq)", "liquidations.summary", "float", "ratio [-1,1]", "window_minutes", "1 snapshot", "None", "CONFIRMED", "liquidations"),
    ("liquidation_cascade_now", "provider cascade flag", "liquidations.summary.cascade_now", "bool", "flag", "window_minutes", "1 snapshot", "None", "CONFIRMED", "liquidations"),
    ("liquidation_cluster_nearest_bps", "distance to nearest provider liquidation cluster in bps", "liquidation_levels levels", "float", "bps", "12h-7d", "1 snapshot", "None", "PROXY", "liquidation_levels"),
    ("liquidation_risk_imbalance", "(shorts_at_risk_usd - longs_at_risk_usd)/(sum)", "liquidation_levels.totals", "float", "ratio [-1,1]", "window", "1 snapshot", "None", "PROXY", "liquidation_levels"),
    ("derivatives_positioning_regime", "price/OI quadrants: LONG_BUILDUP, SHORT_COVERING, SHORT_BUILDUP, LONG_UNWINDING, NEUTRAL", "oi_change_pct, price_change_pct", "str", "category", "5m", "1 snapshot", "None", "PROXY", "derivatives"),
    ("persistent_wall_count", "count of provider persistent liquidity walls", "liquidity_heatmap.persistent_walls", "int", "count", "minutes", "1 snapshot", "None", "CONFIRMED", "liquidity_heatmap"),
    ("persistent_wall_distance_bps", "nearest persistent wall distance from mid in bps", "liquidity_heatmap.persistent_walls, mid", "float", "bps", "minutes", "1 snapshot", "None", "PROXY", "liquidity_heatmap"),
    ("persistent_wall_side", "side of nearest persistent wall (bid/ask)", "liquidity_heatmap.persistent_walls", "str", "category", "minutes", "1 snapshot", "None", "CONFIRMED", "liquidity_heatmap"),
    ("session_vwap", "sum(typical_price*volume)/sum(volume) over flow bars", "flow_series OHLCV", "float", "quote price", "1m bars", "1 bar", "None", "PROXY", "flow_series"),
    ("session_vwap_dev_bps", "(price - session_vwap)/session_vwap*10000", "price, flow bars", "float", "bps", "1m bars", "1 bar", "None", "PROXY", "flow_series"),
    ("atr_14_bars", "Wilder-style ATR(14) over flow-series OHLC bars", "flow_series OHLC", "float", "quote price", "1m bars", "15 bars", "None", "PROXY", "flow_series"),
    ("realized_vol_bars", "std(log returns) * sqrt(annual bars) over flow bars", "flow_series closes", "float", "annualized ratio", "1m bars", "10 bars", "None", "PROXY", "flow_series"),
    ("realized_vol_ratio", "realized_vol(short window) / realized_vol(long window)", "flow_series closes", "float", "ratio", "1m bars", "20 bars", "None", "PROXY", "flow_series"),
    ("range_bps", "(high - low)/close*10000 of latest closed bar", "flow_series OHLC", "float", "bps", "1m bars", "1 bar", "None", "CONFIRMED", "flow_series"),
    ("volume_z_latest", "provider volume_z of latest bar", "flow_series.volume_z", "float", "z-score", "1m bars", "1 bar", "None", "CONFIRMED", "flow_series"),
    ("price_context_price", "latest closed Binance candle close", "binance klines", "float", "quote price", "candles", "1 candle", "None", "CONFIRMED", "price_context"),
    ("price_context_atr_pct", "ATR(14)/close*100 from Binance candles", "binance klines", "float", "percent", "candles", "15 candles", "None", "CONFIRMED", "price_context"),
    ("price_context_vol_ratio", "short/long realized volatility from Binance candles", "binance klines", "float", "ratio", "candles", "30 candles", "None", "CONFIRMED", "price_context"),
    ("mtf_alignment", "ALIGNED_BULL/ALIGNED_BEAR/CONFLICTING/NEUTRAL from closed higher-timeframe resampling", "binance klines", "str", "category", "5m/15m/1h/4h", "25 bars per TF", "None", "PROXY", "price_context"),
]

FEATURE_CATALOG: dict[str, dict[str, Any]] = {
    spec[0]: _catalog_entry(*spec) for spec in _CAT_SPECS
}

# Phase 14.2 additions (breakout/derivatives/spot-perp/signed cross-venue fields).
FEATURE_CATALOG.update({
    "flow_breakout_direction": _catalog_entry(
        "flow_breakout_direction",
        "+1 if latest flow-bar close > max(high of prior min(20,N-1) bars), -1 if < min(low), else 0",
        "flow_series OHLC bars", "int", "category (+1/0/-1)", "1m bars", "6 bars", "None",
        "CONFIRMED", "flow_series"),
    "prior_range_bps": _catalog_entry(
        "prior_range_bps", "(prior_high - prior_low)/latest_close*10000 over prior min(20,N-1) bars",
        "flow_series OHLC bars", "float", "bps", "1m bars", "6 bars", "None", "CONFIRMED", "flow_series"),
    "derivatives_price_change_pct": _catalog_entry(
        "derivatives_price_change_pct", "provider price_change_pct for the selected OI window (5m preferred)",
        "get_derivatives.oi_changes[].price_change_pct", "float", "percent", "5m OI window", "1 snapshot",
        "None", "CONFIRMED", "derivatives"),
    "oi_regime_provider": _catalog_entry(
        "oi_regime_provider", "provider oi_changes[].regime label for the selected window",
        "get_derivatives.oi_changes[].regime", "str", "category (provider label)", "5m OI window", "1 snapshot",
        "None", "CONFIRMED", "derivatives"),
    "cross_venue_leader_premium_bps": _catalog_entry(
        "cross_venue_leader_premium_bps", "leader venue premium_bps - median premium_bps across venues",
        "get_venue_comparison.venues[].premium_bps", "float", "bps", "60s window", "2 venues",
        "None", "CONFIRMED", "venue_comparison"),
    "spot_perp_divergence": _catalog_entry(
        "spot_perp_divergence", "(perp_delta_usd - spot_delta_usd)/(|spot_delta_usd|+|perp_delta_usd|) on 5m window",
        "get_spot_perp_flow.windows.5m", "float", "ratio [-1,1]", "5m window", "1 snapshot", "None",
        "CONFIRMED", "spot_perp_flow"),
    "spot_perp_leader": _catalog_entry(
        "spot_perp_leader", "provider leader field (spot or perp) for 5m window",
        "get_spot_perp_flow.windows.5m.leader", "str", "category", "5m window", "1 snapshot", "None",
        "CONFIRMED", "spot_perp_flow"),
    "spot_perp_agreement": _catalog_entry(
        "spot_perp_agreement", "provider agreement field for 5m window (aligned/divergent)",
        "get_spot_perp_flow.windows.5m.agreement", "str", "category", "5m window", "1 snapshot", "None",
        "CONFIRMED", "spot_perp_flow"),
    "volume_acceptance_evidence": _catalog_entry(
        "volume_acceptance_evidence", "ACCEPTANCE_INSIDE_VA if VAL<=price<=VAH, else REJECTION_CANDIDATE_ABOVE_VAH/BELOW_VAL",
        "price, val, vah", "str", "category", "profile snapshot", "1 snapshot", "None", "PROXY", "volume_profile"),
    "micro_inferred": _catalog_entry(
        "micro_inferred", "True constant marker: microstructure events are provider-inferred, not confirmed",
        "get_microstructure_events", "bool", "flag", "window", "1 snapshot", "None", "INFERRED", "microstructure"),
})

for _name in ("snapshot_last", "snapshot_mid", "snapshot_spread_bps", "snapshot_vwap",
              "snapshot_session_delta", "snapshot_buy_pct", "snapshot_volume_z_1m",
              "snapshot_realized_vol_5m_ann_pct", "snapshot_delta_5m", "snapshot_buy_pct_5m",
              "snapshot_poc", "snapshot_vah", "snapshot_val", "snapshot_obi", "snapshot_open_interest",
              "snapshot_oi_change_5m_pct", "snapshot_funding_8h_pct", "snapshot_basis_bps",
              "snapshot_vwap_dev_bps"):
    FEATURE_CATALOG.setdefault(_name, _catalog_entry(
        _name, f"get_market_snapshot field mapped to {_name}", "get_market_snapshot (price/session/flow/volume_profile/order_book/derivatives)",
        "float", "provider units", "snapshot", "1 snapshot", "None", "CONFIRMED", "snapshot"))

_CATALOG_EXTRA: list[tuple[str, str, str, str, str, str, str, str, str, str]] = [
    ("microprice_dev_bps", "(microprice - mid)/mid*10000 (only when book is not crossed)", "get_order_book bids/asks/mid", "float", "bps", "snapshot", "1 snapshot", "None when crossed", "PROXY", "orderbook"),
    ("live_venues", "count of connections with status live in snapshot", "get_market_snapshot.connections", "int", "count", "snapshot", "1 snapshot", "None", "CONFIRMED", "snapshot"),
    ("venues_total", "count of connections in snapshot", "get_market_snapshot.connections", "int", "count", "snapshot", "1 snapshot", "None", "CONFIRMED", "snapshot"),
    ("warming_up", "provider warming_up flag from snapshot", "get_market_snapshot.warming_up", "bool", "flag", "snapshot", "1 snapshot", "None", "CONFIRMED", "snapshot"),
    ("horizon_alignment", "ALIGNED_BULL/ALIGNED_BEAR/NEUTRAL/CONFLICTING of 1/3/5/10-bar returns within flow bars", "flow_series closes", "str", "category", "1m bars", "11 bars", "None", "PROXY", "flow_series"),
    ("orderbook_mid", "provider order_book.mid (or best bid/ask mid when uncrossed)", "get_order_book.mid", "float", "quote price", "snapshot", "1 snapshot", "None", "CONFIRMED", "orderbook"),
    ("book_crossed", "True if cross_venue_crossed or best_bid >= best_ask (aggregated L2 across venues)", "get_order_book bids/asks", "bool", "flag", "snapshot", "1 snapshot", "None", "CONFIRMED", "orderbook"),
    ("venue_count", "number of venues in get_venue_comparison", "get_venue_comparison.venues", "int", "count", "60s window", "1 snapshot", "None", "CONFIRMED", "venue_comparison"),
    ("cross_venue_leader_venue", "leader venue name (provider leader or max premium venue)", "get_venue_comparison.leader", "str", "category (venue)", "60s window", "1 snapshot", "None", "CONFIRMED", "venue_comparison"),
    ("cross_venue_max_premium_bps", "max premium_bps across venues", "get_venue_comparison.venues[].premium_bps", "float", "bps", "60s window", "1 snapshot", "None", "CONFIRMED", "venue_comparison"),
    ("cross_venue_min_premium_bps", "min premium_bps across venues", "get_venue_comparison.venues[].premium_bps", "float", "bps", "60s window", "1 snapshot", "None", "CONFIRMED", "venue_comparison"),
    ("derivatives_mark", "provider derivatives aggregate mark price", "get_derivatives.aggregate.mark", "float", "quote price", "snapshot", "1 snapshot", "None", "CONFIRMED", "derivatives"),
    ("derivatives_index", "provider derivatives aggregate index price", "get_derivatives.aggregate.index", "float", "quote price", "snapshot", "1 snapshot", "None", "CONFIRMED", "derivatives"),
    ("open_interest_usd_usd", "provider open_interest_usd parsed from money string", "get_derivatives.aggregate.open_interest_usd", "float", "USD", "snapshot", "1 snapshot", "None", "CONFIRMED", "derivatives"),
    ("big_trade_count", "count of big prints in provider window", "get_big_trades.summary.count", "int", "count", "window", "1 snapshot", "None", "CONFIRMED", "big_trades"),
    ("big_trade_notional_usd", "buy_usd + sell_usd of big prints", "get_big_trades.summary", "float", "USD", "window", "1 snapshot", "None", "CONFIRMED", "big_trades"),
    ("big_trade_window_minutes", "provider big-trade window length", "get_big_trades.window_minutes", "float", "minutes", "window", "1 snapshot", "None", "CONFIRMED", "big_trades"),
    ("big_trade_min_ratio", "provider print-size threshold as ratio of average print", "get_big_trades.min_ratio", "float", "ratio", "window", "1 snapshot", "None", "CONFIRMED", "big_trades"),
    ("footprint_cvd", "latest footprint candle cumulative volume delta", "get_footprint.candles[-1].cvd", "float", "volume units", "footprint timeframe", "1 snapshot", "None", "CONFIRMED", "footprint"),
    ("footprint_poc", "latest footprint candle point of control", "get_footprint.candles[-1].poc", "float", "quote price", "footprint timeframe", "1 snapshot", "None", "CONFIRMED", "footprint"),
    ("long_liquidated_usd", "provider summary.long_liquidated_usd parsed to USD", "get_liquidations.summary", "float", "USD", "window", "1 snapshot", "None", "CONFIRMED", "liquidations"),
    ("short_liquidated_usd", "provider summary.short_liquidated_usd parsed to USD", "get_liquidations.summary", "float", "USD", "window", "1 snapshot", "None", "CONFIRMED", "liquidations"),
    ("liquidation_count", "count of liquidation events in window", "get_liquidations.summary.count", "int", "count", "window", "1 snapshot", "None", "CONFIRMED", "liquidations"),
    ("liquidation_feed_coverage_pct", "share of venues with a liquidation feed", "get_liquidations.feed_coverage_pct", "float", "percent", "window", "1 snapshot", "None", "CONFIRMED", "liquidations"),
    ("liquidation_window_minutes", "provider liquidation window length", "get_liquidations.window_minutes", "float", "minutes", "window", "1 snapshot", "None", "CONFIRMED", "liquidations"),
    ("longs_at_risk_usd", "provider total longs_at_risk_usd parsed to USD", "get_liquidation_levels.totals", "float", "USD", "provider window", "1 snapshot", "None", "CONFIRMED", "liquidation_levels"),
    ("shorts_at_risk_usd", "provider total shorts_at_risk_usd parsed to USD", "get_liquidation_levels.totals", "float", "USD", "provider window", "1 snapshot", "None", "CONFIRMED", "liquidation_levels"),
    ("liquidation_magnet_above_distance_pct", "distance_pct to magnet_above level", "get_liquidation_levels.magnet_above", "float", "percent", "provider window", "1 snapshot", "None", "CONFIRMED", "liquidation_levels"),
    ("liquidation_magnet_above_notional_usd", "magnet_above notional parsed to USD", "get_liquidation_levels.magnet_above.notional", "float", "USD", "provider window", "1 snapshot", "None", "CONFIRMED", "liquidation_levels"),
    ("liquidation_magnet_below_distance_pct", "distance_pct to magnet_below level", "get_liquidation_levels.magnet_below", "float", "percent", "provider window", "1 snapshot", "None", "CONFIRMED", "liquidation_levels"),
    ("liquidation_magnet_below_notional_usd", "magnet_below notional parsed to USD", "get_liquidation_levels.magnet_below.notional", "float", "USD", "provider window", "1 snapshot", "None", "CONFIRMED", "liquidation_levels"),
    ("micro_event_count", "provider count of microstructure events in window", "get_microstructure_events.count", "int", "count", "window", "1 snapshot", "None", "CONFIRMED", "microstructure"),
    ("stream_age_s", "provider data stream age in seconds", "snapshot/scan stream_age_s", "float", "seconds", "snapshot", "1 snapshot", "None", "CONFIRMED", "snapshot"),
    ("spot_perp_reading", "provider narrative reading of spot/perp flow (text evidence)", "get_spot_perp_flow.reading", "str", "text", "snapshot", "1 snapshot", "None", "CONFIRMED", "spot_perp_flow"),
    ("scan_last", "latest price from scan_markets row", "scan_markets.last", "float", "quote price", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_change_5m_pct", "5m price change percent from scan_markets", "scan_markets.change_5m_pct", "float", "percent", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_delta_5m", "5m volume delta from scan_markets", "scan_markets.delta_5m", "float", "volume units", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_buy_pct_5m", "5m buy percentage from scan_markets", "scan_markets.buy_pct_5m", "float", "percent", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_notional_5m_usd", "5m traded notional from scan_markets", "scan_markets.notional_5m_usd", "float", "USD", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_volume_z_1m", "1m volume z-score from scan_markets", "scan_markets.volume_z_1m", "float", "z-score", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_sigma_from_vwap", "price deviation from VWAP in sigmas from scan_markets", "scan_markets.sigma_from_vwap", "float", "sigma", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_obi", "order-book imbalance from scan_markets", "scan_markets.obi", "float", "ratio [-1,1]", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_funding_8h_pct", "8h funding percent from scan_markets", "scan_markets.funding_8h_pct", "float", "percent", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_oi_change_5m_pct", "5m open-interest change percent from scan_markets", "scan_markets.oi_change_5m_pct", "float", "percent", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_liquidations_5m_usd", "5m liquidations in USD from scan_markets", "scan_markets.liquidations_5m_usd", "float", "USD", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_big_prints_5m", "5m big-print count from scan_markets", "scan_markets.big_prints_5m", "float", "count", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_ready", "provider readiness flag from scan_markets", "scan_markets.ready", "bool", "flag", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_oi_regime_5m", "provider OI regime label from scan_markets", "scan_markets.oi_regime_5m", "str", "category", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("scan_live_venues", "provider live-venue field from scan_markets", "scan_markets.live_venues", "str", "text", "scan", "1 row", "None", "CONFIRMED", "scan"),
    ("trade_count", "number of trades in the stored MCP tape sample", "TRADE events", "int", "count", "tape sample", "1 trade", "None", "CONFIRMED", "trades"),
    ("trade_buy_volume", "sum of qty for aggressor BUY trades", "TRADE qty/aggressor", "float", "volume units", "tape sample", "1 trade", "None", "CONFIRMED", "trades"),
    ("trade_sell_volume", "sum of qty for aggressor SELL trades", "TRADE qty/aggressor", "float", "volume units", "tape sample", "1 trade", "None", "CONFIRMED", "trades"),
    ("trade_delta", "trade_buy_volume - trade_sell_volume", "TRADE qty/aggressor", "float", "volume units", "tape sample", "1 trade", "None", "CONFIRMED", "trades"),
    ("trade_imbalance", "(buy_vol - sell_vol)/(buy_vol + sell_vol)", "TRADE qty/aggressor", "float", "ratio [-1,1]", "tape sample", "1 trade", "None", "CONFIRMED", "trades"),
    ("trade_size_max", "maximum trade qty in tape sample", "TRADE qty", "float", "volume units", "tape sample", "1 trade", "None", "CONFIRMED", "trades"),
    ("trade_tape_intensity", "trades per second across the stored MCP tape sample", "TRADE exchange_ts_ms", "float", "trades/s", "tape sample", "2 trades", "None", "CONFIRMED", "trades"),
    ("snapshot_liq_imbalance_5m", "(short_liq_usd - long_liq_usd)/(short_liq_usd + long_liq_usd) over the provider 5m liquidation window", "get_market_snapshot.liquidations_5m", "float", "ratio [-1,1]", "5m window", "1 snapshot", "None", "CONFIRMED", "snapshot"),
    ("price_context_ret_5", "return over last 5 closed Bars from Binance klines", "binance klines", "float", "fraction", "5m bars", "6 bars", "None", "CONFIRMED", "price_context"),
    ("price_context_ret_10", "return over last 10 closed Bars from Binance klines", "binance klines", "float", "fraction", "5m bars", "11 bars", "None", "CONFIRMED", "price_context"),
    ("price_context_ret_20", "return over last 20 closed Bars from Binance klines", "binance klines", "float", "fraction", "5m bars", "21 bars", "None", "CONFIRMED", "price_context"),
    ("price_context_ret_60", "return over last 60 closed Bars from Binance klines", "binance klines", "float", "fraction", "5m bars", "61 bars", "None", "CONFIRMED", "price_context"),
    ("price_context_atr_14", "ATR(14) in quote price from Binance candles", "binance klines", "float", "quote price", "5m bars", "15 bars", "None", "CONFIRMED", "price_context"),
    ("price_context_realized_vol_20", "rolling realized volatility over 20 bars from Binance candles", "binance klines", "float", "volatility", "5m bars", "21 bars", "None", "PROXY", "price_context"),
    ("price_context_vwap_dev_bps", "(close - session VWAP)/VWAP*10000 from Binance candles", "binance klines", "float", "bps", "5m bars", "1 bar", "None", "PROXY", "price_context"),
    ("price_context_poc", "point of control of Binance candle volume profile; model estimate", "binance klines", "float", "quote price", "5m bars", "20 bars", "None", "PROXY", "price_context"),
    ("price_context_vah", "value area high of Binance candle volume profile; model estimate", "binance klines", "float", "quote price", "5m bars", "20 bars", "None", "PROXY", "price_context"),
    ("price_context_val", "value area low of Binance candle volume profile; model estimate", "binance klines", "float", "quote price", "5m bars", "20 bars", "None", "PROXY", "price_context"),
    ("mtf_bull_count", "count of higher timeframes with BULL direction from closed candle resampling", "binance klines", "int", "count", "5m/15m/1h/4h", "25 bars per TF", "None", "PROXY", "price_context"),
    ("mtf_bear_count", "count of higher timeframes with BEAR direction from closed candle resampling", "binance klines", "int", "count", "5m/15m/1h/4h", "25 bars per TF", "None", "PROXY", "price_context"),
    ("mtf_conflict", "true when higher-timeframe trend directions disagree", "binance klines", "bool", "flag", "5m/15m/1h/4h", "25 bars per TF", "None", "PROXY", "price_context"),
]
for _spec in _CATALOG_EXTRA:
    FEATURE_CATALOG.setdefault(_spec[0], _catalog_entry(*_spec))
for _w in ("1m", "5m", "15m", "60m"):
    FEATURE_CATALOG.setdefault(f"spot_perp_delta_imbalance_{_w}", _catalog_entry(
        f"spot_perp_delta_imbalance_{_w}", "(perp_delta_usd - spot_delta_usd)/(|spot_delta_usd|+|perp_delta_usd|)",
        f"get_spot_perp_flow.windows.{_w}", "float", "ratio [-1,1]", _w, "1 snapshot", "None", "CONFIRMED", "spot_perp_flow"))
    FEATURE_CATALOG.setdefault(f"spot_perp_leader_{_w}", _catalog_entry(
        f"spot_perp_leader_{_w}", "provider leader field (spot or perp)", f"get_spot_perp_flow.windows.{_w}.leader",
        "str", "category", _w, "1 snapshot", "None", "CONFIRMED", "spot_perp_flow"))
    FEATURE_CATALOG.setdefault(f"spot_perp_agreement_{_w}", _catalog_entry(
        f"spot_perp_agreement_{_w}", "provider agreement field", f"get_spot_perp_flow.windows.{_w}.agreement",
        "str", "category", _w, "1 snapshot", "None", "CONFIRMED", "spot_perp_flow"))
    FEATURE_CATALOG.setdefault(f"spot_perp_volume_usd_{_w}", _catalog_entry(
        f"spot_perp_volume_usd_{_w}", "spot_volume_usd + perp_volume_usd", f"get_spot_perp_flow.windows.{_w}",
        "float", "USD", _w, "1 snapshot", "None", "CONFIRMED", "spot_perp_flow"))
for _k in ("spot_cvd_usd", "perp_cvd_usd", "spot_volume_usd", "perp_volume_usd"):
    FEATURE_CATALOG.setdefault(f"spot_perp_total_{_k}", _catalog_entry(
        f"spot_perp_total_{_k}", f"provider totals.{_k} parsed to USD", f"get_spot_perp_flow.totals.{_k}",
        "float", "USD", "session", "1 snapshot", "None", "CONFIRMED", "spot_perp_flow"))


# ---------------------------------------------------------------- helpers
def _f(v: Any) -> float | None:
    """Finite float or None (rejects bool, NaN, Inf and non-numeric)."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        fv = float(v)
        return fv if math.isfinite(fv) else None
    if isinstance(v, str):
        s = v.strip().replace(",", "")
        if not s:
            return None
        try:
            fv = float(s)
        except ValueError:
            return None
        return fv if math.isfinite(fv) else None
    return None


def _money(v: Any) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        fv = float(v)
        return fv if math.isfinite(fv) else None
    if not isinstance(v, str):
        return None
    s = v.strip().replace("$", "").replace(",", "")
    mult = 1.0
    if s.endswith(("B", "b")):
        mult, s = 1e9, s[:-1]
    elif s.endswith(("M", "m")):
        mult, s = 1e6, s[:-1]
    elif s.endswith(("K", "k")):
        mult, s = 1e3, s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


def _div(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or b == 0:
        return None
    v = a / b
    return v if math.isfinite(v) else None


def _clamp(v: float | None, lo: float = -1.0, hi: float = 1.0) -> float | None:
    if v is None:
        return None
    return max(lo, min(hi, v))


def _rows(rows: Any, columns: Sequence[str] | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cols = list(columns or [])
    for r in rows or []:
        if isinstance(r, dict):
            out.append(r)
        elif isinstance(r, (list, tuple)):
            rec = {c: (r[i] if i < len(r) else None) for i, c in enumerate(cols)}
            out.append(rec)
    return out


def _ts_ms(v: Any) -> int | None:
    from ..providers.orderflow_mcp.normalizer import parse_timestamp_ms
    return parse_timestamp_ms(v)


def _slope(xs: Sequence[float]) -> float | None:
    if len(xs) < 2:
        return None
    s = q.linreg_slope(list(xs))
    return _f(s)


def _median(vals: Sequence[float]) -> float | None:
    sv = sorted(vals)
    if not sv:
        return None
    n = len(sv)
    return sv[n // 2] if n % 2 == 1 else (sv[n // 2 - 1] + sv[n // 2]) / 2.0


# ---------------------------------------------------------------- group extractors
def extract_flow_series(payload: dict) -> dict[str, Any]:
    """Features from get_flow_series bars (OHLC, buy/sell volume, delta, CVD, trades)."""
    feats: dict[str, Any] = {}
    bars = _rows(payload.get("bars"), payload.get("columns") or
                 ["time", "open", "high", "low", "close", "volume", "buy_vol", "sell_vol",
                  "delta", "cvd", "trades", "volume_z"])
    interval_s = _f(payload.get("interval_s")) or 60.0
    if not bars:
        return feats
    # All bars from the provider are returned oldest first; the last may still form.
    # For closing-price features we use all bars, but mark the last bar as forming only
    # for the MTF closed-bar resampler (handled in fusion / price_context).
    volumes = [_f(b.get("volume")) for b in bars]
    buys = [_f(b.get("buy_vol")) for b in bars]
    sells = [_f(b.get("sell_vol")) for b in bars]
    deltas = [_f(b.get("delta")) for b in bars]
    cvds = [_f(b.get("cvd")) for b in bars]
    closes = [_f(b.get("close")) for b in bars]
    highs = [_f(b.get("high")) for b in bars]
    lows = [_f(b.get("low")) for b in bars]
    opens = [_f(b.get("open")) for b in bars]
    trades = [_f(b.get("trades")) for b in bars]
    valid_vol = [v for v in volumes if v is not None]
    bv = [v for v in buys if v is not None]
    sv = [v for v in sells if v is not None]
    if bv:
        feats["buy_volume"] = round(sum(bv), 6)
    if sv:
        feats["sell_volume"] = round(sum(sv), 6)
    if bv and sv:
        delta = sum(bv) - sum(sv)
        tot = sum(bv) + sum(sv)
        feats["volume_delta"] = round(delta, 6)
        feats["volume_imbalance"] = round(_clamp(_div(delta, tot), -1, 1), 6)
        feats["aggressive_buy_sell_pressure"] = feats["volume_imbalance"]
        feats["bid_ask_volume_ratio"] = round(_div(sum(bv), sum(sv)), 6) if sum(sv) > 0 else None
    if cvds and cvds[-1] is not None:
        feats["cvd"] = round(cvds[-1], 6)
    elif _f(payload.get("session_cvd")) is not None:
        feats["cvd"] = round(float(payload["session_cvd"]), 6)

    cvd_clean = [c for c in cvds if c is not None]
    mean_vol = _div(sum(valid_vol), len(valid_vol)) if valid_vol else None
    if len(cvd_clean) >= 3:
        sl = _slope(cvd_clean)
        if sl is not None:
            feats["cvd_slope"] = round(sl, 6)
            if mean_vol and mean_vol > 0:
                feats["cvd_slope_norm"] = round(sl / mean_vol, 6)
        if len(cvd_clean) >= 4 and mean_vol and mean_vol > 0:
            half = len(cvd_clean) // 2
            s1 = _slope(cvd_clean[:half])
            s2 = _slope(cvd_clean[half:])
            if s1 is not None and s2 is not None:
                feats["cvd_acceleration"] = round((s2 - s1) / mean_vol, 6)
        if mean_vol and mean_vol > 0:
            feats["orderflow_momentum"] = round(
                0.5 * (feats.get("volume_imbalance") or 0.0)
                + 0.5 * ((cvd_clean[-1] - cvd_clean[0]) / mean_vol), 6)

    # Delta divergence: compare price and CVD change over the last <=10 bars.
    if len(bars) >= 3:
        k = min(10, len(bars))
        c0, c1 = closes[-k], closes[-1]
        cv0, cv1 = cvds[-k], cvds[-1]
        if None not in (c0, c1, cv0, cv1) and c0 > 0:
            pret = c1 / c0 - 1.0
            dcvd = cv1 - cv0
            if pret > 1e-4 and dcvd < 0:
                feats["delta_divergence"] = -1
            elif pret < -1e-4 and dcvd > 0:
                feats["delta_divergence"] = 1
            else:
                feats["delta_divergence"] = 0

    trades_clean = [t for t in trades if t is not None]
    if trades_clean:
        feats["trade_intensity"] = round(sum(trades_clean) / max(len(bars) * interval_s, 1e-9), 6)

    # Realized vol / ATR / VWAP from flow-series bars (proxy price context).
    closes_clean = [c for c in closes if c is not None and c > 0]
    if len(closes_clean) >= 10:
        rets = fe.log_returns(closes_clean)
        rv = fe.rolling_volatility(rets, min(20, len(rets)))
        bars_per_year = 365.0 * 24.0 * 60.0 / max(interval_s / 60.0, 1e-9)
        if rv is not None:
            feats["realized_vol_bars"] = round(rv * math.sqrt(bars_per_year), 6)
        if len(rets) >= 30:
            short = fe.rolling_volatility(rets[-10:], 10)
            long = fe.rolling_volatility(rets[-min(60, len(rets)):], min(60, len(rets)))
            if short is not None and long:
                feats["realized_vol_ratio"] = round(short / long, 6)
    if len(bars) >= 15 and all(x is not None for x in (highs, lows, closes)):
        atr_v = q.atr([h for h in highs if h is not None], [l for l in lows if l is not None],
                      [c for c in closes if c is not None], 14)
        if atr_v is not None:
            feats["atr_14_bars"] = round(atr_v, 6)
    if closes_clean and valid_vol:
        n = min(len(closes_clean), len(valid_vol))
        tps = [(highs[i] + lows[i] + closes[i]) / 3.0
               for i in range(len(bars) - n, len(bars))
               if highs[i] is not None and lows[i] is not None and closes[i] is not None]
        vols = [v for v in volumes[-n:] if v is not None]
        if len(tps) == len(vols) and sum(vols) > 0:
            vwap_v = sum(p * v for p, v in zip(tps, vols)) / sum(vols)
            feats["session_vwap"] = round(vwap_v, 6)
            if closes[-1] is not None and vwap_v > 0:
                feats["session_vwap_dev_bps"] = round((closes[-1] - vwap_v) / vwap_v * 10_000.0, 4)
    if highs[-1] is not None and lows[-1] is not None and closes[-1] is not None and closes[-1] > 0:
        feats["range_bps"] = round((highs[-1] - lows[-1]) / closes[-1] * 10_000.0, 4)
        feats["volume_z_latest"] = _f(bars[-1].get("volume_z"))

    # Inferred proxies from the latest bar (never presented as confirmed facts).
    if len(closes_clean) >= 2 and opens[-1] is not None and closes[-1] is not None:
        o, c, h, l = opens[-1], closes[-1], highs[-1], lows[-1]
        d_last = _f(bars[-1].get("delta"))
        v_last = _f(bars[-1].get("volume"))
        if None not in (o, c, h, l, d_last, v_last) and v_last > 0 and (h - l) > 0:
            delta_norm = abs(d_last) / v_last
            efficiency = abs(c - o) / (h - l)
            feats["absorption_proxy"] = round(_clamp(delta_norm * max(0.0, 1.0 - efficiency), 0, 1), 6)
            # Exhaustion: strong net delta but small net price progress vs recent range.
            k = min(5, len(bars) - 1)
            prev = bars[-1 - k] if k >= 1 else None
            if prev is not None and prev.get("close") is not None and prev["close"] > 0 and cvds[-1] is not None and cvds[-1 - k] is not None:
                move_bps = abs(c / float(prev["close"]) - 1.0) * 10_000.0
                cvd_norm = abs(cvds[-1] - cvds[-1 - k]) / max(v_last * k, 1e-9)
                ref_bps = max((feats.get("range_bps") or 10.0) * k * 0.5, 1.0)
                feats["exhaustion_proxy"] = round(_clamp(cvd_norm * max(0.0, 1.0 - move_bps / ref_bps), 0, 1), 6)
    # Liquidity sweep evidence: pierce previous N-bar extreme and close back inside.
    if len(bars) >= 6 and None not in (highs[-1], lows[-1], closes[-1]):
        k = min(10, len(bars) - 1)
        prior = bars[-1 - k:-1]
        prior_hi = max((_f(b.get("high")) or -1e99) for b in prior)
        prior_lo = min((_f(b.get("low")) or 1e99) for b in prior)
        h1, l1, c1 = highs[-1], lows[-1], closes[-1]
        sweep = 0.0
        if l1 < prior_lo and c1 > prior_lo:
            sweep = min(1.0, (prior_lo - l1) / max(prior_lo * 0.001, 1e-9)) * 0.5 + 0.5
            if c1 > prior_lo:
                sweep = max(sweep, 0.5)
        elif h1 > prior_hi and c1 < prior_hi:
            sweep = -(min(1.0, (h1 - prior_hi) / max(prior_hi * 0.001, 1e-9)) * 0.5 + 0.5)
            sweep = min(sweep, -0.5)
        feats["liquidity_sweep_evidence"] = round(sweep, 4)
    # Breakout direction of the latest bar vs prior N-bar high/low (closed bars).
    if len(bars) >= 6 and closes[-1] is not None and highs[-1] is not None and lows[-1] is not None:
        k = min(20, len(bars) - 1)
        prior = bars[-1 - k:-1]
        ph = max((_f(b.get("high")) for b in prior if _f(b.get("high")) is not None), default=None)
        pl = min((_f(b.get("low")) for b in prior if _f(b.get("low")) is not None), default=None)
        if ph is not None and pl is not None:
            if closes[-1] > ph:
                feats["flow_breakout_direction"] = 1
            elif closes[-1] < pl:
                feats["flow_breakout_direction"] = -1
            else:
                feats["flow_breakout_direction"] = 0
            if closes[-1] > 0:
                feats["prior_range_bps"] = round((ph - pl) / closes[-1] * 10_000.0, 4)
    # Multi-horizon alignment within flow bars (1m-based; not a replacement for MTF).
    if len(closes_clean) >= 11:
        rets = fe.multi_horizon_returns(closes_clean, (1, 3, 5, 10))
        vals = [v for k, v in rets.items() if v is not None]
        if len(vals) >= 3:
            if all(v > 0 for v in vals):
                feats["horizon_alignment"] = "ALIGNED_BULL"
            elif all(v < 0 for v in vals):
                feats["horizon_alignment"] = "ALIGNED_BEAR"
            elif sum(1 for v in vals if v > 0) == sum(1 for v in vals if v < 0):
                feats["horizon_alignment"] = "NEUTRAL"
            else:
                feats["horizon_alignment"] = "CONFLICTING"
    return feats


def extract_footprint(payload: dict) -> dict[str, Any]:
    feats: dict[str, Any] = {}
    candles = payload.get("candles") or []
    last = candles[-1] if candles and isinstance(candles[-1], dict) else {}
    if not last:
        return feats
    rows = last.get("rows") or []
    row_cols = payload.get("row_columns") or ["price_low", "bid_vol", "ask_vol", "delta", "trades", "imbalance"]
    recs = _rows(rows, row_cols)
    imb_max = None
    imb_signed = None
    for r in recs:
        bidv = _f(r.get("bid_vol")) if r.get("bid_vol") is not None else _f(r.get("bid_vol(sells)"))
        askv = _f(r.get("ask_vol")) if r.get("ask_vol") is not None else _f(r.get("ask_vol(buys)"))
        if bidv is None or askv is None or (bidv + askv) <= 0:
            continue
        v = (askv - bidv) / (askv + bidv)
        if imb_max is None or abs(v) > abs(imb_max):
            imb_max = v
            imb_signed = v
    if imb_max is not None:
        feats["footprint_price_level_imbalance"] = round(imb_signed, 6)
    stacked = last.get("stacked_imbalances") or []
    feats["stacked_imbalance_count"] = len(stacked)
    if last.get("delta") is not None:
        feats["footprint_delta"] = _f(last.get("delta"))
    if last.get("cvd") is not None:
        feats["footprint_cvd"] = _f(last.get("cvd"))
    if last.get("poc") is not None:
        feats["footprint_poc"] = _f(last.get("poc"))
    return feats


def extract_orderbook(payload: dict, prev_payload: dict | None = None,
                      *, price: float | None = None) -> dict[str, Any]:
    feats: dict[str, Any] = {}
    warnings: list[str] = []
    bids = _rows(payload.get("bids"), payload.get("columns") or ["price", "size", "cumulative_size"])
    asks = _rows(payload.get("asks"), payload.get("columns") or ["price", "size", "cumulative_size"])
    mid = _f(payload.get("mid"))
    spread_bps = _f(payload.get("spread_bps"))
    crossed = bool(payload.get("cross_venue_crossed", False))
    bid_px = [(_f(r.get("price")), _f(r.get("size"))) for r in bids]
    ask_px = [(_f(r.get("price")), _f(r.get("size"))) for r in asks]
    bid_px = [(p, s) for p, s in bid_px if p is not None and s is not None and s >= 0]
    ask_px = [(p, s) for p, s in ask_px if p is not None and s is not None and s >= 0]
    best_bid = max((p for p, _ in bid_px), default=None)
    best_ask = min((p for p, _ in ask_px), default=None)
    if best_bid is not None and best_ask is not None and best_bid >= best_ask:
        crossed = True
    if mid is None and best_bid is not None and best_ask is not None and not crossed:
        mid = (best_bid + best_ask) / 2.0
    if mid is not None:
        feats["orderbook_mid"] = round(mid, 6)
    if spread_bps is not None:
        feats["spread_bps"] = spread_bps
        if mid is not None:
            feats["spread_abs"] = round(mid * spread_bps / 10_000.0, 6)
    feats["book_crossed"] = bool(crossed)
    if crossed:
        warnings.append("BOOK_CROSSED_AGGREGATED_VENUES")

    obi_top = _f(payload.get("obi"))
    if obi_top is None and bid_px and ask_px and best_bid is not None and best_ask is not None:
        b_size = next((s for p, s in bid_px if p == best_bid), 0.0)
        a_size = next((s for p, s in ask_px if p == best_ask), 0.0)
        if (b_size + a_size) > 0:
            obi_top = (b_size - a_size) / (b_size + a_size)
    if obi_top is not None:
        feats["obi_top"] = round(_clamp(obi_top, -1, 1), 6)

    bands = _rows(payload.get("depth_bands"), None)
    band_vals: list[tuple[float, float]] = []
    for b in bands:
        bp = _f(b.get("band_pct"))
        imb = _f(b.get("imbalance"))
        if imb is None:
            bs, as_ = _f(b.get("bid_size")), _f(b.get("ask_size"))
            if bs is not None and as_ is not None and (bs + as_) > 0:
                imb = (bs - as_) / (bs + as_)
        if bp is not None and imb is not None:
            band_vals.append((bp, imb))
    if band_vals:
        multi = [imb for bp, imb in band_vals if bp <= 1.0 + 1e-9]
        if multi:
            feats["obi_multi"] = round(sum(multi) / len(multi), 6)
        wsum = sum(1.0 / (1.0 + bp * 10.0) for bp, _ in band_vals)
        if wsum > 0:
            feats["weighted_obi"] = round(sum(w * imb for bp, imb in band_vals for w in [1.0 / (1.0 + bp * 10.0)]) / wsum, 6)
        b01 = next((imb for bp, imb in band_vals if abs(bp - 0.1) < 1e-6), None)
        if b01 is not None:
            feats["depth_imbalance"] = round(b01, 6)
    if feats.get("obi_top") is not None and feats.get("weighted_obi") is not None:
        feats["book_pressure"] = round(_clamp(0.5 * feats["obi_top"] + 0.5 * feats["weighted_obi"], -1, 1), 6)
    if bid_px and ask_px and not crossed and best_bid is not None and best_ask is not None:
        b_size = next((s for p, s in bid_px if p == best_bid), None)
        a_size = next((s for p, s in ask_px if p == best_ask), None)
        if b_size is not None and a_size is not None and (b_size + a_size) > 0:
            feats["microprice"] = round((best_bid * a_size + best_ask * b_size) / (b_size + a_size), 6)
            if mid:
                feats["microprice_dev_bps"] = round((feats["microprice"] - mid) / mid * 10_000.0, 4)
    bid_sizes = [s for _, s in bid_px]
    ask_sizes = [s for _, s in ask_px]
    depth_sizes = bid_sizes + ask_sizes
    if depth_sizes and max(depth_sizes) > 0:
        top_b = max(bid_sizes) if bid_sizes else 0.0
        top_a = max(ask_sizes) if ask_sizes else 0.0
        feats["depth_concentration"] = round((top_b + top_a) / sum(depth_sizes), 6)
    walls = _rows(payload.get("walls"), None)
    wall_sizes = [_f(w.get("size")) for w in walls]
    wall_sizes = [w for w in wall_sizes if w is not None and w > 0]
    wall_dists = [abs(_f(w.get("distance_bps"))) for w in walls if _f(w.get("distance_bps")) is not None]
    if wall_dists:
        feats["liquidity_wall_distance_bps"] = round(min(wall_dists), 4)
    if wall_sizes and sum(wall_sizes) > 0:
        feats["liquidity_concentration"] = round(max(wall_sizes) / sum(wall_sizes), 6)

    # Snapshot-to-snapshot update / instability / liquidity change.
    if isinstance(prev_payload, dict):
        prev_mid = _f(prev_payload.get("mid"))
        prev_obi = _f(prev_payload.get("obi"))
        ts_now, ts_prev = _ts_ms(payload.get("as_of")), _ts_ms(prev_payload.get("as_of"))
        if ts_now is not None and ts_prev is not None and ts_now > ts_prev:
            feats["book_update_rate_hz"] = round(1000.0 / (ts_now - ts_prev), 6)
        if feats.get("obi_top") is not None and prev_obi is not None:
            inst = abs(feats["obi_top"] - prev_obi)
            if mid and prev_mid and prev_mid > 0:
                inst += abs(mid / prev_mid - 1.0) * 10_000.0 / 100.0
            feats["book_instability"] = round(inst, 6)
        def _band_total(p: dict) -> float | None:
            for b in _rows(p.get("depth_bands"), None):
                if _f(b.get("band_pct")) == 0.1:
                    bs, as_ = _f(b.get("bid_size")), _f(b.get("ask_size"))
                    if bs is not None and as_ is not None:
                        return bs + as_
            return None
        d_now, d_prev = _band_total(payload), _band_total(prev_payload)
        if d_now is not None and d_prev is not None and d_prev > 0:
            feats["liquidity_change_rate"] = round((d_now - d_prev) / d_prev, 6)
    return feats


def extract_volume_profile(payload: dict, prev_payload: dict | None = None,
                           *, price: float | None = None) -> dict[str, Any]:
    feats: dict[str, Any] = {}
    poc, vah, val = _f(payload.get("poc")), _f(payload.get("vah")), _f(payload.get("val"))
    if poc is not None:
        feats["poc"] = poc
        feats["developing_poc"] = poc
    if vah is not None:
        feats["vah"] = vah
    if val is not None:
        feats["val"] = val
    if payload.get("value_area_pct") is not None:
        feats["value_area_pct"] = _f(payload.get("value_area_pct"))
    rows = _rows(payload.get("rows"), payload.get("columns") or
                 ["price_low", "volume", "buy_vol", "sell_vol", "delta", "pct_of_max"])
    vols = [v for v in (_f(r.get("volume")) for r in rows) if v is not None]
    if vols and sum(vols) > 0:
        tot = sum(vols)
        feats["volume_distribution_hhi"] = round(sum((v / tot) ** 2 for v in vols), 6)
    if rows:
        low = 0
        for r in rows:
            pm = _f(r.get("pct_of_max"))
            if pm is not None and pm < 20.0:
                low += 1
        feats["low_volume_node_count"] = low
    hvn = payload.get("high_volume_nodes") or []
    feats["high_volume_node_count"] = len(hvn)
    if prev_payload is not None:
        prev_poc = _f(prev_payload.get("poc"))
        ref = price or _f(payload.get("mid")) or poc
        if prev_poc is not None and poc is not None and ref and ref > 0:
            feats["poc_migration_bps"] = round((poc - prev_poc) / ref * 10_000.0, 4)
    if price is not None and price > 0:
        if poc is not None:
            feats["distance_from_poc_bps"] = round((price - poc) / price * 10_000.0, 4)
        if vah is not None:
            feats["distance_from_vah_bps"] = round((price - vah) / price * 10_000.0, 4)
        if val is not None:
            feats["distance_from_val_bps"] = round((price - val) / price * 10_000.0, 4)
        if val is not None and vah is not None:
            if price > vah:
                feats["va_position"] = "ABOVE_VAH"
                feats["volume_acceptance_evidence"] = "REJECTION_CANDIDATE_ABOVE_VAH"
            elif price < val:
                feats["va_position"] = "BELOW_VAL"
                feats["volume_acceptance_evidence"] = "REJECTION_CANDIDATE_BELOW_VAL"
            else:
                feats["va_position"] = "INSIDE_VA"
                feats["volume_acceptance_evidence"] = "ACCEPTANCE_INSIDE_VA"
    return feats


def extract_derivatives(payload: dict, prev_payload: dict | None = None,
                        *, spot_perp: dict | None = None, liquidations: dict | None = None,
                        liq_levels: dict | None = None, price_change_pct: float | None = None) -> dict[str, Any]:
    feats: dict[str, Any] = {}
    agg = payload.get("aggregate") if isinstance(payload.get("aggregate"), dict) else {}
    if not agg and isinstance(payload.get("derivatives"), dict):
        agg = payload["derivatives"]
    for key, name in (("open_interest", "open_interest"), ("funding_8h_pct", "funding_8h_pct"),
                      ("basis_bps", "basis_bps"), ("mark", "derivatives_mark"),
                      ("index", "derivatives_index"), ("open_interest_usd", "open_interest_usd_usd")):
        v = _money(agg.get(key)) if key == "open_interest_usd" else _f(agg.get(key))
        if v is not None:
            feats[name] = v
    oi_rows = payload.get("oi_changes") or []
    oi_map: dict[int, dict] = {}
    for r in oi_rows:
        if not isinstance(r, dict):
            continue
        w = _f(r.get("window_m"))
        if w is not None:
            oi_map[int(w)] = r
    chosen = oi_map.get(5) or (oi_map.get(1) if oi_map else None)
    if chosen is not None:
        oc = _f(chosen.get("oi_change_pct"))
        if oc is not None:
            feats["oi_change_pct"] = oc
        if chosen.get("regime"):
            feats["oi_regime_provider"] = str(chosen.get("regime"))
        if price_change_pct is None:
            price_change_pct = _f(chosen.get("price_change_pct"))
        if price_change_pct is not None:
            feats["derivatives_price_change_pct"] = price_change_pct
    if "oi_change_pct" not in feats and payload.get("oi_history"):
        hist = _rows(payload.get("oi_history"), payload.get("oi_history_columns") or ["minute", "open_interest", "price"])
        ois = [_f(r.get("open_interest")) for r in hist if _f(r.get("open_interest")) is not None]
        if len(ois) >= 2 and ois[0] > 0:
            feats["oi_change_pct"] = round((ois[-1] - ois[0]) / ois[0] * 100.0, 6)
    if prev_payload is not None:
        prev_agg = prev_payload.get("aggregate") if isinstance(prev_payload.get("aggregate"), dict) else {}
        f_now, f_prev = _f(agg.get("funding_8h_pct")), _f(prev_agg.get("funding_8h_pct"))
        if f_now is not None and f_prev is not None:
            feats["funding_change"] = round(f_now - f_prev, 8)
    # Positioning regime from price and OI changes (5m window, percent thresholds 0.01).
    oi_c = feats.get("oi_change_pct")
    if oi_c is not None and price_change_pct is not None:
        if oi_c > 0.01 and price_change_pct > 0:
            feats["derivatives_positioning_regime"] = "LONG_BUILDUP"
        elif oi_c > 0.01 and price_change_pct < 0:
            feats["derivatives_positioning_regime"] = "SHORT_BUILDUP"
        elif oi_c < -0.01 and price_change_pct > 0:
            feats["derivatives_positioning_regime"] = "SHORT_COVERING"
        elif oi_c < -0.01 and price_change_pct < 0:
            feats["derivatives_positioning_regime"] = "LONG_UNWINDING"
        else:
            feats["derivatives_positioning_regime"] = "NEUTRAL"
    # Spot-perp flow summary
    if isinstance(spot_perp, dict):
        w5 = (spot_perp.get("windows") or {}).get("5m") or {}
        if isinstance(w5, dict):
            sd, pd_ = _f(w5.get("spot_delta_usd")), _f(w5.get("perp_delta_usd"))
            if sd is not None and pd_ is not None and (abs(sd) + abs(pd_)) > 0:
                feats["spot_perp_divergence"] = round(_clamp((pd_ - sd) / (abs(sd) + abs(pd_)), -1, 1), 6)
            if w5.get("leader"):
                feats["spot_perp_leader"] = str(w5.get("leader"))
            if w5.get("agreement"):
                feats["spot_perp_agreement"] = str(w5.get("agreement"))
    if isinstance(liquidations, dict):
        sm = liquidations.get("summary") if isinstance(liquidations.get("summary"), dict) else {}
        lng = _money(sm.get("long_liquidated_usd"))
        sht = _money(sm.get("short_liquidated_usd"))
        if lng is not None and sht is not None:
            feats["liquidation_volume_usd"] = round(lng + sht, 2)
            if lng + sht > 0:
                feats["long_short_liquidation_imbalance"] = round(_clamp((sht - lng) / (sht + lng), -1, 1), 6)
        if "cascade_now" in sm:
            feats["liquidation_cascade_now"] = bool(sm.get("cascade_now"))
    if isinstance(liq_levels, dict):
        tot = liq_levels.get("totals") if isinstance(liq_levels.get("totals"), dict) else {}
        la, sa = _money(tot.get("longs_at_risk_usd")), _money(tot.get("shorts_at_risk_usd"))
        if la is not None and sa is not None and la + sa > 0:
            feats["liquidation_risk_imbalance"] = round(_clamp((sa - la) / (sa + la), -1, 1), 6)
            feats["longs_at_risk_usd"] = round(la, 2)
            feats["shorts_at_risk_usd"] = round(sa, 2)
    return feats


def extract_liquidity_heatmap(payload: dict) -> dict[str, Any]:
    feats: dict[str, Any] = {}
    mid = _f(payload.get("mid"))
    walls = _rows(payload.get("persistent_walls"), None)
    feats["persistent_wall_count"] = len(walls)
    dists: list[tuple[float, dict]] = []
    for w in walls:
        p = _f(w.get("price"))
        if p is not None and mid and mid > 0:
            dists.append((abs(p - mid) / mid * 10_000.0, w))
    if dists:
        d, w = min(dists, key=lambda t: t[0])
        feats["persistent_wall_distance_bps"] = round(d, 4)
        if w.get("side"):
            feats["persistent_wall_side"] = str(w.get("side"))
    return feats


def extract_venue_comparison(payload: dict) -> dict[str, Any]:
    feats: dict[str, Any] = {}
    venues = _rows(payload.get("venues"), payload.get("columns") or
                   ["venue", "last", "premium_bps", "volume_60s", "share_pct", "delta_60s", "lead_ms", "lead_corr"])
    prems = [(v.get("venue"), _f(v.get("premium_bps"))) for v in venues]
    prems = [(n, p) for n, p in prems if p is not None]
    if prems:
        feats["cross_venue_divergence_bps"] = round(max(p for _, p in prems) - min(p for _, p in prems), 4)
        feats["cross_venue_max_premium_bps"] = round(max(p for _, p in prems), 4)
        feats["cross_venue_min_premium_bps"] = round(min(p for _, p in prems), 4)
        lead = payload.get("leader")
        if not lead:
            lead = max(prems, key=lambda t: t[1])[0]
        feats["cross_venue_leader_venue"] = str(lead)
        feats["venue_count"] = len(venues)
        # Signed divergence: leader premium relative to median premium.
        med = _median([p for _, p in prems])
        if med is not None:
            lead_prem = next((p for n, p in prems if n == lead), None)
            if lead_prem is not None:
                feats["cross_venue_leader_premium_bps"] = round(lead_prem - med, 4)
    return feats


def extract_microstructure(payload: dict, *, price: float | None = None) -> dict[str, Any]:
    feats: dict[str, Any] = {}
    events = _rows(payload.get("events"), None)
    abs_n = sum(1 for e in events if str(e.get("kind")).lower() == "absorption")
    ice_n = sum(1 for e in events if str(e.get("kind")).lower() == "iceberg")
    if payload.get("count") is not None:
        feats["micro_event_count"] = int(_f(payload.get("count")) or 0)
    if "events" in payload:
        feats["absorption_event_count"] = abs_n
        feats["iceberg_event_count"] = ice_n
    # Latest absorption side and nearest event distance
    abs_events = [e for e in events if str(e.get("kind")).lower() == "absorption"]
    if abs_events:
        last = abs_events[0]
        side = str(last.get("side") or "").lower()
        if side in ("bid", "ask"):
            feats["micro_absorption_side"] = side
        ep = _f(last.get("price"))
        if ep is not None and price and price > 0:
            feats["micro_event_distance_bps"] = round((ep - price) / price * 10_000.0, 4)
    feats["micro_inferred"] = True
    return feats


def extract_spot_perp_flow(payload: dict) -> dict[str, Any]:
    """Spot vs perp flow windows from get_spot_perp_flow (kept as its own group)."""
    feats: dict[str, Any] = {}
    windows = payload.get("windows") if isinstance(payload.get("windows"), dict) else {}
    for key in ("1m", "5m", "15m", "60m"):
        w = windows.get(key) if isinstance(windows.get(key), dict) else {}
        sd = _money(w.get("spot_delta_usd")) if w.get("spot_delta_usd") is not None else _f(w.get("spot_delta_usd"))
        pd_ = _money(w.get("perp_delta_usd")) if w.get("perp_delta_usd") is not None else _f(w.get("perp_delta_usd"))
        if sd is not None and pd_ is not None and (abs(sd) + abs(pd_)) > 0:
            feats[f"spot_perp_delta_imbalance_{key}"] = round(_clamp((pd_ - sd) / (abs(sd) + abs(pd_)), -1, 1), 6)
        if w.get("leader"):
            feats[f"spot_perp_leader_{key}"] = str(w.get("leader"))
        if w.get("agreement"):
            feats[f"spot_perp_agreement_{key}"] = str(w.get("agreement"))
        sv, pv = _f(w.get("spot_volume_usd")), _f(w.get("perp_volume_usd"))
        if sv is not None and pv is not None:
            feats[f"spot_perp_volume_usd_{key}"] = round(sv + pv, 2)
    totals = payload.get("totals") if isinstance(payload.get("totals"), dict) else {}
    for key in ("spot_cvd_usd", "perp_cvd_usd", "spot_volume_usd", "perp_volume_usd"):
        v = _money(totals.get(key)) if totals.get(key) is not None else _f(totals.get(key))
        if v is not None:
            feats[f"spot_perp_total_{key}"] = round(v, 2)
    if payload.get("reading"):
        feats["spot_perp_reading"] = str(payload.get("reading"))[:240]
    return feats


def extract_trades(trades: Iterable[dict]) -> dict[str, Any]:
    """Trade tape features. Accepts flat rows, provider get_trades payloads, or store TRADE payloads."""
    feats: dict[str, Any] = {}
    clean = []
    rows: Iterable[Any] = trades or []
    for t in rows:
        if not isinstance(t, dict):
            continue
        # Provider get_trades raw object -> expand its trades rows.
        if isinstance(t.get("trades"), list):
            cols = t.get("columns") or ["time", "venue", "aggressor", "price", "qty", "notional_usd"]
            for rec in _rows(t.get("trades"), cols):
                tt = dict(rec)
                tt["exchange_ts_ms"] = _ts_ms(rec.get("time")) or t.get("exchange_ts_ms")
                tt["px"] = _f(rec.get("price"))
                px, qty = _f(rec.get("price")), _f(rec.get("qty"))
                if px is None or qty is None or px <= 0 or qty <= 0:
                    continue
                clean.append((tt, px, qty))
            continue
        px = _f(t.get("px") if t.get("px") is not None else t.get("price"))
        qty = _f(t.get("qty"))
        if px is None or qty is None or px <= 0 or qty <= 0:
            continue
        clean.append((t, px, qty))
    if not clean:
        return feats
    clean.sort(key=lambda x: (x[0].get("exchange_ts_ms") or 0))
    buys = sum(q for t, _, q in clean if str(t.get("aggressor") or "").upper() == "BUY")
    sells = sum(q for t, _, q in clean if str(t.get("aggressor") or "").upper() == "SELL")
    sizes = sorted(q for _, _, q in clean)
    feats["trade_count"] = len(clean)
    feats["trade_buy_volume"] = round(buys, 6)
    feats["trade_sell_volume"] = round(sells, 6)
    feats["trade_delta"] = round(buys - sells, 6)
    if buys + sells > 0:
        feats["trade_imbalance"] = round(_clamp((buys - sells) / (buys + sells), -1, 1), 6)
    feats["trade_size_mean"] = round(sum(sizes) / len(sizes), 6)
    med = _median(sizes)
    if med is not None:
        feats["trade_size_median"] = round(med, 6)
    feats["trade_size_p95"] = round(fe.quantile(sizes, 0.95) or sizes[-1], 6)
    feats["trade_size_max"] = round(sizes[-1], 6)
    ts = [int(t["exchange_ts_ms"]) for t, _, _ in clean if t.get("exchange_ts_ms") is not None]
    if len(ts) >= 2 and ts[-1] > ts[0]:
        feats["trade_tape_intensity"] = round(len(clean) / ((ts[-1] - ts[0]) / 1000.0), 6)
    return feats


def extract_big_trades(payload: dict) -> dict[str, Any]:
    feats: dict[str, Any] = {}
    sm = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    buy_usd, sell_usd = _money(sm.get("buy_usd")), _money(sm.get("sell_usd"))
    if buy_usd is not None and sell_usd is not None and (buy_usd + sell_usd) > 0:
        feats["big_trade_imbalance"] = round(_clamp((buy_usd - sell_usd) / (buy_usd + sell_usd), -1, 1), 6)
        feats["big_trade_notional_usd"] = round(buy_usd + sell_usd, 2)
    if sm.get("count") is not None:
        feats["big_trade_count"] = int(_f(sm.get("count")) or 0)
    if payload.get("window_minutes") is not None:
        feats["big_trade_window_minutes"] = _f(payload.get("window_minutes"))
    if payload.get("min_ratio") is not None:
        feats["big_trade_min_ratio"] = _f(payload.get("min_ratio"))
    return feats


def extract_snapshot(payload: dict) -> dict[str, Any]:
    feats: dict[str, Any] = {}
    price = payload.get("price") if isinstance(payload.get("price"), dict) else {}
    session = payload.get("session") if isinstance(payload.get("session"), dict) else {}
    flow = payload.get("flow") if isinstance(payload.get("flow"), dict) else {}
    vp = payload.get("volume_profile") if isinstance(payload.get("volume_profile"), dict) else {}
    ob = payload.get("order_book") if isinstance(payload.get("order_book"), dict) else {}
    deriv = payload.get("derivatives") if isinstance(payload.get("derivatives"), dict) else {}
    w5 = flow.get("last_5m") if isinstance(flow.get("last_5m"), dict) else {}
    for key, name in (("last", "snapshot_last"), ("mid", "snapshot_mid"), ("spread_bps", "snapshot_spread_bps")):
        v = _f(price.get(key))
        if v is not None:
            feats[name] = v
    for key, name in (("vwap", "snapshot_vwap"), ("delta", "snapshot_session_delta"),
                      ("buy_pct", "snapshot_buy_pct")):
        v = _f(session.get(key))
        if v is not None:
            feats[name] = v
    if feats.get("snapshot_mid") and feats.get("snapshot_vwap"):
        feats["snapshot_vwap_dev_bps"] = round((feats["snapshot_mid"] - feats["snapshot_vwap"]) / feats["snapshot_vwap"] * 10_000.0, 4)
    feats["snapshot_volume_z_1m"] = _f(flow.get("volume_z_1m"))
    feats["snapshot_realized_vol_5m_ann_pct"] = _f(flow.get("realized_vol_5m_ann_pct"))
    feats["snapshot_delta_5m"] = _f(w5.get("delta"))
    feats["snapshot_buy_pct_5m"] = _f(w5.get("buy_pct"))
    feats["snapshot_poc"] = _f(vp.get("poc"))
    feats["snapshot_vah"] = _f(vp.get("vah"))
    feats["snapshot_val"] = _f(vp.get("val"))
    feats["snapshot_obi"] = _f(ob.get("obi"))
    feats["snapshot_open_interest"] = _f(deriv.get("open_interest"))
    feats["snapshot_oi_change_5m_pct"] = _f(deriv.get("oi_change_5m_pct"))
    feats["snapshot_funding_8h_pct"] = _f(deriv.get("funding_8h_pct"))
    feats["snapshot_basis_bps"] = _f(deriv.get("basis_bps"))
    liq5 = payload.get("liquidations_5m") if isinstance(payload.get("liquidations_5m"), dict) else {}
    if liq5:
        lng, sht = _money(liq5.get("long_usd")), _money(liq5.get("short_usd"))
        if lng is not None and sht is not None and lng + sht > 0:
            feats["snapshot_liq_imbalance_5m"] = round(_clamp((sht - lng) / (sht + lng), -1, 1), 6)
    conns = payload.get("connections") or []
    live = sum(1 for c in conns if isinstance(c, dict) and str(c.get("status")).lower() == "live")
    feats["live_venues"] = live
    feats["venues_total"] = len(conns)
    if payload.get("stream_age_s") is not None:
        feats["stream_age_s"] = _f(payload.get("stream_age_s"))
    if "warming_up" in payload:
        feats["warming_up"] = bool(payload.get("warming_up"))
    return feats


def extract_scan_row(payload: dict) -> dict[str, Any]:
    feats: dict[str, Any] = {}
    # Raw scan_markets table: select the row for this symbol (or first) and map columns.
    if isinstance(payload.get("rows"), list) and payload.get("columns"):
        cols = payload.get("columns")
        recs = _rows(payload.get("rows"), cols)
        sym_hint = str(payload.get("symbol") or "").upper()
        sel = next((r for r in recs if str(r.get("symbol") or "").upper() == sym_hint), None)
        if sel is None and not sym_hint and recs:
            sel = recs[0]
        if sel is None:
            return feats
        payload = {**payload, **sel}
    for key, name in (("last", "scan_last"), ("change_5m_pct", "scan_change_5m_pct"),
                      ("delta_5m", "scan_delta_5m"), ("buy_pct_5m", "scan_buy_pct_5m"),
                      ("notional_5m_usd", "scan_notional_5m_usd"), ("volume_z_1m", "scan_volume_z_1m"),
                      ("sigma_from_vwap", "scan_sigma_from_vwap"), ("obi", "scan_obi"),
                      ("funding_8h_pct", "scan_funding_8h_pct"),
                      ("oi_change_5m_pct", "scan_oi_change_5m_pct"),
                      ("liquidations_5m_usd", "scan_liquidations_5m_usd"),
                      ("big_prints_5m", "scan_big_prints_5m"), ("stream_age_s", "stream_age_s")):
        if key in payload:
            feats[name] = _f(payload.get(key))
    if payload.get("ready") is not None:
        feats["scan_ready"] = bool(payload.get("ready"))
    if payload.get("oi_regime_5m"):
        feats["scan_oi_regime_5m"] = str(payload.get("oi_regime_5m"))
    if payload.get("live_venues"):
        feats["scan_live_venues"] = str(payload.get("live_venues"))
    return feats


def extract_liquidation_levels(payload: dict, *, price: float | None = None) -> dict[str, Any]:
    feats: dict[str, Any] = {}
    totals = payload.get("totals") if isinstance(payload.get("totals"), dict) else {}
    la, sa = _money(totals.get("longs_at_risk_usd")), _money(totals.get("shorts_at_risk_usd"))
    if la is not None and sa is not None and la + sa > 0:
        feats["liquidation_risk_imbalance"] = round(_clamp((sa - la) / (sa + la), -1, 1), 6)
        feats["longs_at_risk_usd"] = round(la, 2)
        feats["shorts_at_risk_usd"] = round(sa, 2)
    above = payload.get("short_levels_above") or []
    below = payload.get("long_levels_below") or []
    dists: list[float] = []
    for r in [above[0] if above else None, below[0] if below else None]:
        if isinstance(r, dict):
            d = _f(r.get("distance_pct"))
            if d is not None:
                dists.append(abs(d) * 100.0)
    if dists:
        feats["liquidation_cluster_nearest_bps"] = round(min(dists), 4)
    for key, name in (("magnet_above", "liquidation_magnet_above_distance_pct"),
                      ("magnet_below", "liquidation_magnet_below_distance_pct")):
        m = payload.get(key)
        if isinstance(m, dict) and m.get("distance_pct") is not None and m.get("notional") is not None:
            feats[name] = _f(m.get("distance_pct"))
            feats[name.replace("_distance_pct", "_notional_usd")] = _money(m.get("notional"))
    return feats


def extract_price_context(candles: Sequence[dict] | None, *, symbol: str = "BTCUSDT",
                          venue: str = "BINANCE", data_mode: str = "HISTORICAL",
                          timeframes: Sequence[str] = ("5m", "15m", "1h")) -> tuple[dict[str, Any], dict[str, Any]]:
    """Existing Binance candle features + MTF analysis (kept separate provenance)."""
    feats: dict[str, Any] = {}
    meta: dict[str, Any] = {"source": "binance_klines_context", "venue": venue}
    if not candles or len(candles) < 30:
        return feats, meta
    try:
        fv = fe.compute_feature_vector(candles, symbol=symbol, venue=venue, market_type="PERP_USDT",
                                       data_mode=data_mode, source="binance_klines_context")
        cf = fv.get("features") or {}
        feats["price_context_price"] = _f(cf.get("price"))
        feats["price_context_atr_14"] = _f(cf.get("atr_14"))
        feats["price_context_atr_pct"] = _f(cf.get("atr_pct"))
        feats["price_context_vol_ratio"] = _f(cf.get("vol_ratio"))
        feats["price_context_realized_vol_20"] = _f(cf.get("rolling_vol_20"))
        feats["price_context_vwap_dev_bps"] = _f(cf.get("vwap_dev_bps"))
        for k in ("ret_5", "ret_10", "ret_20", "ret_60"):
            if cf.get(k) is not None:
                feats[f"price_context_{k}"] = _f(cf.get(k))
        vp = cf.get("volume_profile") if isinstance(cf.get("volume_profile"), dict) else {}
        if vp:
            feats["price_context_poc"] = _f(vp.get("poc"))
            feats["price_context_vah"] = _f(vp.get("vah"))
            feats["price_context_val"] = _f(vp.get("val"))
    except Exception as exc:
        meta["feature_error"] = f"{type(exc).__name__}: {exc}"
    try:
        mtf = st.multi_timeframe_analysis(candles, timeframes=timeframes, symbol=symbol,
                                          venue=venue, data_mode=data_mode)
        if mtf.get("ok"):
            feats["mtf_alignment"] = mtf.get("alignment")
            tfs = mtf.get("timeframes") or {}
            feats["mtf_bull_count"] = sum(1 for v in tfs.values() if v.get("direction") == "BULL")
            feats["mtf_bear_count"] = sum(1 for v in tfs.values() if v.get("direction") == "BEAR")
            feats["mtf_conflict"] = bool(mtf.get("disagreements"))
            meta["mtf"] = {"alignment": mtf.get("alignment"), "timeframes": tfs,
                           "disagreements": mtf.get("disagreements"), "as_of_ts_ms": mtf.get("as_of_ts_ms")}
    except Exception as exc:
        meta["mtf_error"] = f"{type(exc).__name__}: {exc}"
    meta["bars"] = len(candles)
    return feats, meta


# ---------------------------------------------------------------- fusion
def _is_mcp_event(ev: dict) -> bool:
    et = str(ev.get("event_type") or "")
    src = str(ev.get("source") or "")
    if et not in MCP_EVENT_TYPES:
        return False
    if src in ("mcp_orderflow", "orderflow_mcp"):
        return True
    payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
    if payload.get("provider") == "orderflow_mcp":
        return True
    if str(ev.get("venue") or "").upper() == "ORDERFLOW_MCP":
        return True
    # Bare test events without source/venue markers are accepted for MCP event types.
    return not src and not ev.get("venue")


def infer_data_mode(*, has_data: bool, latest_age_ms: int | None, provider_connected: bool = False,
                    stale_ms: int = 60_000, explicit: str | None = None) -> tuple[str, str]:
    """Return (mode, label). Never label old or disconnected data as LIVE."""
    if explicit:
        m = str(explicit).upper()
        return m, MODE_LABELS.get(m, m)
    if not has_data or latest_age_ms is None:
        return "UNAVAILABLE", MODE_LABELS["UNAVAILABLE"]
    if provider_connected and latest_age_ms <= stale_ms:
        return "LIVE_PUBLIC", MODE_LABELS["LIVE_PUBLIC"]
    return "HISTORICAL", MODE_LABELS["HISTORICAL"]


def default_quality_cfg() -> dict[str, Any]:
    return {
        "min_quality": 0.60,
        "max_age_ms": 30_000,
        "max_group_age_ms": 90_000,
        "min_groups": 2,
    }


def fuse_orderflow_features(
    symbol: str,
    events: Sequence[dict],
    *,
    now_ms_: int | None = None,
    as_of_ms: int | None = None,
    candles: Sequence[dict] | None = None,
    symbol_events_are_mcp: bool = False,
    data_mode: str | None = None,
    provider_connected: bool = False,
    config: dict[str, Any] | None = None,
    prev_state: dict[str, Any] | None = None,
    venue: str = "ORDERFLOW_MCP",
    source: str = "mcp_orderflow",
) -> dict[str, Any]:
    """Fuse normalized MCP events for one symbol into a canonical feature record.

    Events with exchange_ts_ms > as_of_ms are ignored (no look-ahead).
    Missing groups stay None / unavailable; no zero-filling.
    """
    t_start = time.perf_counter()
    cfg = {**default_quality_cfg(), **(config or {})}
    now_v = int(now_ms_ if now_ms_ is not None else time.time() * 1000)
    cut = int(as_of_ms) if as_of_ms is not None else now_v
    sym = canonical_symbol(symbol) or str(symbol).upper()

    us_events = []
    seen_event_ids: set[str] = set()
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        if not (symbol_events_are_mcp or _is_mcp_event(ev)):
            continue
        # Multi-symbol isolation: ignore events explicitly tagged with another symbol.
        ev_sym = ev.get("symbol")
        if ev_sym:
            cs = canonical_symbol(ev_sym) or str(ev_sym).upper()
            if cs != sym:
                continue
        # Duplicate handling: skip repeated event_id (storage already dedupes; defensive here).
        eid = ev.get("event_id")
        if eid is not None:
            eid_s = str(eid)
            if eid_s in seen_event_ids:
                continue
            seen_event_ids.add(eid_s)
        us_events.append(ev)
    us_events = [e for e in us_events if e.get("exchange_ts_ms") is None or int(e["exchange_ts_ms"]) <= cut]
    us_events.sort(key=lambda e: (int(e.get("exchange_ts_ms") or 0), int(e.get("ingest_seq") or 0)))

    group_hist: dict[str, list[dict]] = {}
    for ev in us_events:
        if str(ev.get("quality_status") or "OK").upper() == "INVALID":
            continue
        grp = EVENT_TYPE_TO_GROUP.get(str(ev.get("event_type") or ""))
        if grp is None:
            continue
        group_hist.setdefault(grp, []).append(ev)

    def _payload(ev: dict) -> dict:
        p = ev.get("payload")
        return p if isinstance(p, dict) else {}

    latest: dict[str, dict] = {g: evs[-1] for g, evs in group_hist.items() if evs}
    timings: dict[str, float] = {}
    groups: dict[str, dict[str, Any]] = {}
    group_meta: dict[str, dict[str, Any]] = {}

    def _time(name: str, fn):
        t0 = time.perf_counter()
        try:
            res = fn()
        except Exception as exc:  # feature failure must not kill the whole snapshot
            res = {"__error__": f"{type(exc).__name__}: {exc}"}
        timings[name] = round((time.perf_counter() - t0) * 1000.0, 4)
        return res

    # Reference price (owned by the snapshot/orderbook/flow source; provenance kept).
    ref_price: float | None = None
    for g, getter in (("snapshot", lambda p: _f(((p.get("price") or {}) if isinstance(p.get("price"), dict) else {}).get("mid"))
                                          or _f(((p.get("price") or {}) if isinstance(p.get("price"), dict) else {}).get("last"))),
                      ("orderbook", lambda p: _f(p.get("mid"))),
                      ("scan", lambda p: _f(p.get("last")))):
        if g in latest:
            ref_price = getter(_payload(latest[g]))
            if ref_price:
                break
    if ref_price is None and "flow_series" in latest:
        bars = _rows(_payload(latest["flow_series"]).get("bars"), None)
        if bars:
            ref_price = _f(bars[-1].get("close"))

    def _trade_inputs() -> list[dict]:
        out_t: list[dict] = []
        for ev in group_hist.get("trades", []):
            p = _payload(ev)
            if isinstance(p.get("trades"), list):
                out_t.append({**p, "exchange_ts_ms": ev.get("exchange_ts_ms")})
            else:
                out_t.append({**p, "exchange_ts_ms": ev.get("exchange_ts_ms") or p.get("exchange_ts_ms")})
        return out_t

    extractors = {
        "snapshot": lambda: extract_snapshot(_payload(latest["snapshot"])),
        "flow_series": lambda: extract_flow_series(_payload(latest["flow_series"])),
        "spot_perp_flow": lambda: extract_spot_perp_flow(_payload(latest["spot_perp_flow"])),
        "orderbook": lambda: extract_orderbook(
            _payload(latest["orderbook"]),
            _payload(group_hist["orderbook"][-2]) if len(group_hist.get("orderbook", [])) >= 2 else None,
            price=ref_price),
        "footprint": lambda: extract_footprint(_payload(latest["footprint"])),
        "volume_profile": lambda: extract_volume_profile(
            _payload(latest["volume_profile"]),
            _payload(group_hist["volume_profile"][-2]) if len(group_hist.get("volume_profile", [])) >= 2 else None,
            price=ref_price),
        "derivatives": lambda: extract_derivatives(
            _payload(latest["derivatives"]),
            _payload(group_hist["derivatives"][-2]) if len(group_hist.get("derivatives", [])) >= 2 else None,
            spot_perp=_payload(latest["spot_perp_flow"]) if "spot_perp_flow" in latest else None,
            liquidations=_payload(latest["liquidations"]) if "liquidations" in latest else None,
            liq_levels=_payload(latest["liquidation_levels"]) if "liquidation_levels" in latest else None,
            price_change_pct=(_f((( _payload(latest["flow_series"]).get("bars") or [])
                                   and None)) if False else None)),
        "liquidations": lambda: extract_liquidations_summary(_payload(latest["liquidations"])),
        "liquidity_heatmap": lambda: extract_liquidity_heatmap(_payload(latest["liquidity_heatmap"])),
        "venue_comparison": lambda: extract_venue_comparison(_payload(latest["venue_comparison"])),
        "microstructure": lambda: extract_microstructure(_payload(latest["microstructure"]), price=ref_price),
        "big_trades": lambda: extract_big_trades(_payload(latest["big_trades"])),
        "liquidation_levels": lambda: extract_liquidation_levels(_payload(latest["liquidation_levels"]), price=ref_price),
        "trades": lambda: extract_trades(_trade_inputs()),
        "scan": lambda: extract_scan_row(_payload(latest["scan"])),
    }

    for g in group_hist:
        if g in extractors:
            res = _time(g, extractors[g])
            err = res.pop("__error__", None) if isinstance(res, dict) else None
            if err:
                groups[g] = {"__error__": err}
                group_meta[g] = {"available": False, "error": err, "tool": GROUP_REQUIRED_TOOLS.get(g)}
            else:
                groups[g] = res
                group_meta[g] = {"available": bool(res), "tool": GROUP_REQUIRED_TOOLS.get(g)}
        ev = latest[g]
        gp = group_meta.setdefault(g, {"tool": GROUP_REQUIRED_TOOLS.get(g)})
        ev_ts = ev.get("exchange_ts_ms")
        rx_ts = ev.get("receive_ts_ms") or ev.get("ingest_ts_ms") or ev_ts
        gp.update({
            "event_type": ev.get("event_type"),
            "event_ts_ms": int(ev_ts) if ev_ts is not None else None,
            "receive_ts_ms": int(rx_ts) if rx_ts is not None else None,
            "age_ms": max(0, now_v - int(rx_ts)) if rx_ts is not None else None,
            "quality_status": ev.get("quality_status"),
            "quality_flags": list(ev.get("quality_flags") or []),
            "source": ev.get("source") or source,
            "venue": ev.get("venue") or venue,
            "event_count": len(group_hist.get(g, [])),
        })
        age = gp.get("age_ms")
        stale = age is not None and age > int(cfg["max_group_age_ms"])
        gp["stale"] = bool(stale)
        gp["status"] = "STALE" if stale else ("AVAILABLE" if gp.get("available") else "UNAVAILABLE")

    # Trade-flow derived features need both trades and flow context.
    if "big_trades" in groups and "flow_series" in groups:
        bt, fs = groups["big_trades"], groups["flow_series"]
        trades_per_min = _div(fs.get("trade_intensity"), 1.0 / 60.0) if fs.get("trade_intensity") else None
        win = bt.get("big_trade_window_minutes") or 60.0
        if bt.get("big_trade_count") is not None and trades_per_min:
            total_est = trades_per_min * win
            if total_est > 0:
                bt["large_trade_concentration"] = round(_clamp(bt["big_trade_count"] / total_est, 0, 1), 6)
    # Snapshot derivative fields can fill derivatives group if standalone is missing.
    if "derivatives" not in groups and "snapshot" in groups:
        sn = groups["snapshot"]
        alt = {k: sn[k] for k in ("snapshot_open_interest", "snapshot_funding_8h_pct", "snapshot_basis_bps")
               if sn.get(k) is not None}
        if alt:
            groups["derivatives"] = {"open_interest": alt.get("snapshot_open_interest"),
                                     "funding_8h_pct": alt.get("snapshot_funding_8h_pct"),
                                     "basis_bps": alt.get("snapshot_basis_bps")}
            group_meta["derivatives"] = {"available": True, "partial": True,
                                         "tool": "get_market_snapshot",
                                         "status": "AVAILABLE",
                                         "age_ms": group_meta.get("snapshot", {}).get("age_ms"),
                                         "event_ts_ms": group_meta.get("snapshot", {}).get("event_ts_ms"),
                                         "source": source, "venue": venue, "note": "SNAPSHOT_DERIVATIVES_FALLBACK"}

    # Price context from existing Binance candles (separate provenance).
    price_meta: dict[str, Any] = {}
    if candles:
        pc, price_meta = extract_price_context(candles, symbol=sym,
                                               data_mode=data_mode or "PAPER")
        groups["price_context"] = pc
        if pc:
            group_meta["price_context"] = {
                "available": True, "tool": "binance_klines", "status": "AVAILABLE",
                "source": "binance_klines_context", "venue": "BINANCE",
                "event_ts_ms": int(candles[-1].get("close_time") or candles[-1].get("open_time") or 0) or None,
                "receive_ts_ms": None,
                "age_ms": None, "quality_status": "OK", "quality_flags": [],
                "meta": price_meta,
            }
        timings["price_context"] = round((time.perf_counter() - t_start) * 1000.0, 4)

    # Flatten features; keep every value tagged by group.
    features: dict[str, Any] = {}
    feature_group: dict[str, str] = {}
    errors: list[str] = []
    for g, fdict in groups.items():
        if g == "price_context":
            for k, v in fdict.items():
                features[k] = v
                feature_group[k] = g
            continue
        for k, v in fdict.items():
            if v is None:
                continue
            features[k] = v
            feature_group[k] = g
        if "__error__" in fdict:
            errors.append(f"{g}:{fdict['__error__']}")

    # Data quality scoring.
    missing_groups = sorted(g for g in GROUP_REQUIRED_TOOLS if g not in groups and g not in ("scan",))
    required_scored = [g for g in GROUP_REQUIRED_TOOLS if g != "scan"]
    # Only required MCP groups count toward the score; price context is separate provenance.
    available_groups = [g for g in required_scored
                        if g in group_meta and group_meta[g].get("available")
                        and not group_meta[g].get("stale")]
    stale_groups = [g for g, m in group_meta.items() if m.get("stale")]
    w_total = sum(GROUP_WEIGHTS.get(g, 0.5) for g in required_scored)
    w_avail = sum(GROUP_WEIGHTS.get(g, 0.5) for g in available_groups)
    score = round(min(1.0, max(0.0, w_avail / w_total)), 4) if w_total > 0 else 0.0
    if errors:
        score = round(min(1.0, max(0.0, score - 0.05 * len(errors))), 4)
    warnings: list[str] = []
    for g in stale_groups:
        warnings.append(f"STALE_GROUP_{g.upper()}")
    for g, m in group_meta.items():
        for fl in m.get("quality_flags") or []:
            if fl in ("STALE_DATA", "OUT_OF_ORDER", "INCOMPLETE_DATA", "FUTURE_EVENT_TS", "MISSING_EVENT_TS"):
                warnings.append(f"{g.upper()}_{fl}")
        if m.get("status") == "STALE":
            warnings.append(f"GROUP_STALE_{g.upper()}")
    if "BOOK_CROSSED_AGGREGATED_VENUES" in (groups.get("orderbook", {}) or {}):
        pass
    latest_rx = max((m.get("receive_ts_ms") or 0 for m in group_meta.values()), default=0) or None
    latest_age = (max(0, now_v - int(latest_rx)) if latest_rx else None)
    has_data = bool(us_events)
    mode, mode_label = infer_data_mode(has_data=has_data, latest_age_ms=latest_age,
                                       provider_connected=provider_connected,
                                       stale_ms=int(cfg["max_age_ms"]) * 2, explicit=data_mode)
    dq_status = "OK"
    if not has_data:
        dq_status = "UNAVAILABLE"
    elif stale_groups and len(stale_groups) == len([g for g in group_meta if g != "price_context"]):
        dq_status = "STALE"
    elif score < float(cfg["min_quality"]):
        dq_status = "DEGRADED"
    elif warnings:
        dq_status = "DEGRADED"

    # Per-source provenance records (one per group; keeps Binance context separate).
    provenance: dict[str, Any] = {}
    for g, m in group_meta.items():
        provenance[g] = make_provenance(
            venue=m.get("venue") or venue, symbol=sym, market_type="PERP_USDT",
            source=m.get("source") or source,
            event_ts_ms=m.get("event_ts_ms"), receive_ts_ms=m.get("receive_ts_ms"),
            feature_ts_ms=now_v, data_quality="OK" if m.get("available") else "INSUFFICIENT",
            data_mode=ExecutionMode.PAPER if mode in ("LIVE_PUBLIC", "PAPER") else ExecutionMode.HISTORICAL,
            calc_version=OF_FEATURE_VERSION,
        )
    timings["total"] = round((time.perf_counter() - t_start) * 1000.0, 4)
    return {
        "ok": has_data,
        "symbol": sym,
        "feature_version": OF_FEATURE_VERSION,
        "generated_at_ms": now_v,
        "as_of_ts_ms": cut,
        "venue": venue,
        "source": source,
        "data_mode": mode,
        "mode_label": mode_label,
        "research_only": True,
        "live_authorized": "UNREACHABLE",
        "reference_price": ref_price,
        "features": features,
        "feature_group": feature_group,
        "groups": groups,
        "group_meta": group_meta,
        "availability": {g: (m.get("status") or "UNAVAILABLE") for g, m in group_meta.items()},
        "missing_groups": missing_groups,
        "stale_groups": stale_groups,
        "inferred_features": sorted(k for k in features if k in INFERRED_FEATURES),
        "proxy_features": sorted(k for k in features if k in PROXY_FEATURES),
        "confirmed_features": sorted(k for k in features if k not in INFERRED_FEATURES and k not in PROXY_FEATURES),
        "quality": {
            "score": score,
            "status": dq_status,
            "min_quality": float(cfg["min_quality"]),
            "warnings": sorted(set(warnings)),
            "missing_groups": missing_groups,
            "stale_groups": stale_groups,
            "errors": errors,
            "latest_event_age_ms": latest_age,
            "latest_receive_ts_ms": latest_rx,
            "valid_for_signal": bool(has_data and dq_status in ("OK", "DEGRADED") and score >= float(cfg["min_quality"])),
        },
        "timings_ms": timings,
        "provenance": provenance,
        "source_events": len(us_events),
        "read_at_ms": now_v,
    }


def extract_liquidations_summary(payload: dict) -> dict[str, Any]:
    """Liquidation summary features kept as a separate group from derivatives."""
    feats: dict[str, Any] = {}
    sm = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    if not sm and isinstance(payload.get("liquidations"), dict):
        sm = payload["liquidations"]
    lng, sht = _money(sm.get("long_liquidated_usd")), _money(sm.get("short_liquidated_usd"))
    if lng is not None and sht is not None:
        feats["liquidation_volume_usd"] = round(lng + sht, 2)
        if lng + sht > 0:
            feats["long_short_liquidation_imbalance"] = round(_clamp((sht - lng) / (sht + lng), -1, 1), 6)
        feats["long_liquidated_usd"] = round(lng, 2)
        feats["short_liquidated_usd"] = round(sht, 2)
    if "cascade_now" in sm:
        feats["liquidation_cascade_now"] = bool(sm.get("cascade_now"))
    if sm.get("count") is not None:
        feats["liquidation_count"] = int(_f(sm.get("count")) or 0)
    if payload.get("feed_coverage_pct") is not None:
        feats["liquidation_feed_coverage_pct"] = _f(payload.get("feed_coverage_pct"))
    if payload.get("window_minutes") is not None:
        feats["liquidation_window_minutes"] = _f(payload.get("window_minutes"))
    return feats


def evaluate_quality_gate(fused: dict[str, Any], required_features: Sequence[str],
                          required_groups: Sequence[str] | None = None,
                          *, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Gate a strategy on fused input quality. Returns pass/fail with explicit reasons."""
    cfg = {**default_quality_cfg(), **(config or {})}
    reasons: list[str] = []
    if not fused or not fused.get("ok"):
        return {"passed": False, "reasons": ["NO_FUSED_FEATURES"], "score": 0.0,
                "missing_features": list(required_features), "stale_groups": [], "invalid_groups": []}
    q = fused.get("quality") or {}
    score = float(q.get("score") or 0.0)
    if score < float(cfg["min_quality"]):
        reasons.append(f"QUALITY_BELOW_MIN:{score:.3f}<{cfg['min_quality']}")
    if str(q.get("status") or "").upper() not in ("OK", "DEGRADED"):
        reasons.append(f"QUALITY_STATUS_{str(q.get('status')).upper()}")
    feats = fused.get("features") or {}
    fgroup = fused.get("feature_group") or {}
    gmeta = fused.get("group_meta") or {}
    missing = [f for f in required_features if feats.get(f) is None]
    if missing:
        reasons.append("MISSING_FEATURES:" + ",".join(sorted(missing)))
    stale_used = sorted({g for f in required_features if f in feats
                         for g in [fgroup.get(f)] if g and (gmeta.get(g) or {}).get("stale")})
    if stale_used:
        reasons.append("STALE_INPUT_GROUPS:" + ",".join(stale_used))
    max_age = int(cfg["max_age_ms"])
    over_age = sorted({g for f in required_features if f in feats
                       for g in [fgroup.get(f)]
                       if g and (gmeta.get(g) or {}).get("age_ms") is not None
                       and (gmeta.get(g) or {}).get("age_ms") > max_age})
    if over_age:
        reasons.append("INPUT_AGE_EXCEEDS_MAX:" + ",".join(over_age))
    invalid_groups: list[str] = []
    if required_groups:
        for g in required_groups:
            m = gmeta.get(g) or {}
            if not m.get("available"):
                reasons.append(f"MISSING_GROUP:{g}")
            elif m.get("stale"):
                reasons.append(f"STALE_GROUP:{g}")
            elif m.get("quality_status") == "INVALID":
                invalid_groups.append(g)
        if invalid_groups:
            reasons.append("INVALID_GROUPS:" + ",".join(invalid_groups))
    return {
        "passed": not reasons,
        "reasons": reasons,
        "score": score,
        "min_quality": float(cfg["min_quality"]),
        "missing_features": missing,
        "stale_groups": stale_used + (list(fused.get("stale_groups") or []) if required_groups is None else []),
        "invalid_groups": invalid_groups,
        "max_age_ms": max_age,
    }
