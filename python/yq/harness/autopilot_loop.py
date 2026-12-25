"""Autonomous Trading Harness Loop (Phase 18).

Thread-safe background runner that continuously:
- Fetches unified WorldDataHub snapshot + real 1h/4h candle features
- Calls TradingHarnessBrain.evaluate for each active symbol
- Checks UnifiedExecutionEngine kill-switch and open positions
- Manages deterministic stop-loss / take-profit / trailing-stop exits
- Submits new entries when decision passes confidence + risk guards
- Tracks cycle count, PnL, positions, events; writes JSONL audit log
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core import DATA_DIR, now_ms, safe_float

log = logging.getLogger(__name__)
from ..data.world_data_hub import (
    build_unified_snapshot,
    fetch_recent_ohlcv,
    _compute_1h_momentum_bps,
    _compute_4h_trend_direction,
    _compute_14bar_atr_bps,
)
from .trading_brain import TradingHarnessBrain
from ..execution.ccxt_executor import (
    UnifiedExecutionEngine,
    LiveExecutionBlockedError,
    CANONICAL_SYMBOLS,
)


CANONICAL_6 = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT"]


class HarnessAutopilotLoop:
    def __init__(
        self,
        interval_seconds: int = 60,
        min_confidence: float = 0.65,
        symbols: Optional[List[str]] = None,
        data_dir=None,
        engine: Optional[UnifiedExecutionEngine] = None,
        brain: Optional[TradingHarnessBrain] = None,
        trailing_stop_bps: float = 100.0,
        risk_per_trade_usd: float = 50.0,
        quantity: float = 0.001,
    ):
        self.interval_seconds = max(5, int(interval_seconds))
        self.min_confidence = float(min_confidence)
        self.symbols = symbols or list(CANONICAL_6)
        root = Path(data_dir) if data_dir else DATA_DIR
        self.data_dir = root
        self.audit_dir = root / "harness_audit"
        self.audit_dir.mkdir(parents=True, exist_ok=True)
        self.audit_path = self.audit_dir / "autopilot.jsonl"

        # Phase 21: read active mode, risk limits and keys from exchange_settings.
        self.engine = engine if engine is not None else UnifiedExecutionEngine(data_dir=str(root))
        self.brain = brain if brain is not None else TradingHarnessBrain(data_dir=str(root))

        self.trailing_stop_bps = float(trailing_stop_bps)
        self.risk_per_trade_usd = float(risk_per_trade_usd)
        self.quantity = float(quantity)

        # Phase 19: register best validated strategy from 365d validation report
        self.best_validated_strategy = self._load_best_validated_strategy()

        # State
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._lock = threading.RLock()

        self.cycle_count = 0
        self.last_tick_ts = None
        self._positions: Dict[str, Dict[str, Any]] = {}  # symbol -> position info
        self._realized_pnl = 0.0
        self._events: deque = deque(maxlen=50)
        self._last_error: Optional[str] = None

    @staticmethod
    def _load_best_validated_strategy() -> Optional[str]:
        """Load the best validated strategy id from the Phase 19 365d report (if present)."""
        try:
            import json
            from ..core import DATA_DIR
            # try reports dir relative to project root
            candidates = [
                Path("reports/phase19/STRATEGY_VALIDATION_365D.json"),
                Path(__file__).resolve().parents[3] / "reports" / "phase19" / "STRATEGY_VALIDATION_365D.json",
            ]
            for p in candidates:
                if p.exists():
                    data = json.loads(p.read_text(encoding="utf-8"))
                    lb = data.get("leaderboard") or []
                    if not lb:
                        return None
                    # pick by holdout_net_return_pct desc, then holdout_trades desc
                    ranked = sorted(lb, key=lambda r: (float(r.get("holdout_net_return_pct") or -1e9), int(r.get("holdout_trades") or 0)), reverse=True)
                    return str(ranked[0].get("strategy_id")) if ranked else None
        except Exception:
            return None
        return None

    # ---- public API ----
    def start(self):
        with self._lock:
            if self._running:
                return {"ok": True, "running": True, "message": "already running"}
            self._running = True
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run_loop, daemon=True, name="harness-autopilot")
            self._thread.start()
            return {"ok": True, "running": True, "interval_seconds": self.interval_seconds}

    def stop(self):
        with self._lock:
            self._running = False
            self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5.0)
        return {"ok": True, "running": False}

    def run_once(self) -> Dict[str, Any]:
        """Execute a single cycle synchronously."""
        return self._cycle()

    def status(self) -> Dict[str, Any]:
        with self._lock:
            positions = {k: dict(v) for k, v in self._positions.items()}
            # unrealized PnL
            unrealized = self._compute_unrealized_pnl()
            return {
                "running": self._running,
                "interval_seconds": self.interval_seconds,
                "min_confidence": self.min_confidence,
                "best_validated_strategy": self.best_validated_strategy,
                "strategy_playbook": "trend_breakout_4h_1d (1d) + Live OFI/Microprice",
                "mode": self.engine.mode,
                "exchange": getattr(self.engine, "exchange_venue", "delta_india"),
                "risk_profile": getattr(self.engine, "risk_profile", "BALANCED"),
                "autopilot_started_by_launcher": getattr(self, "_started_by_launcher", False),
                "cycle_count": self.cycle_count,
                "last_tick_ts": self.last_tick_ts,
                "open_positions": positions,
                "realized_pnl": round(self._realized_pnl, 4),
                "unrealized_pnl": round(unrealized, 4),
                "recent_events": list(self._events)[-20:],
                "last_error": self._last_error,
            }

    # ---- internal ----
    def _run_loop(self):
        while not self._stop_event.is_set():
            try:
                self._cycle()
            except Exception as exc:
                self._last_error = str(exc)
                log.warning("autopilot cycle error: %s", exc)
            # wait for interval or stop
            self._stop_event.wait(self.interval_seconds)

    def _cycle(self) -> Dict[str, Any]:
        try:
            self.engine.reload_settings()
        except Exception:
            pass
        cycle_start = now_ms()
        self.last_tick_ts = cycle_start
        events_this_cycle = []

        # 1. Fetch unified snapshot
        snapshot = build_unified_snapshot(self.symbols)

        # 2. Fetch real 1h/4h candle features across symbols
        features: Dict[str, Dict[str, Any]] = {}
        for sym in self.symbols:
            bars_1h = fetch_recent_ohlcv(sym, "1h", 50)
            bars_4h = fetch_recent_ohlcv(sym, "4h", 50)
            features[sym] = {
                "bars_1h": bars_1h,
                "bars_4h": bars_4h,
                "momentum_1h_bps": _compute_1h_momentum_bps(bars_1h),
                "trend_4h": _compute_4h_trend_direction(bars_4h),
                "atr_14_bps": _compute_14bar_atr_bps(bars_1h),
            }

        # 3. Check kill switch
        kill_switch_active = getattr(self.engine, "kill_switch_active", False)
        if kill_switch_active:
            # Auto-halt: do not submit new entries; still manage exits
            self._manage_exits(snapshot, features, events_this_cycle, allow_entries=False)
            self._finalize_cycle(cycle_start, events_this_cycle, "kill_switch_active")
            return {"ok": True, "cycle": self.cycle_count, "halted": True, "reason": "KILL_SWITCH_ACTIVE"}

        # 4. Manage exits on open positions
        self._manage_exits(snapshot, features, events_this_cycle, allow_entries=True)

        # 5. Evaluate brain + submit entries
        for sym in self.symbols:
            try:
                snap_sym = build_unified_snapshot([sym])
                # reuse full snapshot's symbol data if available
                if sym in snapshot.get("symbols", {}):
                    snap_sym = snapshot
                result = self.brain.evaluate(
                    snap_sym,
                    symbol=sym,
                    bars_1h=features[sym]["bars_1h"],
                    bars_4h=features[sym]["bars_4h"],
                )
                decision = result.get("llm_decision", {})
                action = decision.get("action", "FLAT")
                confidence = float(decision.get("confidence", 0.0))
                scenario = decision.get("scenario", "")

                if action in ("LONG", "SHORT") and confidence >= self.min_confidence:
                    # Pre-trade risk guards
                    if sym not in CANONICAL_SYMBOLS:
                        events_this_cycle.append({"type": "skip", "symbol": sym, "reason": "NON_CANONICAL"})
                        continue
                    if sym in self._positions:
                        events_this_cycle.append({"type": "skip", "symbol": sym, "reason": "ALREADY_IN_POSITION"})
                        continue
                    # Determine side
                    side = "BUY" if action == "LONG" else "SELL"
                    # Get mark price
                    mark = self._get_mark_price(snapshot, sym)
                    if mark is None or mark <= 0:
                        events_this_cycle.append({"type": "skip", "symbol": sym, "reason": "NO_MARK_PRICE"})
                        continue
                    # Mandatory SL/TP
                    sl_bps = float(decision.get("stop_loss_bps", 50.0))
                    tp_bps = float(decision.get("take_profit_bps", 150.0))
                    if sl_bps <= 0:
                        sl_bps = 50.0
                    if tp_bps <= 0:
                        tp_bps = 150.0
                    if side == "BUY":
                        sl_price = mark * (1.0 - sl_bps / 10000.0)
                        tp_price = mark * (1.0 + tp_bps / 10000.0)
                    else:
                        sl_price = mark * (1.0 + sl_bps / 10000.0)
                        tp_price = mark * (1.0 - tp_bps / 10000.0)

                    # Submit order
                    try:
                        order_res = self.engine.place_order(
                            symbol=sym,
                            side=side,
                            order_type="MARKET",
                            quantity=self.quantity,
                            price=mark,
                            stop_loss=sl_price,
                            take_profit=tp_price,
                        )
                    except LiveExecutionBlockedError as e:
                        events_this_cycle.append({"type": "blocked", "symbol": sym, "reason": str(e)})
                        continue

                    if order_res.get("ok"):
                        fill_price = order_res.get("fill_price", mark)
                        self._positions[sym] = {
                            "symbol": sym,
                            "side": side,
                            "action": action,
                            "quantity": self.quantity,
                            "entry_price": fill_price,
                            "stop_loss": sl_price,
                            "take_profit": tp_price,
                            "trailing_stop": None,
                            "highest_mark": fill_price if side == "BUY" else None,
                            "lowest_mark": fill_price if side == "SELL" else None,
                            "scenario": scenario,
                            "confidence": confidence,
                            "opened_at": now_ms(),
                            "order_id": order_res.get("order_id"),
                        }
                        events_this_cycle.append({
                            "type": "entry",
                            "symbol": sym,
                            "side": side,
                            "action": action,
                            "scenario": scenario,
                            "confidence": confidence,
                            "fill_price": fill_price,
                            "stop_loss": sl_price,
                            "take_profit": tp_price,
                            "order_id": order_res.get("order_id"),
                        })
                    else:
                        events_this_cycle.append({
                            "type": "rejected",
                            "symbol": sym,
                            "reason": order_res.get("reason", order_res.get("error")),
                        })
                else:
                    events_this_cycle.append({
                        "type": "no_entry",
                        "symbol": sym,
                        "action": action,
                        "confidence": confidence,
                        "scenario": scenario,
                    })
            except Exception as exc:
                events_this_cycle.append({"type": "error", "symbol": sym, "error": str(exc)})
                log.warning("autopilot symbol %s error: %s", sym, exc)

        self._finalize_cycle(cycle_start, events_this_cycle, "ok")
        return {"ok": True, "cycle": self.cycle_count, "events": events_this_cycle}

    def _manage_exits(self, snapshot, features, events_out, allow_entries=True):
        """Manage SL/TP/trailing-stop exits on open positions."""
        to_close = []
        for sym, pos in list(self._positions.items()):
            mark = self._get_mark_price(snapshot, sym)
            if mark is None or mark <= 0:
                continue
            side = pos["side"]
            entry = pos["entry_price"]
            qty = pos["quantity"]

            # Phase 22: ATR trailing stop for CHALLENGE_AGGRESSIVE profile.
            trail_bps = self.trailing_stop_bps
            try:
                from .trading_brain import load_active_risk_profile
                prof = load_active_risk_profile()
                if prof.get("atr_trailing_stop"):
                    atr_bps = safe_float(((features or {}).get(sym) or {}).get("atr_14_bps")) or 0.0
                    if atr_bps > 0:
                        trail_bps = max(trail_bps, atr_bps * 2.0)
            except Exception:
                pass

            # Update trailing extremes
            if side == "BUY":
                if pos.get("highest_mark") is None or mark > pos["highest_mark"]:
                    pos["highest_mark"] = mark
                    # trailing stop: trail by trailing_stop_bps below highest
                    new_trail = mark * (1.0 - trail_bps / 10000.0)
                    if pos.get("trailing_stop") is None or new_trail > pos["trailing_stop"]:
                        pos["trailing_stop"] = new_trail
            else:
                if pos.get("lowest_mark") is None or mark < pos["lowest_mark"]:
                    pos["lowest_mark"] = mark
                    new_trail = mark * (1.0 + trail_bps / 10000.0)
                    if pos.get("trailing_stop") is None or new_trail < pos["trailing_stop"]:
                        pos["trailing_stop"] = new_trail

            # Check exits
            exit_reason = None
            sl = pos.get("stop_loss")
            tp = pos.get("take_profit")
            trail = pos.get("trailing_stop")

            if side == "BUY":
                if sl is not None and mark <= sl:
                    exit_reason = "STOP_LOSS"
                elif tp is not None and mark >= tp:
                    exit_reason = "TAKE_PROFIT"
                elif trail is not None and mark <= trail and trail > (entry or 0):
                    # trailing stop triggered (only after some profit)
                    exit_reason = "TRAILING_STOP"
            else:
                if sl is not None and mark >= sl:
                    exit_reason = "STOP_LOSS"
                elif tp is not None and mark <= tp:
                    exit_reason = "TAKE_PROFIT"
                elif trail is not None and mark >= trail and trail < (entry or 1e18):
                    exit_reason = "TRAILING_STOP"

            if exit_reason:
                to_close.append((sym, pos, mark, exit_reason))

        for sym, pos, mark, reason in to_close:
            self._close_position(sym, pos, mark, reason, events_out)

    def _close_position(self, sym, pos, mark, reason, events_out):
        side = pos["side"]
        qty = pos["quantity"]
        entry = pos["entry_price"]
        # close side is opposite
        close_side = "SELL" if side == "BUY" else "BUY"
        try:
            order_res = self.engine.place_order(
                symbol=sym,
                side=close_side,
                order_type="MARKET",
                quantity=qty,
                price=mark,
                stop_loss=mark * 0.99 if close_side == "BUY" else mark * 1.01,  # dummy SL for risk guard
            )
        except LiveExecutionBlockedError as e:
            events_out.append({"type": "exit_blocked", "symbol": sym, "reason": str(e)})
            return
        if order_res.get("ok"):
            fill_price = order_res.get("fill_price", mark)
            if side == "BUY":
                pnl = (fill_price - entry) * qty
            else:
                pnl = (entry - fill_price) * qty
            self._realized_pnl += pnl
            del self._positions[sym]
            events_out.append({
                "type": "exit",
                "symbol": sym,
                "reason": reason,
                "entry_price": entry,
                "exit_price": fill_price,
                "pnl": round(pnl, 4),
                "order_id": order_res.get("order_id"),
            })
        else:
            events_out.append({"type": "exit_rejected", "symbol": sym, "reason": order_res.get("reason", order_res.get("error"))})

    def _get_mark_price(self, snapshot, sym):
        # Try snapshot first
        sym_data = snapshot.get("symbols", {}).get(sym, {})
        for ex_name in ("binance", "bybit"):
            d = sym_data.get(ex_name, {})
            if isinstance(d, dict) and d.get("last") is not None:
                return safe_float(d.get("last"))
        # Fallback to ccxt ticker
        try:
            import ccxt
            ex = ccxt.binance()
            t = ex.fetch_ticker(sym)
            if isinstance(t, dict):
                return safe_float(t.get("last"))
        except Exception:
            pass
        return None

    def _compute_unrealized_pnl(self):
        total = 0.0
        try:
            snapshot = build_unified_snapshot(self.symbols)
        except Exception:
            return 0.0
        for sym, pos in self._positions.items():
            mark = self._get_mark_price(snapshot, sym)
            if mark is None:
                continue
            entry = pos["entry_price"]
            qty = pos["quantity"]
            if pos["side"] == "BUY":
                total += (mark - entry) * qty
            else:
                total += (entry - mark) * qty
        return total

    def _finalize_cycle(self, cycle_start, events, status_str):
        with self._lock:
            self.cycle_count += 1
            self.last_tick_ts = now_ms()
            for ev in events:
                rec = {"ts_ms": now_ms(), "cycle": self.cycle_count, **ev}
                self._events.append(rec)
                try:
                    with open(self.audit_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps(rec, default=str) + "\n")
                except Exception as exc:
                    log.warning("autopilot audit write failed: %s", exc)
            # also write a cycle summary
            summary = {
                "ts_ms": now_ms(),
                "cycle": self.cycle_count,
                "status": status_str,
                "events_count": len(events),
                "open_positions": len(self._positions),
                "realized_pnl": round(self._realized_pnl, 4),
            }
            try:
                with open(self.audit_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"type": "cycle_summary", **summary}, default=str) + "\n")
            except Exception:
                pass


# Singleton for API use
_autopilot_singleton = None


def get_autopilot() -> HarnessAutopilotLoop:
    global _autopilot_singleton
    if _autopilot_singleton is None:
        _autopilot_singleton = HarnessAutopilotLoop()
    return _autopilot_singleton


def reset_autopilot():
    global _autopilot_singleton
    if _autopilot_singleton is not None:
        try:
            _autopilot_singleton.stop()
        except Exception:
            pass
    _autopilot_singleton = None
