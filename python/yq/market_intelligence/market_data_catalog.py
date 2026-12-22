"""Market data catalog for Phase 11 market intelligence.

Catalogs available market data with coverage information, metadata,
and search capabilities.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import DataType, ExchangeName


@dataclass
class CatalogEntry:
    """A catalog entry for a data collection."""
    entry_id: str
    symbol: str
    exchange: ExchangeName
    event_type: DataType
    start_ts: int
    end_ts: int
    row_count: int = 0
    file_path: str = ""
    checksum: str = ""
    quality_status: str = "OK"
    created_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "symbol": self.symbol,
            "exchange": self.exchange.value,
            "event_type": self.event_type.value,
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "row_count": self.row_count,
            "file_path": self.file_path,
            "checksum": self.checksum,
            "quality_status": self.quality_status,
            "created_ms": self.created_ms,
            "duration_ms": self.end_ts - self.start_ts,
        }


class MarketDataCatalog:
    """Catalog for market data collections."""

    def __init__(self):
        self._entries: Dict[str, CatalogEntry] = {}

    def add_entry(self, entry: CatalogEntry) -> None:
        self._entries[entry.entry_id] = entry

    def get_entry(self, entry_id: str) -> Optional[CatalogEntry]:
        return self._entries.get(entry_id)

    def search(self, symbol: str = None, event_type: DataType = None,
               exchange: ExchangeName = None, start_ts: int = None,
               end_ts: int = None) -> List[CatalogEntry]:
        """Search catalog entries."""
        results = []
        for entry in self._entries.values():
            if symbol and entry.symbol != symbol:
                continue
            if event_type and entry.event_type != event_type:
                continue
            if exchange and entry.exchange != exchange:
                continue
            if start_ts and entry.end_ts < start_ts:
                continue
            if end_ts and entry.start_ts > end_ts:
                continue
            results.append(entry)
        return results

    def get_coverage(self, symbol: str, event_type: DataType) -> Dict[str, Any]:
        """Get data coverage for a symbol/event_type combination."""
        entries = self.search(symbol=symbol, event_type=event_type)
        if not entries:
            return {"coverage_pct": 0.0, "total_rows": 0, "entry_count": 0}

        total_rows = sum(e.row_count for e in entries)
        min_ts = min(e.start_ts for e in entries)
        max_ts = max(e.end_ts for e in entries)
        total_duration = max_ts - min_ts

        return {
            "coverage_pct": 100.0 if total_duration > 0 else 0.0,
            "total_rows": total_rows,
            "entry_count": len(entries),
            "min_ts": min_ts,
            "max_ts": max_ts,
            "total_duration_ms": total_duration,
        }

    def get_summary(self) -> Dict[str, Any]:
        """Get catalog summary."""
        symbols = set(e.symbol for e in self._entries.values())
        event_types = set(e.event_type.value for e in self._entries.values())
        exchanges = set(e.exchange.value for e in self._entries.values())
        total_rows = sum(e.row_count for e in self._entries.values())
        return {
            "total_entries": len(self._entries),
            "symbols": sorted(symbols),
            "event_types": sorted(event_types),
            "exchanges": sorted(exchanges),
            "total_rows": total_rows,
        }

    def remove_entry(self, entry_id: str) -> bool:
        if entry_id in self._entries:
            del self._entries[entry_id]
            return True
        return False

    def reset(self) -> None:
        self._entries.clear()
