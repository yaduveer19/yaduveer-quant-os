"""Data Requirement Engine — Identifies and verifies data needs."""

from __future__ import annotations

import hashlib, json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import now_ms
from .contracts import compute_checksum

DATA_REQUIREMENT_ENGINE_VERSION = "data_requirement_engine_v1"

@dataclass
class DatasetRecord:
    dataset_id: str
    venue: str
    symbol: str
    market_type: str
    start_ts_ms: int
    end_ts_ms: int
    event_count: int
    data_completeness: float
    duplicate_rate: float
    missing_interval_count: int
    sequence_integrity: bool
    timestamp_reliability: float
    source_method: str
    schema_version: str
    checksum: str
    data_types: List[str] = field(default_factory=list)

    def to_dict(self):
        return {"dataset_id": self.dataset_id, "venue": self.venue, "symbol": self.symbol,
                "market_type": self.market_type, "start_ts_ms": self.start_ts_ms,
                "end_ts_ms": self.end_ts_ms, "event_count": self.event_count,
                "data_completeness": self.data_completeness, "duplicate_rate": self.duplicate_rate,
                "missing_interval_count": self.missing_interval_count,
                "sequence_integrity": self.sequence_integrity,
                "timestamp_reliability": self.timestamp_reliability,
                "source_method": self.source_method, "schema_version": self.schema_version,
                "checksum": self.checksum, "data_types": self.data_types}

class DataRequirementEngine:
    def __init__(self, version=DATA_REQUIREMENT_ENGINE_VERSION):
        self.version = version
        self.dataset_records: Dict[str, DatasetRecord] = {}

    def determine_requirements(self, hypothesis_id, hypothesis_domain):
        req_map = {"statistical": ["OHLCV", "returns", "volume"],
                   "time_series": ["OHLCV", "returns", "volume", "time_index"],
                   "microstructure": ["TRADE", "BBO", "L2_ORDERBOOK", "volume"],
                   "regime": ["OHLCV", "returns", "volume", "regime_labels"],
                   "derivatives": ["OHLCV", "FUNDING_RATE", "OPEN_INTEREST", "BASIS"]}
        return req_map.get(hypothesis_domain, ["OHLCV", "returns"])

    def verify_data_availability(self, required_types, available_types):
        missing = [t for t in required_types if t not in available_types]
        return {"ok": len(missing) == 0, "required": required_types,
                "available": available_types, "missing": missing}

    def create_dataset_record(self, venue, symbol, market_type, start_ts_ms, end_ts_ms,
                              event_count, data_completeness, duplicate_rate,
                              missing_interval_count, sequence_integrity, timestamp_reliability,
                              source_method, schema_version, data_types):
        record_data = {"venue": venue, "symbol": symbol, "start": start_ts_ms, "end": end_ts_ms, "count": event_count}
        checksum = compute_checksum(record_data)
        did = hashlib.sha256(f"{venue}:{symbol}:{start_ts_ms}".encode()).hexdigest()[:16].upper()
        record = DatasetRecord(dataset_id=did, venue=venue, symbol=symbol, market_type=market_type,
                               start_ts_ms=start_ts_ms, end_ts_ms=end_ts_ms, event_count=event_count,
                               data_completeness=data_completeness, duplicate_rate=duplicate_rate,
                               missing_interval_count=missing_interval_count, sequence_integrity=sequence_integrity,
                               timestamp_reliability=timestamp_reliability, source_method=source_method,
                               schema_version=schema_version, checksum=checksum, data_types=data_types)
        self.dataset_records[did] = record
        return record

    def check_temporal_leakage(self, data):
        if not data:
            return {"ok": True, "reason": "empty_data"}
        ts = [d.get("ts", d.get("close_time", 0)) for d in data]
        is_sorted = all(t1 <= t2 for t1, t2 in zip(ts, ts[1:]))
        return {"ok": is_sorted, "reason": "chronological" if is_sorted else "NOT_CHRONOLOGICAL",
                "record_count": len(data)}

    def list_datasets(self):
        return list(self.dataset_records.values())

__all__ = ["DataRequirementEngine", "DatasetRecord", "DATA_REQUIREMENT_ENGINE_VERSION"]