"""Authorization Gate for Controlled Real-Trading.

Invariant: LIVE_AUTHORIZED = UNREACHABLE until explicit human authorization process
is completed and independently verified.

Requirements:
- Exchange API credentials never printed or written into logs
- Never request withdrawal or transfer permissions
- Prefer API keys with trading permissions disabled during development
- Environment-based secrets or secure credential store
- Never commit credentials
- Never send credentials to LLM providers
- Never let an agent grant itself additional permissions
- Require explicit human approval for every real-money order
- Approval must include: exchange, symbol, side, quantity, order type, price,
  estimated fees, estimated slippage, margin impact, stop-loss, max possible loss estimate
- Approval must expire
- Any material change to an order requires fresh approval
- Any risk violation blocks the order
- Any stale market data blocks the order
- Any reconciliation mismatch blocks the order
"""
from __future__ import annotations

import time
import json
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from .. import LIVE_AUTHORIZED


class AuthorizationStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    STALE_DATA = "STALE_DATA"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"


@dataclass
class ApprovalRequest:
    """Complete request for human approval of a real-money order."""
    request_id: str = field(default_factory=lambda: f"req-{time.time()}_{uuid.uuid4().hex[:8].upper()}")
    order: dict = field(default_factory=dict)
    approved: bool = False
    status: str = AuthorizationStatus.PENDING.value
    approved_by: Optional[str] = None
    approved_ms: Optional[int] = None
    expires_ms: int = field(default_factory=lambda: int(time.time() * 1000) + 300_000)  # 5 min default
    created_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    # Required approval fields
    exchange: str = ""
    symbol: str = ""
    side: str = ""
    qty: float = 0.0
    order_type: str = ""
    price: Optional[float] = None
    estimated_fees: float = 0.0
    estimated_slippage_bps: float = 0.0
    margin_impact_usd: float = 0.0
    stop_loss_price: Optional[float] = None
    max_possible_loss_usd: float = 0.0

    # Blocking conditions
    data_freshness_ok: bool = True
    reconciliation_ok: bool = True
    risk_veto: bool = True
    kill_switch_active: bool = False

    def to_dict(self) -> dict:
        return {
            "request_id": self.request_id,
            "approved": self.approved,
            "status": self.status,
            "approved_by": self.approved_by,
            "approved_ms": self.approved_ms,
            "expires_ms": self.expires_ms,
            "created_ms": self.created_ms,
            # Order details
            "exchange": self.exchange,
            "symbol": self.symbol,
            "side": self.side,
            "qty": self.qty,
            "order_type": self.order_type,
            "price": self.price,
            "estimated_fees": self.estimated_fees,
            "estimated_slippage_bps": self.estimated_slippage_bps,
            "margin_impact_usd": self.margin_impact_usd,
            "stop_loss_price": self.stop_loss_price,
            "max_possible_loss_usd": self.max_possible_loss_usd,
            # Blocking conditions
            "data_freshness_ok": self.data_freshness_ok,
            "reconciliation_ok": self.reconciliation_ok,
            "risk_veto": self.risk_veto,
            "kill_switch_active": self.kill_switch_active,
        }

    def is_expired(self) -> bool:
        return int(time.time() * 1000) > self.expires_ms

    def is_approved(self) -> bool:
        return self.status == AuthorizationStatus.APPROVED.value and self.approved

    def check_blocking_conditions(self, order_context: dict) -> dict:
        """Check all blocking conditions and return dict with results."""
        return {
            "data_freshness_ok": self.data_freshness_ok and order_context.get("data_freshness_ok", True),
            "reconciliation_ok": self.reconciliation_ok and order_context.get("reconciliation_ok", True),
            "risk_veto": self.risk_veto and order_context.get("risk_veto", True),
            "kill_switch_active": self.kill_switch_active and order_context.get("kill_switch_active", False),
            "approval_expired": self.is_expired(),
            "any_blocked": not all([
                self.data_freshness_ok and order_context.get("data_freshness_ok", True),
                self.reconciliation_ok and order_context.get("reconciliation_ok", True),
                self.risk_veto and order_context.get("risk_veto", True),
                not self.kill_switch_active and not order_context.get("kill_switch_active", False),
                not self.is_expired(),
            ]),
        }


@dataclass
class AuthorizationGate:
    """Manages the authorization gate for real-money orders."""
    live_authorized: bool = False  # Always False until explicit human process
    _pending_requests: dict[str, ApprovalRequest] = field(default_factory=dict, init=False, repr=False)
    _approved_requests: dict[str, ApprovalRequest] = field(default_factory=dict, init=False, repr=False)

    def request_approval(self, exchange: str, symbol: str, side: str, qty: float,
                         order_type: str, price: Optional[float] = None,
                         estimated_fees: float = 0.0, estimated_slippage_bps: float = 0.0,
                         margin_impact_usd: float = 0.0, stop_loss_price: Optional[float] = None,
                         max_possible_loss_usd: float = 0.0, data_freshness_ok: bool = True,
                         reconciliation_ok: bool = True, risk_veto: bool = True,
                         kill_switch_active: bool = False) -> ApprovalRequest:
        """Create an approval request. LIVE_AUTHORIZED remains UNREACHABLE."""
        req = ApprovalRequest(
            request_id=f"req-{time.time()}_{uuid.uuid4().hex[:8].upper()}",
            exchange=exchange,
            symbol=symbol.upper(),
            side=side.upper(),
            qty=qty,
            order_type=order_type.upper(),
            price=price,
            estimated_fees=estimated_fees,
            estimated_slippage_bps=estimated_slippage_bps,
            margin_impact_usd=margin_impact_usd,
            stop_loss_price=stop_loss_price,
            max_possible_loss_usd=max_possible_loss_usd,
            data_freshness_ok=data_freshness_ok,
            reconciliation_ok=reconciliation_ok,
            risk_veto=risk_veto,
            kill_switch_active=kill_switch_active,
            status=AuthorizationStatus.PENDING.value,
            created_ms=int(time.time() * 1000),
        )
        self._pending_requests[req.request_id] = req
        return req

    def approve_request(self, request_id: str, approved_by: str) -> Optional[ApprovalRequest]:
        """Approve a request. Only if not expired."""
        req = self._pending_requests.get(request_id)
        if req is None:
            return None
        if req.is_expired():
            req.status = AuthorizationStatus.EXPIRED.value
            req.approved = False
            # Move to expired
            del self._pending_requests[request_id]
            self._approved_requests[request_id] = req
            return req
        req.approved = True
        req.status = AuthorizationStatus.APPROVED.value
        req.approved_by = approved_by
        req.approved_ms = int(time.time() * 1000)
        # Move from pending to approved
        del self._pending_requests[request_id]
        self._approved_requests[request_id] = req
        return req

    def reject_request(self, request_id: str, reason: str) -> Optional[ApprovalRequest]:
        """Reject a request."""
        req = self._pending_requests.get(request_id)
        if req is None:
            return None
        req.status = AuthorizationStatus.REJECTED.value
        req.approved = False
        del self._pending_requests[request_id]
        self._approved_requests[request_id] = req
        return req

    def get_pending(self) -> list[ApprovalRequest]:
        return list(self._pending_requests.values())

    def get_approved(self) -> list[ApprovalRequest]:
        return list(self._approved_requests.values())

    def get_expired(self) -> list[ApprovalRequest]:
        now = int(time.time() * 1000)
        expired = []
        to_remove = []
        for rid, req in self._pending_requests.items():
            if req.is_expired():
                req.status = AuthorizationStatus.EXPIRED.value
                expired.append(req)
                to_remove.append(rid)
        for rid in to_remove:
            del self._pending_requests[rid]
        # Also add from approved that expired
        for rid, req in self._approved_requests.items():
            if req.is_expired():
                expired.append(req)
        return expired

    def force_reject_all_pending(self) -> list[ApprovalRequest]:
        """Reject all pending approvals (e.g., on kill switch activation)."""
        rejected = list(self._pending_requests.values())
        for req in rejected:
            req.status = AuthorizationStatus.REJECTED.value
            req.approved = False
        self._approved_requests.clear()
        self._pending_requests.clear()
        return rejected

    def get_status(self) -> dict:
        return {
            "live_authorized": self.live_authorized,
            "pending_count": len(self._pending_requests),
            "approved_count": len(self._approved_requests),
            "expired_count": len(self.get_expired()),
            "any_pending": len(self._pending_requests) > 0,
            "live_authorized_constant": LIVE_AUTHORIZED,
        }

    def reset(self) -> None:
        """Reset all approvals. Only for testing."""
        self._pending_requests.clear()
        self._approved_requests.clear()


# Global gate instance
_global_gate: AuthorizationGate | None = None


def get_global_gate() -> AuthorizationGate:
    global _global_gate
    if _global_gate is None:
        _global_gate = AuthorizationGate()
    return _global_gate


def reset_global_gate() -> None:
    global _global_gate
    _global_gate = AuthorizationGate()
