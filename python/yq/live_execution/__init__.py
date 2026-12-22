"""YADUVEER QUANT OS — Phase 13 Live Trading Infrastructure.

This package builds the real-exchange trading architecture: exchange connectivity,
real-time market data, order management, execution quality, risk controls,
account reconciliation, strategy-to-execution bridge, and controlled authorization.

SAFETY INVARIANT: LIVE_AUTHORIZED = UNREACHABLE.
Real-money order submission is disabled by default and requires a separate,
explicit human-controlled authorization process that is NOT implemented in this phase.

No real orders are placed during development or testing.
No credentials are stored or logged.
Paper trading, mission accounting, and real account state are kept separate.

Phase 13 must not weaken Phase 12 safety restrictions.
"""
from __future__ import annotations

LIVE_AUTHORIZED = "UNREACHABLE"
LIVE_EXECUTION_VERSION = "live_execution_v1"

__all__ = ["LIVE_AUTHORIZED", "LIVE_EXECUTION_VERSION"]
