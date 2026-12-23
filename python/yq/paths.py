"""Canonical repo/data path resolver (Phase 14.4).

Single source of truth for repository, data, historical, market store and report
paths. Reconciles the two historical layouts that exist in this repo:
  - data/historical/historical/{klines,funding}/...  (nested, current)
  - data/historical/{klines,funding}/...             (flat, legacy)
Both are searched, nested first. Existing Parquet files are never moved or
deleted by this module.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = Path(os.environ.get("YQ_DATA_DIR", str(REPO_ROOT / "data")))
HISTORICAL_NESTED_ROOT = DATA_ROOT / "historical" / "historical"
HISTORICAL_FLAT_ROOT = DATA_ROOT / "historical"
MARKET_STORE_ROOT = DATA_ROOT / "market"
REPORTS_ROOT = REPO_ROOT / "reports"
CONFIG_ROOT = REPO_ROOT / "config"
EVIDENCE_ROOT = DATA_ROOT / "evidence"
RESEARCH_ROOT = DATA_ROOT / "research"

HISTORICAL_LAYOUTS = ("nested", "flat")


def historical_roots(repo_root: Path | None = None) -> list[Path]:
    """Return historical roots in search order (nested first, then flat)."""
    if repo_root is not None:
        base = Path(repo_root) / "data" / "historical"
        return [base / "historical", base]
    return [HISTORICAL_NESTED_ROOT, HISTORICAL_FLAT_ROOT]


def historical_root(repo_root: Path | None = None) -> Path:
    """Primary historical root: the first candidate that contains klines/funding."""
    cands = historical_roots(repo_root)
    for c in cands:
        if (c / "klines").exists() or (c / "funding").exists():
            return c
    return cands[0]


# Module-level alias kept for callers that expect a constant.
HISTORICAL_ROOT = historical_root()


def detect_historical_layout(repo_root: Path | None = None) -> dict[str, Any]:
    """Report which historical layouts exist and whether Parquet files are visible."""
    out: dict[str, Any] = {"layouts": {}, "primary": None, "parquet_files": 0}
    for name, root in zip(HISTORICAL_LAYOUTS, historical_roots(repo_root)):
        klines = root / "klines"
        funding = root / "funding"
        exists = root.exists()
        has_klines = klines.exists()
        has_funding = funding.exists()
        n_files = 0
        if exists:
            try:
                if name == "flat" and (root / "historical").exists():
                    # Do not double-count the nested layout inside the flat root.
                    n_files = sum(1 for sub in ("klines", "funding")
                                  if (root / sub).exists()
                                  for _ in (root / sub).rglob("*.parquet"))
                else:
                    n_files = sum(1 for _ in root.rglob("*.parquet"))
            except OSError:
                n_files = 0
        out["layouts"][name] = {
            "root": str(root), "exists": exists, "has_klines": has_klines,
            "has_funding": has_funding, "parquet_files": n_files,
        }
        out["parquet_files"] += n_files
        if out["primary"] is None and (has_klines or has_funding):
            out["primary"] = name
    return out


def historical_dataset_dir(kind: str, symbol: str, interval: str | None = None,
                           repo_root: Path | None = None) -> Path | None:
    """Locate a historical klines/funding directory across both layouts.

    kind is 'klines' or 'funding'. Returns the first existing directory or None.
    """
    sym = str(symbol).upper()
    for root in historical_roots(repo_root):
        if kind == "klines":
            d = root / "klines" / sym / str(interval or "1h")
        elif kind == "funding":
            d = root / "funding" / sym
        else:
            d = root / kind / sym
        if d.exists():
            return d
    return None


def historical_klines_files(symbol: str, interval: str = "1h",
                            repo_root: Path | None = None) -> list[Path]:
    d = historical_dataset_dir("klines", symbol, interval, repo_root)
    return sorted(d.glob("*.parquet")) if d else []


def historical_funding_files(symbol: str, repo_root: Path | None = None) -> list[Path]:
    d = historical_dataset_dir("funding", symbol, None, repo_root)
    return sorted(d.glob("*.parquet")) if d else []


def load_symbol_config(repo_root: Path | None = None) -> dict[str, Any]:
    """Read the canonical symbol configuration (config/default.json)."""
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    for name in ("default.json", "local.json"):
        fp = root / "config" / name
        if fp.exists():
            try:
                cfg = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(cfg, dict):
                    return cfg
            except (OSError, ValueError):
                continue
    return {}


def resolve_symbols(repo_root: Path | None = None) -> list[str]:
    """Return canonical enabled symbols from repo config. No hardcoded list."""
    cfg = load_symbol_config(repo_root)
    stream_syms = (cfg.get("stream") or {}).get("symbols")
    market_syms = (cfg.get("market") or {}).get("watchlist")
    raw = stream_syms or market_syms or []
    out: list[str] = []
    for s in raw:
        sym = str(s).strip().upper()
        if sym and sym not in out:
            out.append(sym)
    return out


def resolve_symbols_or_env(repo_root: Path | None = None) -> list[str]:
    """resolve_symbols() with optional YQ_SYMBOLS override (comma separated)."""
    env = os.environ.get("YQ_SYMBOLS")
    if env:
        out: list[str] = []
        for s in env.split(","):
            sym = s.strip().upper()
            if sym and sym not in out:
                out.append(sym)
        if out:
            return out
    return resolve_symbols(repo_root)


def repo_paths() -> dict[str, str]:
    """Return all canonical paths as strings for diagnostics / reports."""
    return {
        "repo_root": str(REPO_ROOT),
        "data_root": str(DATA_ROOT),
        "historical_root": str(HISTORICAL_ROOT),
        "historical_nested_root": str(HISTORICAL_NESTED_ROOT),
        "historical_flat_root": str(HISTORICAL_FLAT_ROOT),
        "market_store_root": str(MARKET_STORE_ROOT),
        "reports_root": str(REPORTS_ROOT),
        "config_root": str(CONFIG_ROOT),
        "evidence_root": str(EVIDENCE_ROOT),
        "research_root": str(RESEARCH_ROOT),
    }
