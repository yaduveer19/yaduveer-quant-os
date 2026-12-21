"""Deterministic Risk Engine (agent 29). Final veto. Independent of all agents.

Implements docs/RISK_ENGINE_SPEC.md for paper mode. Live trading is hard-locked.
Fail-closed: missing or stale inputs -> REJECT. Every rejection records codes.
"""
from __future__ import annotations

import math
from typing import Any

from .core import now_ms

MAINT_MARGIN_RATE = 0.004  # conservative maintenance margin assumption for buffer check


def _reject(verdict: dict, code: str) -> None:
    if code not in verdict["rejects"]:
        verdict["rejects"].append(code)


def evaluate_risk(
    decision: dict,
    account: dict,
    dq: dict,
    cfg: dict,
    *,
    now: int | None = None,
) -> dict:
    """Return a RiskVerdict.

    decision: Signal Council output (side BUY/SELL/NO_TRADE, entry, stop, target, confidence).
    account: PaperBroker.account_snapshot() or equivalent.
    dq: {"status", "age_ms", "flags", "confidence", "spread_bps"} for the symbol.
    """
    now = now or now_ms()
    r = cfg.get("risk", {})
    app = cfg.get("app", {})
    verdict: dict[str, Any] = {
        "agent": "risk_agent", "number": 29, "evaluated_at_ms": now,
        "approved": False, "action": "REJECT", "rejects": [], "notes": [],
        "side": None, "entry": None, "stop": None, "target": None,
        "qty": 0.0, "notional_usd": 0.0, "risk_amount_usd": 0.0,
        "risk_pct_equity": 0.0, "leverage_used": 0.0, "rr_gross": None,
        "rr_net": None, "ev_r": None, "confidence_used": None,
        "binding_constraint": None, "estimated_stop_loss_usd": None,
    }
    # 1. hard locks and halts
    if app.get("mode") == "LIVE_AUTHORIZED":
        _reject(verdict, "LIVE_AUTHORIZED_FORBIDDEN")
    if app.get("live_locked", True) is not True or app.get("mode") != "PAPER":
        _reject(verdict, "LIVE_LOCKED_PHASE1")
    if account.get("manual_trading_lock") or r.get("manual_trading_lock"):
        _reject(verdict, "MANUAL_TRADING_LOCK")
    if account.get("kill_switch"):
        _reject(verdict, "KILL_SWITCH_ACTIVE")
    if account.get("exchange_available") is False or (dq and dq.get("exchange_available") is False):
        _reject(verdict, "EXCHANGE_UNAVAILABLE")
    if account.get("drawdown_pct", 0.0) >= float(r.get("max_drawdown_pct", 10.0)):
        _reject(verdict, "MAX_DRAWDOWN_HALT")
    if account.get("drawdown_pct", 0.0) < 0:
        _reject(verdict, "INVALID_DRAWDOWN")
    if account.get("daily_pnl_pct", 0.0) <= -float(r.get("max_daily_loss_pct", 2.0)):
        _reject(verdict, "DAILY_LOSS_HALT")
    if account.get("cooldown_until_ms", 0) > now:
        _reject(verdict, "LOSS_STREAK_COOLDOWN")

    # 2. data quality & microstructure safety gates
    if not dq or dq.get("status") != "OK":
        _reject(verdict, "DATA_QUALITY_BLOCK")
    if dq and dq.get("book_valid") is False:
        _reject(verdict, "ORDER_BOOK_INVALID")
    age = dq.get("age_ms") if dq else None
    if age is None:
        _reject(verdict, "BOOK_FRESHNESS_UNKNOWN")
    elif age > float(r.get("stale_after_ms", 15000)):
        _reject(verdict, "STALE_DATA")
    spread_bps = dq.get("spread_bps") if dq else None
    if spread_bps is None:
        _reject(verdict, "SPREAD_UNKNOWN")
    elif spread_bps > float(r.get("max_spread_bps", 8.0)):
        _reject(verdict, "SPREAD_TOO_WIDE")
    est_slip = dq.get("estimated_slippage_bps") if dq else None
    if est_slip is not None and est_slip > float(r.get("max_slippage_bps", 15.0)):
        _reject(verdict, "SLIPPAGE_TOO_HIGH")
    fr_bps = dq.get("funding_rate_bps") if dq else None
    if fr_bps is not None and abs(float(fr_bps)) > float(r.get("max_funding_rate_bps", 15.0)):
        _reject(verdict, "FUNDING_RATE_EXTREME")

    # 3. decision must be a tradeable council output
    if decision.get("side") not in ("BUY", "SELL"):
        verdict["action"] = "NO_TRADE"
        verdict["rejects"] = ["NO_COUNCIL_TRADE"]
        return verdict
    entry = decision.get("entry")
    stop = decision.get("stop")
    target = decision.get("target")
    confidence = decision.get("confidence")
    if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in (entry, stop, target, confidence)):
        _reject(verdict, "MISSING_RISK_INPUTS")
        return verdict
    side = decision["side"]
    verdict.update({"side": side, "entry": entry, "stop": stop, "target": target, "confidence_used": confidence})
    if side == "BUY" and not (stop < entry < target):
        _reject(verdict, "INVALID_STOP_OR_TARGET")
    if side == "SELL" and not (target < entry < stop):
        _reject(verdict, "INVALID_STOP_OR_TARGET")
    stop_dist = abs(entry - stop)
    target_dist = abs(target - entry)
    if stop_dist <= 0 or entry <= 0:
        _reject(verdict, "INVALID_STOP_DISTANCE")
        return verdict
    verdict["rr_gross"] = round(target_dist / stop_dist, 4)

    # 4. costs and expected value (screening only: confidence is not yet calibrated)
    fee_bps = float(r.get("taker_fee_bps", 5.0))
    slip_bps = float(r.get("slippage_bps", 2.0))
    cost_price = entry * 2.0 * (fee_bps + slip_bps) / 10_000.0  # round trip
    cost_in_r = cost_price / stop_dist
    rr_net = (target_dist - cost_price) / (stop_dist + cost_price)
    ev_r = confidence * rr_net - (1.0 - confidence) * 1.0
    verdict["rr_net"] = round(rr_net, 4)
    verdict["ev_r"] = round(ev_r, 4)
    if rr_net < float(r.get("min_rr", 1.2)):
        _reject(verdict, "RR_AFTER_COSTS_TOO_LOW")
    if ev_r <= 0:
        _reject(verdict, "NEGATIVE_EXPECTED_VALUE")
    verdict["notes"].append("EV uses uncalibrated agent confidence; treat as screening, not probability.")

    # 5. portfolio limits
    equity = float(account.get("equity") or 0.0)
    if equity <= 0:
        _reject(verdict, "NO_EQUITY")
        return verdict
    open_positions = int(account.get("open_positions") or 0)
    if open_positions >= int(r.get("max_open_positions", 3)):
        _reject(verdict, "MAX_OPEN_POSITIONS")
    if decision.get("symbol") and decision["symbol"] in (account.get("open_symbols") or []):
        _reject(verdict, "POSITION_ALREADY_OPEN")
    acct_lev = account.get("gross_leverage")
    if acct_lev is not None and float(acct_lev) >= float(r.get("max_account_leverage", r.get("max_leverage", 3.0))):
        _reject(verdict, "MAX_ACCOUNT_LEVERAGE")
    corr_exp = account.get("correlated_exposure_pct")
    if corr_exp is not None and float(corr_exp) >= float(r.get("max_correlated_exposure_pct", 100.0)):
        _reject(verdict, "MAX_CORRELATED_EXPOSURE")

    # 6. position sizing (QF-069)
    risk_pct = float(r.get("risk_per_trade_pct", 0.5))
    risk_amount = equity * risk_pct / 100.0
    cost_frac = 2.0 * (fee_bps + slip_bps) / 10_000.0
    # fee-aware sizing: the risk budget covers stop distance AND round-trip costs
    per_unit_loss = stop_dist + entry * cost_frac
    qty = risk_amount / per_unit_loss
    caps: list[tuple[str, float]] = [("risk_budget", qty)]
    max_notional = float(r.get("max_notional_per_trade_usd", 25.0))
    caps.append(("notional_cap", max_notional / entry))
    max_lev = float(r.get("max_leverage", 3.0))
    caps.append(("leverage_cap", equity * max_lev / entry))
    caps.append(("margin_cap", equity * 0.8 * max_lev / entry))
    # liquidation buffer: distance to est. liq must be >= 5 stop distances and >= 2% of price
    liq_min_frac = max(float(r.get("min_liq_distance_pct", 2.0)) / 100.0,
                       float(r.get("min_liq_distance_stops", 5.0)) * stop_dist / entry)
    max_lev_liq = 1.0 / (liq_min_frac + MAINT_MARGIN_RATE)
    caps.append(("liquidation_buffer_cap", equity * max_lev_liq / entry))
    binding, cap_qty = min(caps, key=lambda x: x[1])
    qty = cap_qty
    lot = float(cfg.get("paper", {}).get("lot_step", 0.000001))
    if lot > 0:
        qty = math.floor(qty / lot) * lot
    qty = round(max(qty, 0.0), 10)
    notional = qty * entry
    if qty <= 0 or notional < float(r.get("min_notional_usd", 1.0)):
        _reject(verdict, "BELOW_MIN_NOTIONAL")
        return verdict
    leverage_used = notional / equity
    est_liq_dist_frac = (1.0 / max(leverage_used, 1e-9)) - MAINT_MARGIN_RATE
    if est_liq_dist_frac < liq_min_frac - 1e-9:
        _reject(verdict, "LIQUIDATION_BUFFER_INSUFFICIENT")
    est_loss = qty * per_unit_loss
    if est_loss > risk_amount * 1.02:
        _reject(verdict, "RISK_BUDGET_EXCEEDED")
    verdict.update({
        "qty": qty, "notional_usd": round(notional, 6),
        "risk_amount_usd": round(risk_amount, 6),
        "risk_pct_equity": round(est_loss / equity * 100.0, 4),
        "leverage_used": round(leverage_used, 4),
        "binding_constraint": binding,
        "estimated_stop_loss_usd": round(est_loss, 6),
    })
    if verdict["rejects"]:
        verdict["action"] = "REJECT"
        verdict["approved"] = False
        return verdict
    verdict["approved"] = True
    verdict["action"] = "APPROVE"
    verdict["rationale_codes"] = ["RISK_APPROVED", f"BINDING_{binding.upper()}"]
    return verdict


def risk_limits_for_ui(cfg: dict) -> list[dict]:
    r = cfg.get("risk", {})
    return [
        {"name": "Risk per trade (paper)", "value": f"{r.get('risk_per_trade_pct')}% equity", "note": "Hard cap; default 0.5%"},
        {"name": "Max daily loss", "value": f"{r.get('max_daily_loss_pct')}%", "note": "Breach pauses trading for the day"},
        {"name": "Max total drawdown", "value": f"{r.get('max_drawdown_pct')}%", "note": "Breach halts; manual review"},
        {"name": "Max leverage", "value": f"{r.get('max_leverage')}x", "note": "Paper simulation only; live locked"},
        {"name": "Max open positions", "value": str(r.get("max_open_positions")), "note": "One position per symbol"},
        {"name": "Max notional per trade", "value": f"${r.get('max_notional_per_trade_usd')}", "note": "Paper cap"},
        {"name": "Minimum RR after costs", "value": str(r.get("min_rr")), "note": "Fees + slippage included"},
        {"name": "Minimum council confidence", "value": str(r.get("min_confidence")), "note": "Uncalibrated agent confidence"},
        {"name": "Max spread at entry", "value": f"{r.get('max_spread_bps')} bps", "note": "REST book snapshot"},
        {"name": "Feed staleness limit", "value": f"{r.get('stale_after_ms')} ms", "note": "Book ticker age"},
        {"name": "Costs assumed", "value": f"{r.get('taker_fee_bps')} bps fee + {r.get('slippage_bps')} bps slippage per side", "note": "Round trip charged in EV"},
        {"name": "Loss-streak cooldown", "value": f"{r.get('cooldown_after_losses')} losses -> {r.get('cooldown_minutes')} min pause", "note": "Never increases size"},
        {"name": "Liquidation buffer", "value": f">= {r.get('min_liq_distance_stops')}x stop distance and >= {r.get('min_liq_distance_pct')}% of price", "note": "Simplified maintenance margin 0.4%"},
    ]
