"""Shared contracts for the Alpha Factory."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional

def make_provenance(venue="research", symbol="MULTI", source="alpha_factory",
                    data_quality="OK", data_mode="HISTORICAL", calc_version="alpha_factory_v1"):
    return {"venue": venue, "symbol": symbol, "source": source,
            "data_quality": data_quality, "data_mode": data_mode, "calc_version": calc_version}

def compute_checksum(data):
    payload = json.dumps(data, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()

def verify_no_leakage(train_idx, test_idx, purge_bars=5):
    if not train_idx or not test_idx:
        return True
    return min(test_idx) - max(train_idx) > purge_bars

__all__ = ["make_provenance", "compute_checksum", "verify_no_leakage"]