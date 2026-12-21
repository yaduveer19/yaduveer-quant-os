"""Standardized venue-adapter contract (Phase 5 preparation).

This module defines *metadata and capability declarations only*. No second
exchange connection is opened in Phase 5: the Binance USD-M public pipeline is
the only live implementation. The contract exists so a future adapter cannot
silently overstate what a venue provides (for example claiming L3 when the venue
publishes aggregated L2).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

CONTRACT_VERSION = "venue_contract_v1"

SUPPORTED = "SUPPORTED"
PARTIAL = "PARTIAL"
UNSUPPORTED = "UNSUPPORTED"
CAPABILITY_STATES = (SUPPORTED, PARTIAL, UNSUPPORTED)

DOC_SOURCE = "PUBLIC_DOCUMENTATION_NOT_VERIFIED_IN_PHASE5"

SUPPORTED_VENUES = ("BINANCE", "BYBIT", "OKX", "HYPERLIQUID", "DERIBIT")
DOCUMENTED_MARKET_TYPES = ("SPOT", "PERP_USDT", "FUTURES_USDT", "PERP_INVERSE", "OPTIONS")


@dataclass(frozen=True)
class OrderBookSemantics:
    depth_level: str  # L1 | L2_AGGREGATED | L2_MBO | L3
    snapshot_supported: bool
    incremental_supported: bool
    sequence_field: str | None
    prev_sequence_field: str | None
    diff_interval_ms: int | None
    note: str


@dataclass(frozen=True)
class VenueCapabilities:
    venue: str
    display_name: str
    markets: tuple[str, ...]
    ws_public_streams: str
    rest_depth_snapshot: str
    orderbook: OrderBookSemantics
    trades: str
    funding: str
    timestamps: str
    sequence_semantics: str
    connection_lifecycle: str
    error_classification: str
    l3_available: bool = False
    notes: tuple[str, ...] = field(default_factory=tuple)
    doc_status: str = DOC_SOURCE

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["markets"] = list(self.markets)
        out["notes"] = list(self.notes)
        out["status"] = "IMPLEMENTED" if self.venue == "BINANCE" else "CONTRACT_ONLY_NOT_CONNECTED"
        return out


BINANCE = VenueCapabilities(
    venue="BINANCE",
    display_name="Binance USD-M Futures",
    markets=("PERP_USDT", "FUTURES_USDT"),
    ws_public_streams=SUPPORTED,
    rest_depth_snapshot=SUPPORTED,
    orderbook=OrderBookSemantics(
        depth_level="L2_AGGREGATED",
        snapshot_supported=True,
        incremental_supported=True,
        sequence_field="u",
        prev_sequence_field="pu",
        diff_interval_ms=100,
        note=("market-by-price diff depth with official U/u/pu synchronization; "
              "no order-by-order queue position"),
    ),
    trades=SUPPORTED,
    funding=SUPPORTED,
    timestamps=("depthUpdate/aggTrade emit event time E (ms) and transaction time T (ms); "
                "local receive time is recorded separately"),
    sequence_semantics=("last_update_id must follow prev_update_id; a mismatch forces a "
                        "book invalidation and a fresh REST snapshot"),
    connection_lifecycle=("CONNECTING -> CONNECTED -> (DEGRADED) -> RECONNECTING -> CONNECTED; "
                          "24 h connection rotation"),
    error_classification=("MALFORMED_MESSAGE, PARSE_ERROR, CONNECTION_ERROR, RECV_TIMEOUT, "
                          "EXCHANGE_ERROR_FRAME, RATE_LIMITED (REST)"),
    l3_available=False,
    notes=("This is the only venue connected in Phase 5.",
           "bookTicker is optional and was ~94% of Phase 2 message volume."),
)

BYBIT = VenueCapabilities(
    venue="BYBIT",
    display_name="Bybit Linear Perpetual",
    markets=("PERP_USDT",),
    ws_public_streams=UNSUPPORTED,
    rest_depth_snapshot=UNSUPPORTED,
    orderbook=OrderBookSemantics("L2_AGGREGATED", True, True, "u", "seq", None,
                                 "documented snapshot+delta model differs from Binance; not verified here"),
    trades=UNSUPPORTED,
    funding=UNSUPPORTED,
    timestamps="declared in vendor docs; not verified in this phase",
    sequence_semantics="declared: cross-sequence/update id; not verified in this phase",
    connection_lifecycle="declared: heartbeat + reconnect; not implemented here",
    error_classification="declared: retCode/retMsg; not implemented here",
    l3_available=False,
    notes=("Contract only. No connection is opened in Phase 5.",),
)

OKX = VenueCapabilities(
    venue="OKX",
    display_name="OKX Swap",
    markets=("PERP_USDT", "FUTURES_USDT"),
    ws_public_streams=UNSUPPORTED,
    rest_depth_snapshot=UNSUPPORTED,
    orderbook=OrderBookSemantics("L2_AGGREGATED", True, True, "seqId", "prevSeqId", None,
                                 "declared snapshot + incremental with seqId; not verified here"),
    trades=UNSUPPORTED,
    funding=UNSUPPORTED,
    timestamps="declared in vendor docs; not verified in this phase",
    sequence_semantics="declared: seqId/prevSeqId continuity; not verified in this phase",
    connection_lifecycle="declared: login/heartbeat; not implemented here",
    error_classification="declared: error codes in frames; not implemented here",
    l3_available=False,
    notes=("Contract only. No connection is opened in Phase 5.",),
)

HYPERLIQUID = VenueCapabilities(
    venue="HYPERLIQUID",
    display_name="Hyperliquid Perpetual",
    markets=("PERP_USDT",),
    ws_public_streams=UNSUPPORTED,
    rest_depth_snapshot=UNSUPPORTED,
    orderbook=OrderBookSemantics("L2_AGGREGATED", True, True, None, None, None,
                                 "documented L2 book snapshots; incremental semantics unverified"),
    trades=UNSUPPORTED,
    funding=UNSUPPORTED,
    timestamps="declared in vendor docs; not verified in this phase",
    sequence_semantics="declared: snapshot-only book updates; not verified in this phase",
    connection_lifecycle="declared: subscription-based; not implemented here",
    error_classification="declared: subscription error channel; not implemented here",
    l3_available=False,
    notes=("Contract only. No connection is opened in Phase 5.",
           "Do not assume a diff sequence exists until it is verified."),
)

DERIBIT = VenueCapabilities(
    venue="DERIBIT",
    display_name="Deribit Futures/Options",
    markets=("FUTURES_USDT", "OPTIONS"),
    ws_public_streams=UNSUPPORTED,
    rest_depth_snapshot=UNSUPPORTED,
    orderbook=OrderBookSemantics("L2_AGGREGATED", True, True, "change_id", "prev_change_id", None,
                                 "declared change_id sequence; not verified here"),
    trades=UNSUPPORTED,
    funding=UNSUPPORTED,
    timestamps="declared in vendor docs; not verified in this phase",
    sequence_semantics="declared: change_id continuity; not verified in this phase",
    connection_lifecycle="declared: heartbeat/reauth; not implemented here",
    error_classification="declared: JSON-RPC error objects; not implemented here",
    l3_available=False,
    notes=("Contract only. No connection is opened in Phase 5.",
           "Options data must never be mixed with perpetual data without market_type."),
)

VENUE_REGISTRY: dict[str, VenueCapabilities] = {v.venue: v for v in
                                                (BINANCE, BYBIT, OKX, HYPERLIQUID, DERIBIT)}


def get_venue(venue: str) -> VenueCapabilities:
    key = str(venue or "").strip().upper()
    if key not in VENUE_REGISTRY:
        raise KeyError(f"unknown venue {venue!r}; known: {', '.join(sorted(VENUE_REGISTRY))}")
    return VENUE_REGISTRY[key]


def instrument_id(venue: str, market_type: str, symbol: str) -> str:
    """Canonical instrument id: VENUE:MARKET_TYPE:SYMBOL (explicit market metadata)."""
    v = str(venue or "").strip().upper()
    m = str(market_type or "").strip().upper()
    s = str(symbol or "").strip().upper()
    if not v or not m or not s:
        raise ValueError("venue, market_type and symbol are required")
    get_venue(v)  # validates the venue name
    return f"{v}:{m}:{s}"


def validate_market_type(market_type: str) -> str:
    m = str(market_type or "").strip().upper()
    if m not in DOCUMENTED_MARKET_TYPES:
        raise ValueError(f"unsupported market_type {market_type!r}")
    return m


def capability_matrix() -> dict:
    """Full contract matrix for the API/UI/docs."""
    return {
        "contract_version": CONTRACT_VERSION,
        "doc_status": DOC_SOURCE,
        "venues": {k: v.to_dict() for k, v in VENUE_REGISTRY.items()},
        "capability_states": list(CAPABILITY_STATES),
        "note": ("Only BINANCE is connected. Other venues are documented contract stubs: "
                 "capabilities marked UNSUPPORTED are not implemented and must not be "
                 "presented as available. No venue provides L3 here."),
    }
