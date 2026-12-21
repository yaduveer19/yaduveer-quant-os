"""Paper broker: simulated execution only. No exchange keys, no real orders.

State machine: CREATED -> FILLED (paper market fill) and exit by STOP / TARGET /
KILL_SWITCH / MANUAL. Idempotent client order IDs. State is persisted atomically
to data/paper_state.json. Every fill and close is written to the SQLite ledger.
"""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from .core import DATA_DIR, Trade, log, now_ms, read_json, write_json_atomic


def _utc_day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")


class PaperBroker:
    def __init__(self, cfg: dict, store: Any = None, state_path=None) -> None:
        self.cfg = cfg
        self.store = store
        self.path = state_path or (DATA_DIR / "paper_state.json")
        self._lock = threading.RLock()
        self.state = self._load()
        self._roll_day(now_ms())

    # ------------------------------------------------------------- persistence
    def _fresh_state(self) -> dict:
        start = float(self.cfg.get("paper", {}).get("starting_equity_usd",
                                                      self.cfg.get("challenge", {}).get("start_inr", 1000.0) /
                                                      self.cfg.get("challenge", {}).get("usd_inr", 90.0)))
        return {
            "starting_equity": start,
            "cash": start,
            "positions": {},
            "trades": [],
            "last_bar_by_symbol": {},
            "consecutive_losses": 0,
            "cooldown_until_ms": 0,
            "kill_switch": False,
            "kill_switch_at_ms": None,
            "peak_equity": start,
            "day_date": _utc_day(now_ms()),
            "day_start_equity": start,
            "created_at_ms": now_ms(),
            "updated_at_ms": now_ms(),
            "mode": "PAPER",
        }

    def _load(self) -> dict:
        st = read_json(self.path, None)
        if not isinstance(st, dict) or "positions" not in st:
            return self._fresh_state()
        base = self._fresh_state()
        base.update(st)
        return base

    def _save(self) -> None:
        self.state["updated_at_ms"] = now_ms()
        write_json_atomic(self.path, self.state)

    def _audit(self, kind: str, data: dict) -> None:
        if self.store is not None:
            try:
                self.store.record_audit(kind, data)
            except Exception as exc:  # ledger must not break execution
                log(f"audit write failed: {exc}")

    # ------------------------------------------------------------- account math
    def _unrealized(self) -> float:
        total = 0.0
        for p in self.state["positions"].values():
            mark = p.get("mark") or p["entry"]
            sign = 1.0 if p["side"] == "LONG" else -1.0
            total += (mark - p["entry"]) * p["qty"] * sign
        return total

    def _roll_day(self, now: int) -> None:
        today = _utc_day(now)
        if self.state.get("day_date") != today:
            self.state["day_date"] = today
            self.state["day_start_equity"] = self.state["cash"] + self._unrealized()

    def _equity(self) -> float:
        return self.state["cash"] + self._unrealized()

    def account_snapshot(self, now: int | None = None) -> dict:
        now = now or now_ms()
        with self._lock:
            self._roll_day(now)
            equity = self._equity()
            peak = max(self.state.get("peak_equity", equity), equity)
            self.state["peak_equity"] = peak
            dd = (peak - equity) / peak * 100.0 if peak > 0 else 0.0
            day_start = self.state.get("day_start_equity") or self.state["starting_equity"]
            daily_pct = (equity - day_start) / day_start * 100.0 if day_start > 0 else 0.0
            trades = self.state["trades"]
            wins = [t for t in trades if t["pnl"] > 0]
            losses = [t for t in trades if t["pnl"] <= 0]
            gross_w = sum(t["pnl"] for t in wins)
            gross_l = -sum(t["pnl"] for t in losses)
            start = self.state["starting_equity"]
            return {
                "mode": "PAPER",
                "live_locked": True,
                "starting_equity": start,
                "equity": round(equity, 6),
                "cash_balance": round(self.state["cash"], 6),
                "unrealized_pnl": round(self._unrealized(), 6),
                "realized_pnl": round(self.state["cash"] - start, 6),
                "total_return_pct": round((equity / start - 1.0) * 100.0, 4) if start else 0.0,
                "peak_equity": round(peak, 6),
                "drawdown_pct": round(dd, 4),
                "day_start_equity": round(day_start, 6),
                "daily_pnl_pct": round(daily_pct, 4),
                "open_positions": len(self.state["positions"]),
                "open_symbols": sorted({p["symbol"] for p in self.state["positions"].values()}),
                "closed_trades": len(trades),
                "wins": len(wins),
                "losses": len(losses),
                "win_rate": round(len(wins) / len(trades), 4) if trades else None,
                "profit_factor": round(gross_w / gross_l, 3) if gross_l > 0 else (None if gross_w == 0 else 999.0),
                "avg_win": round(gross_w / len(wins), 6) if wins else None,
                "avg_loss": round(-gross_l / len(losses), 6) if losses else None,
                "avg_r_multiple": round(sum(t["r_multiple"] for t in trades) / len(trades), 4) if trades else None,
                "expectancy_usd": round(sum(t["pnl"] for t in trades) / len(trades), 6) if trades else None,
                "consecutive_losses": self.state.get("consecutive_losses", 0),
                "cooldown_until_ms": self.state.get("cooldown_until_ms", 0),
                "cooldown_active": self.state.get("cooldown_until_ms", 0) > now,
                "kill_switch": bool(self.state.get("kill_switch")),
                "kill_switch_at_ms": self.state.get("kill_switch_at_ms"),
                "updated_at_ms": now,
            }

    # ------------------------------------------------------------- orders
    def open_position(self, verdict: dict, decision: dict, symbol: str, bar_ts: int, now: int | None = None) -> dict | None:
        """Open a paper position from an APPROVED risk verdict. Idempotent per (symbol, bar)."""
        now = now or now_ms()
        with self._lock:
            if not verdict.get("approved") or verdict.get("side") not in ("BUY", "SELL"):
                return None
            if self.state.get("kill_switch"):
                return None
            if symbol in {p["symbol"] for p in self.state["positions"].values()}:
                return None
            if self.state["last_bar_by_symbol"].get(symbol) == bar_ts:
                return None  # one entry attempt per bar per symbol
            r = self.cfg.get("risk", {})
            fee_bps = float(r.get("taker_fee_bps", 5.0))
            slip_bps = float(r.get("slippage_bps", 2.0))
            side = verdict["side"]
            sign = 1.0 if side == "BUY" else -1.0
            entry = float(verdict["entry"]) * (1.0 + sign * slip_bps / 10_000.0)
            qty = float(verdict["qty"])
            notional = entry * qty
            entry_fee = notional * fee_bps / 10_000.0
            if entry_fee >= self.state["cash"] and self.state["cash"] <= 0:
                return None
            pid = "pos_" + uuid.uuid4().hex[:12]
            pos = {
                "id": pid, "client_order_id": "YQ-" + uuid.uuid4().hex[:16].upper(),
                "symbol": symbol, "side": "LONG" if side == "BUY" else "SHORT",
                "qty": qty, "entry": entry, "stop": float(verdict["stop"]),
                "target": float(verdict["target"]), "opened_at_ms": now,
                "entry_bar_ts": int(bar_ts), "strategy": "signal_council",
                "confidence": float(verdict.get("confidence_used") or 0.0),
                "risk_amount": float(verdict["risk_amount_usd"]),
                "entry_fee": entry_fee, "notional": notional,
                "mark": entry, "state": "FILLED",
                "rationale": list(decision.get("rationale_codes") or []),
            }
            self.state["cash"] -= entry_fee
            self.state["positions"][pid] = pos
            self.state["last_bar_by_symbol"][symbol] = int(bar_ts)
            self._save()
            self._audit("PAPER_ORDER_FILLED", {"position": pos, "verdict": verdict})
            return pos

    def _close_locked(self, pid: str, raw_price: float, reason: str, now: int) -> dict | None:
        pos = self.state["positions"].get(pid)
        if not pos:
            return None
        r = self.cfg.get("risk", {})
        fee_bps = float(r.get("taker_fee_bps", 5.0))
        slip_bps = float(r.get("slippage_bps", 2.0))
        long = pos["side"] == "LONG"
        price = raw_price
        if reason in ("STOP", "KILL_SWITCH", "MANUAL"):
            price = raw_price * (1.0 - slip_bps / 10_000.0) if long else raw_price * (1.0 + slip_bps / 10_000.0)
        gross = (price - pos["entry"]) * pos["qty"] * (1.0 if long else -1.0)
        exit_fee = price * pos["qty"] * fee_bps / 10_000.0
        net = gross - exit_fee
        self.state["cash"] += net
        del self.state["positions"][pid]
        fees_total = pos["entry_fee"] + exit_fee
        r_mult = net / pos["risk_amount"] if pos["risk_amount"] else 0.0
        trade = {
            "id": "trd_" + uuid.uuid4().hex[:12],
            "client_order_id": pos["client_order_id"], "symbol": pos["symbol"],
            "side": pos["side"], "qty": pos["qty"], "entry": pos["entry"], "exit": price,
            "stop": pos["stop"], "target": pos["target"],
            "opened_at_ms": pos["opened_at_ms"], "closed_at_ms": now,
            "pnl": round(net, 8),
            "pnl_pct": round(net / (pos["entry"] * pos["qty"]) * 100.0, 4) if pos["entry"] * pos["qty"] else 0.0,
            "r_multiple": round(r_mult, 4), "fees": round(fees_total, 8),
            "exit_reason": reason, "strategy": pos["strategy"],
            "confidence": pos["confidence"], "equity_after": round(self._equity(), 6),
            "rationale": pos.get("rationale", []),
        }
        self.state["trades"].append(trade)
        if len(self.state["trades"]) > 1000:
            self.state["trades"] = self.state["trades"][-1000:]
        if net < 0:
            self.state["consecutive_losses"] = int(self.state.get("consecutive_losses", 0)) + 1
        else:
            self.state["consecutive_losses"] = 0
        if self.state["consecutive_losses"] >= int(r.get("cooldown_after_losses", 2)):
            self.state["cooldown_until_ms"] = now + int(r.get("cooldown_minutes", 15)) * 60_000
        self.state["peak_equity"] = max(self.state.get("peak_equity", 0.0), self._equity())
        self._save()
        if self.store is not None:
            try:
                self.store.upsert_trade(trade)
            except Exception as exc:
                log(f"trade ledger write failed: {exc}")
        self._audit("PAPER_POSITION_CLOSED", trade)
        return trade

    def mark_prices(self, marks: dict[str, float], now: int | None = None) -> list[dict]:
        """Update marks and process stop/target exits. Returns closed trades."""
        now = now or now_ms()
        closed: list[dict] = []
        with self._lock:
            for pid, pos in list(self.state["positions"].items()):
                price = marks.get(pos["symbol"])
                if not price or price <= 0:
                    continue
                pos["mark"] = price
                long = pos["side"] == "LONG"
                if long:
                    if price <= pos["stop"]:
                        trade = self._close_locked(pid, min(price, pos["stop"]), "STOP", now)
                        if trade:
                            closed.append(trade)
                    elif price >= pos["target"]:
                        trade = self._close_locked(pid, pos["target"], "TARGET", now)
                        if trade:
                            closed.append(trade)
                else:
                    if price >= pos["stop"]:
                        trade = self._close_locked(pid, max(price, pos["stop"]), "STOP", now)
                        if trade:
                            closed.append(trade)
                    elif price <= pos["target"]:
                        trade = self._close_locked(pid, pos["target"], "TARGET", now)
                        if trade:
                            closed.append(trade)
            if not closed:
                self._save()
        return closed

    def close_manual(self, position_id: str, price: float, reason: str = "MANUAL", now: int | None = None):
        with self._lock:
            return self._close_locked(position_id, price, reason, now or now_ms())

    # ------------------------------------------------------------- kill switch
    def activate_kill_switch(self, marks: dict[str, float] | None = None, now: int | None = None) -> dict:
        now = now or now_ms()
        with self._lock:
            self.state["kill_switch"] = True
            self.state["kill_switch_at_ms"] = now
            closed = []
            marks = marks or {}
            for pid, pos in list(self.state["positions"].items()):
                price = marks.get(pos["symbol"]) or pos.get("mark") or pos["entry"]
                t = self._close_locked(pid, price, "KILL_SWITCH", now)
                if t:
                    closed.append(t)
            self._save()
            self._audit("KILL_SWITCH_ACTIVATED", {"closed_positions": len(closed), "ts": now})
            return {"kill_switch": True, "closed_trades": closed}

    def reset_kill_switch(self) -> dict:
        with self._lock:
            self.state["kill_switch"] = False
            self.state["kill_switch_at_ms"] = None
            self._save()
            self._audit("KILL_SWITCH_RESET_MANUAL", {"ts": now_ms()})
            return self.account_snapshot()

    def reset(self, starting_equity: float | None = None) -> dict:
        with self._lock:
            if starting_equity is not None:
                self.cfg.setdefault("paper", {})["starting_equity_usd"] = float(starting_equity)
            self.state = self._fresh_state()
            self._save()
            self._audit("PAPER_ACCOUNT_RESET", {"starting_equity": self.state["starting_equity"], "ts": now_ms()})
            return self.account_snapshot()

    def positions_list(self) -> list[dict]:
        with self._lock:
            out = []
            for p in self.state["positions"].values():
                mark = p.get("mark") or p["entry"]
                sign = 1.0 if p["side"] == "LONG" else -1.0
                upnl = (mark - p["entry"]) * p["qty"] * sign
                out.append({**p, "unrealized_pnl": round(upnl, 6),
                            "unrealized_pct": round(upnl / (p["entry"] * p["qty"]) * 100.0, 4) if p["entry"] * p["qty"] else 0.0,
                            "notional": round(p["notional"], 6)})
            return out

    def trades_list(self, limit: int = 100) -> list[dict]:
        with self._lock:
            return list(reversed(self.state["trades"][-limit:]))

    def last_bar(self, symbol: str) -> int | None:
        with self._lock:
            return self.state["last_bar_by_symbol"].get(symbol)
