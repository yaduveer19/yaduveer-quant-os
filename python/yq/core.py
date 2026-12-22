"""Core types, settings, paths and small helpers.

Phase 1 scope: paper/research only. Live trading is locked by config and by code.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "0.2.0"  # Phase 3 adds optional timestamp fields without breaking 0.2.0 readers
APP_NAME = "YADUVEER QUANT AI"
APP_VERSION = "0.6.0-phase6"

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PYTHON_DIR = PROJECT_ROOT / "python"
DESKTOP_DIR = PROJECT_ROOT / "desktop"
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = Path(os.environ.get("YQ_DATA_DIR", str(PROJECT_ROOT / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_CONFIG_PATH = CONFIG_DIR / "default.json"
LOCAL_CONFIG_PATH = CONFIG_DIR / "local.json"


def now_ms() -> int:
    return int(time.time() * 1000)


def new_event_id() -> str:
    return uuid.uuid4().hex[:26].upper()


def deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def load_config() -> dict:
    """Load default.json and merge config/local.json when present (no secrets in git)."""
    base = read_json(DEFAULT_CONFIG_PATH, None)
    if base is None:
        base = {}
    local = read_json(LOCAL_CONFIG_PATH, None)
    cfg = deep_merge(base, local or {})
    cfg.setdefault("app", {}).setdefault("version", APP_VERSION)
    cfg.setdefault("app", {}).setdefault("name", APP_NAME)
    cfg["app"]["mode"] = "PAPER"
    cfg["app"]["live_locked"] = True  # hard lock in Phase 1
    return cfg


def make_event(
    event_type: str,
    venue: str,
    market_type: str,
    symbol: str,
    payload: dict,
    *,
    stream: str = "",
    source: str = "rest_poll",
    exchange_ts_ms: int | None = None,
    sequence_id: int | None = None,
    prev_sequence_id: int | None = None,
    quality_status: str = "OK",
    quality_flags: list[str] | None = None,
    confidence: float = 1.0,
    receive_ts_ms: int | None = None,
    ingest_ts_ms: int | None = None,
    receive_mono_ns: int | None = None,
) -> dict:
    """Common event envelope from MARKET_DATA_SCHEMA.md (v0.2.0).

    receive_ts_ms can be supplied by a connector that captured the local receive
    time before parsing. exchange_ts_ms and receive_ts_ms are never merged.
    """
    rx = int(receive_ts_ms) if receive_ts_ms is not None else now_ms()
    ing = int(ingest_ts_ms) if ingest_ts_ms is not None else rx
    flags = list(quality_flags or [])
    envelope = {
        "schema_version": SCHEMA_VERSION,
        "event_id": new_event_id(),
        "venue": venue,
        "market_type": market_type,
        "instrument_id": f"{venue}:{market_type}:{symbol}",
        "symbol": symbol,
        "event_type": event_type,
        "exchange_ts_ms": exchange_ts_ms,
        "receive_ts_ms": rx,
        "receive_mono_ns": int(receive_mono_ns) if receive_mono_ns is not None else None,
        "ingest_ts_ms": ing,
        "sequence_id": sequence_id,
        "prev_sequence_id": prev_sequence_id,
        "stream": stream,
        "source": source,
        "data_quality": {
            "status": quality_status,
            "flags": flags,
            "confidence": confidence,
            "latency_ms": (rx - int(exchange_ts_ms)) if exchange_ts_ms is not None else None,
        },
        "payload": payload,
    }
    return envelope


@dataclass
class Position:
    id: str
    symbol: str
    side: str  # LONG | SHORT
    qty: float
    entry: float
    stop: float
    target: float
    opened_at_ms: int
    entry_bar_ts: int
    strategy: str
    confidence: float
    risk_amount: float
    entry_fee: float
    notional: float
    rationale: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Position":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


@dataclass
class Trade:
    id: str
    symbol: str
    side: str
    qty: float
    entry: float
    exit: float
    stop: float
    target: float
    opened_at_ms: int
    closed_at_ms: int
    pnl: float
    pnl_pct: float
    r_multiple: float
    fees: float
    exit_reason: str  # STOP | TARGET | MANUAL | TIME | KILL_SWITCH
    strategy: str
    confidence: float
    equity_after: float
    rationale: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def safe_float(x: Any, default: float | None = None) -> float | None:
    try:
        if x is None or x == "":
            return default
        v = float(x)
        if v != v:  # NaN
            return default
        return v
    except (TypeError, ValueError):
        return default


def log(msg: str) -> None:
    print(f"[yq] {msg}", flush=True)
