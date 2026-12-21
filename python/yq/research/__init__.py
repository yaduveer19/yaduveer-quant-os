"""YADUVEER QUANT AI — Phase 4 Quant Research & Strategy Intelligence Engine.

Purely deterministic research modules separated by layer:
  A. Market Data contracts & provenance (contracts.py)
  B. Mathematical Feature Engineering (features.py)
  C. Order-Flow / Footprint / Absorption research (orderflow.py)
  D. Market Regime Engine (regime.py)
  E. Strategy Framework & Multi-Timeframe Analysis (strategies.py)
  F. Evidence-based Strategy Council (council.py)
  G. Research-Grade Backtesting (backtest.py)
  H. Statistical Validation & Leakage Detection (validation.py)
  I. ML Research Pipeline, Calibration & Drift (ml.py)
  J. Portfolio Research & Capital Challenge Simulator (portfolio.py)
  K. Future Live Execution Readiness Architecture — STRICTLY LOCKED (execution_readiness.py)

Nothing inside yq.research places orders or bypasses the deterministic Risk Engine.
"""
from __future__ import annotations

RESEARCH_SCHEMA_VERSION = "0.4.0"
RESEARCH_CALC_VERSION = "quant_research_v4.0"

__all__ = [
    "RESEARCH_SCHEMA_VERSION",
    "RESEARCH_CALC_VERSION",
]
