"""Market data normalizer for Phase 11.

Normalizes raw exchange events (trades, BBO, order book, mark price, etc.)
into a standard internal schema. Ensures consistent field names, types, and
timestamps across exchanges.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from . import DataType, ExchangeName


class NormalizationStatus(str, Enum):
    """Status of normalization."""
    OK = "OK"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


@dataclass
class NormalizedEvent:
    """A normalized market data event."""
    event_type: DataType
    exchange: ExchangeName
    symbol: str
    timestamp_ms: int
    received_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    sequence_id: Optional[int] = None
    data: Dict[str, Any] = field(default_factory=dict)
    raw_event: Optional[Dict[str, Any]] = None
    normalization_status: NormalizationStatus = NormalizationStatus.OK
    quality_flags: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_type": self.event_type.value,
            "exchange": self.exchange.value,
            "symbol": self.symbol,
            "timestamp_ms": self.timestamp_ms,
            "received_ms": self.received_ms,
            "sequence_id": self.sequence_id,
            "data": self.data,
            "normalization_status": self.normalization_status.value,
            "quality_flags": self.quality_flags,
        }


class MarketDataNormalizer:
    """Normalizes raw exchange events to standard schema."""

    def __init__(self):
        self._normalizers = {
            DataType.TRADE: self._normalize_trade,
            DataType.BBO: self._normalize_bbo,
            DataType.L2_ORDERBOOK: self._normalize_l2,
            DataType.MARK_PRICE: self._normalize_mark_price,
            DataType.INDEX_PRICE: self._normalize_index_price,
            DataType.FUNDING_RATE: self._normalize_funding_rate,
            DataType.OPEN_INTEREST: self._normalize_open_interest,
        }

    def normalize(self, raw: Dict[str, Any], exchange: ExchangeName,
                  event_type: DataType, symbol: str) -> NormalizedEvent:
        """Normalize a raw event."""
        normalizer = self._normalizers.get(event_type, self._normalize_generic)
        try:
            return normalizer(raw, exchange, symbol)
        except Exception as e:
            return NormalizedEvent(
                event_type=event_type,
                exchange=exchange,
                symbol=symbol,
                timestamp_ms=int(time.time() * 1000),
                normalization_status=NormalizationStatus.FAILED,
                quality_flags=[f"normalization_error: {str(e)}"],
                raw_event=raw,
            )

    def _normalize_trade(self, raw: Dict[str, Any], exchange: ExchangeName, symbol: str) -> NormalizedEvent:
        ts = raw.get("E") or raw.get("timestamp_ms") or raw.get("ts") or int(time.time() * 1000)
        price = float(raw.get("p") or raw.get("price") or raw.get("px") or 0)
        qty = float(raw.get("q") or raw.get("quantity") or raw.get("qty") or 0)
        if "m" in raw:
            side = raw.get("m")
        elif "side" in raw:
            side = raw.get("side")
        else:
            side = raw.get("isBuyerMaker")
        is_buy = side is False or side == "BUY" or side == "buy"
        trade_id = raw.get("a") or raw.get("trade_id") or raw.get("id")
        seq = raw.get("U") or raw.get("u") or raw.get("sequence_id")
        return NormalizedEvent(
            event_type=DataType.TRADE,
            exchange=exchange,
            symbol=symbol,
            timestamp_ms=int(ts),
            sequence_id=int(seq) if seq is not None else None,
            data={
                "price": price,
                "quantity": qty,
                "side": "BUY" if is_buy else "SELL",
                "trade_id": trade_id,
                "is_buyer_maker": bool(side) if isinstance(side, bool) else None,
            },
            raw_event=raw,
        )

    def _normalize_bbo(self, raw: Dict[str, Any], exchange: ExchangeName, symbol: str) -> NormalizedEvent:
        ts = raw.get("E") or raw.get("timestamp_ms") or int(time.time() * 1000)
        bid_px = float(raw.get("b") or raw.get("bid_px") or raw.get("bidPrice") or 0)
        bid_qty = float(raw.get("B") or raw.get("bid_qty") or raw.get("bidQty") or 0)
        ask_px = float(raw.get("a") or raw.get("ask_px") or raw.get("askPrice") or 0)
        ask_qty = float(raw.get("A") or raw.get("ask_qty") or raw.get("askQty") or 0)
        u = raw.get("u") or raw.get("update_id")
        return NormalizedEvent(
            event_type=DataType.BBO,
            exchange=exchange,
            symbol=symbol,
            timestamp_ms=int(ts),
            sequence_id=int(u) if u is not None else None,
            data={
                "bid_px": bid_px,
                "bid_qty": bid_qty,
                "ask_px": ask_px,
                "ask_qty": ask_qty,
                "mid_px": (bid_px + ask_px) / 2.0 if bid_px > 0 and ask_px > 0 else None,
                "spread": ask_px - bid_px if bid_px > 0 and ask_px > 0 else None,
            },
            raw_event=raw,
        )

    def _normalize_l2(self, raw: Dict[str, Any], exchange: ExchangeName, symbol: str) -> NormalizedEvent:
        ts = raw.get("E") or raw.get("timestamp_ms") or int(time.time() * 1000)
        bids = raw.get("b") or raw.get("bids") or []
        asks = raw.get("a") or raw.get("asks") or []
        U = raw.get("U") or raw.get("first_update_id")
        u = raw.get("u") or raw.get("final_update_id") or raw.get("last_update_id")
        pu = raw.get("pu") or raw.get("prev_update_id")
        return NormalizedEvent(
            event_type=DataType.L2_ORDERBOOK,
            exchange=exchange,
            symbol=symbol,
            timestamp_ms=int(ts),
            sequence_id=int(u) if u is not None else None,
            data={
                "bids": bids,
                "asks": asks,
                "first_update_id": U,
                "final_update_id": u,
                "prev_update_id": pu,
                "level_count": len(bids) + len(asks),
            },
            raw_event=raw,
        )

    def _normalize_mark_price(self, raw: Dict[str, Any], exchange: ExchangeName, symbol: str) -> NormalizedEvent:
        ts = raw.get("E") or raw.get("timestamp_ms") or int(time.time() * 1000)
        mark = float(raw.get("p") or raw.get("mark_px") or raw.get("markPrice") or 0)
        index = float(raw.get("i") or raw.get("index_px") or raw.get("indexPrice") or 0)
        funding = float(raw.get("r") or raw.get("funding_rate") or raw.get("fundingRate") or 0)
        return NormalizedEvent(
            event_type=DataType.MARK_PRICE,
            exchange=exchange,
            symbol=symbol,
            timestamp_ms=int(ts),
            data={
                "mark_px": mark,
                "index_px": index,
                "funding_rate": funding,
                "basis": mark - index if mark > 0 and index > 0 else None,
            },
            raw_event=raw,
        )

    def _normalize_index_price(self, raw: Dict[str, Any], exchange: ExchangeName, symbol: str) -> NormalizedEvent:
        ts = raw.get("E") or raw.get("timestamp_ms") or int(time.time() * 1000)
        index = float(raw.get("i") or raw.get("index_px") or raw.get("indexPrice") or 0)
        return NormalizedEvent(
            event_type=DataType.INDEX_PRICE,
            exchange=exchange,
            symbol=symbol,
            timestamp_ms=int(ts),
            data={"index_px": index},
            raw_event=raw,
        )

    def _normalize_funding_rate(self, raw: Dict[str, Any], exchange: ExchangeName, symbol: str) -> NormalizedEvent:
        ts = raw.get("E") or raw.get("timestamp_ms") or raw.get("fundingTime") or int(time.time() * 1000)
        rate = float(raw.get("r") or raw.get("funding_rate") or raw.get("fundingRate") or 0)
        next_funding = raw.get("T") or raw.get("next_funding_time")
        return NormalizedEvent(
            event_type=DataType.FUNDING_RATE,
            exchange=exchange,
            symbol=symbol,
            timestamp_ms=int(ts),
            data={
                "funding_rate": rate,
                "next_funding_time_ms": int(next_funding) if next_funding else None,
            },
            raw_event=raw,
        )

    def _normalize_open_interest(self, raw: Dict[str, Any], exchange: ExchangeName, symbol: str) -> NormalizedEvent:
        ts = raw.get("E") or raw.get("timestamp_ms") or int(time.time() * 1000)
        oi = float(raw.get("oi") or raw.get("open_interest") or raw.get("openInterest") or 0)
        return NormalizedEvent(
            event_type=DataType.OPEN_INTEREST,
            exchange=exchange,
            symbol=symbol,
            timestamp_ms=int(ts),
            data={"open_interest": oi},
            raw_event=raw,
        )

    def _normalize_generic(self, raw: Dict[str, Any], exchange: ExchangeName, symbol: str) -> NormalizedEvent:
        ts = raw.get("E") or raw.get("timestamp_ms") or int(time.time() * 1000)
        return NormalizedEvent(
            event_type=DataType.EXCHANGE_STATUS,
            exchange=exchange,
            symbol=symbol,
            timestamp_ms=int(ts),
            data=raw,
            raw_event=raw,
            normalization_status=NormalizationStatus.PARTIAL,
        )

    def validate_normalized(self, event: NormalizedEvent) -> bool:
        """Validate a normalized event."""
        if event.normalization_status == NormalizationStatus.FAILED:
            return False
        if event.timestamp_ms <= 0:
            return False
        if not event.symbol:
            return False
        return True
