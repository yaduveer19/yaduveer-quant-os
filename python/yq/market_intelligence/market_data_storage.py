"""Market data storage for Phase 11 market intelligence.

Provides storage operations for market data events with partitioning,
compression, and efficient querying. Wraps existing storage module.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import DataType


@dataclass
class StoragePartition:
    """A storage partition for market data."""
    symbol: str
    event_type: DataType
    date: str
    file_path: str
    row_count: int = 0
    size_bytes: int = 0
    created_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    last_updated_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    checksum: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "event_type": self.event_type.value,
            "date": self.date,
            "file_path": self.file_path,
            "row_count": self.row_count,
            "size_bytes": self.size_bytes,
            "created_ms": self.created_ms,
            "last_updated_ms": self.last_updated_ms,
            "checksum": self.checksum,
        }


class MarketDataStorage:
    """Storage manager for market data."""

    def __init__(self, base_dir: str = ".jetro/market_data"):
        self.base_dir = base_dir
        self._partitions: Dict[str, StoragePartition] = {}
        os.makedirs(base_dir, exist_ok=True)

    def get_partition_path(self, symbol: str, event_type: DataType, date: str) -> str:
        """Get the file path for a partition."""
        return os.path.join(self.base_dir, symbol, event_type.value, f"{date}.jsonl")

    def create_partition(self, symbol: str, event_type: DataType, date: str) -> StoragePartition:
        """Create a new storage partition."""
        path = self.get_partition_path(symbol, event_type, date)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        partition = StoragePartition(
            symbol=symbol,
            event_type=event_type,
            date=date,
            file_path=path,
        )
        key = f"{symbol}:{event_type.value}:{date}"
        self._partitions[key] = partition
        return partition

    def get_partition(self, symbol: str, event_type: DataType, date: str) -> Optional[StoragePartition]:
        key = f"{symbol}:{event_type.value}:{date}"
        return self._partitions.get(key)

    def get_all_partitions(self, symbol: str = None, event_type: DataType = None) -> List[StoragePartition]:
        results = []
        for p in self._partitions.values():
            if symbol and p.symbol != symbol:
                continue
            if event_type and p.event_type != event_type:
                continue
            results.append(p)
        return results

    def append_event(self, symbol: str, event_type: DataType, date: str,
                     event: Dict[str, Any]) -> bool:
        """Append an event to storage."""
        partition = self.get_partition(symbol, event_type, date)
        if not partition:
            partition = self.create_partition(symbol, event_type, date)

        try:
            with open(partition.file_path, "a") as f:
                f.write(json.dumps(event) + "\n")
            partition.row_count += 1
            partition.last_updated_ms = int(time.time() * 1000)
            return True
        except Exception:
            return False

    def read_events(self, symbol: str, event_type: DataType, date: str,
                   limit: int = None) -> List[Dict[str, Any]]:
        """Read events from storage."""
        partition = self.get_partition(symbol, event_type, date)
        if not partition or not os.path.exists(partition.file_path):
            return []

        events = []
        with open(partition.file_path, "r") as f:
            for i, line in enumerate(f):
                if limit and i >= limit:
                    break
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return events

    def get_storage_summary(self) -> Dict[str, Any]:
        """Get storage summary."""
        total_rows = sum(p.row_count for p in self._partitions.values())
        total_bytes = sum(p.size_bytes for p in self._partitions.values())
        return {
            "total_partitions": len(self._partitions),
            "total_rows": total_rows,
            "total_bytes": total_bytes,
            "base_dir": self.base_dir,
        }

    def reset(self) -> None:
        """Reset storage state (does not delete files)."""
        self._partitions.clear()
