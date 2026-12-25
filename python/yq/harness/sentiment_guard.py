"""Real-time Sentiment-Reversal & Structure-Break Auto-Cancel Guard (Phase 24).

Evaluates open LONG/SHORT positions on every autopilot cycle against:
- Abrupt sentiment / Fear-&-Greed shift
- Extreme funding-rate trap / flip against position
- Wide spread / liquidity stress spike
- Cross-venue divergence spike
- OFI / Stoikov microprice / queue imbalance severe reversal against position
- Dual-Pass Critic veto / brain action flipping opposite with high confidence

Strict safety invariants:
- Never widens stop-loss risk beyond the existing stop (monotonic tightening only).
- Never disables mandatory SL/TP.
- Pure, deterministic, network-free evaluation.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple

from ..core import now_ms, safe_float

SENTIMENT_REVERSAL_EXIT = "SENTIMENT_REVERSAL_EXIT"

ACTION_HOLD = "HOLD"
ACTION_TIGHTEN_SL = "TIGHTEN_SL"
ACTION_EMERGENCY_EXIT = "EMERGENCY_EXIT"

SEVERITY_INFO = "INFO"
SEVERITY_WARN = "WARN"
SEVERITY_CRITICAL = "CRITICAL"

KNOWN_VENUES = (
    "binance",
    "bybit",
    "hyperliquid",
    "delta_india",
    "coinbase",
    "deribit",
    "kraken_futures",
)

DEFAULT_GUARD_CONFIG: Dict[str, float] = {
    # Spread / liquidity stress (bps)
    "tighten_spread_bps": 15.0,
    "max_spread_bps": 20.0,
    # Cross-venue divergence (bps)
    "tighten_venue_divergence_bps": 40.0,
    "max_venue_divergence_bps": 60.0,
    # Funding rate (per 8h decimal, e.g. 0.0015 = 15 bps)
    "tighten_funding_rate": 0.0010,
    "extreme_funding_rate": 0.0015,
    # Fear & Greed Index (0..100)
    "fgi_fear_exit": 20.0,
    "fgi_greed_exit": 80.0,
    "fgi_drop_tighten": 10.0,
    "fgi_drop_exit": 20.0,
    # L1/L2 microstructure reversal thresholds
    "ofi_tighten_abs": 1.25,
    "ofi_exit_abs": 2.0,
    "microprice_skew_tighten_bps": 1.5,
    "microprice_skew_exit_bps": 2.5,
    "queue_imbalance_tighten": 0.35,
    "queue_imbalance_exit": 0.55,
    # Brain opposite flip confidence thresholds
    "opposite_action_warn_conf": 0.50,
    "opposite_action_min_conf": 0.70,
    # Monotonic SL tightening parameters
    "tighten_fraction": 0.5,
    "min_tighten_buffer_bps": 10.0,
}


@dataclass
class PositionGuardVerdict:
    action: str  # "HOLD" | "TIGHTEN_SL" | "EMERGENCY_EXIT"
    severity: str  # "INFO" | "WARN" | "CRITICAL"
    reasons: List[str] = field(default_factory=list)
    suggested_sl: Optional[float] = None
    timestamp_ms: int = field(default_factory=now_ms)
    metrics: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _is_long_side(position: Dict[str, Any]) -> bool:
    raw = str(position.get("side") or position.get("action") or "").upper().strip()
    return raw in ("BUY", "LONG")


def _extract_mark_price(position: Dict[str, Any], sym_data: Dict[str, Any]) -> Optional[float]:
    for venue in KNOWN_VENUES:
        d = sym_data.get(venue)
        if isinstance(d, dict):
            last = safe_float(d.get("last"))
            if last is not None and last > 0:
                return last
    for key in ("mark_price", "current_price", "highest_mark", "lowest_mark", "entry_price"):
        v = safe_float(position.get(key))
        if v is not None and v > 0:
            return v
    return None


def _extract_microstructure(sym_data: Dict[str, Any]) -> Dict[str, Any]:
    micro = sym_data.get("microstructure")
    if isinstance(micro, dict) and micro:
        return micro
    hl = sym_data.get("hyperliquid")
    if isinstance(hl, dict):
        hl_micro = hl.get("microstructure")
        if isinstance(hl_micro, dict) and hl_micro:
            return hl_micro
    return {}


def tighten_stop_monotonic(
    side: str,
    mark: Optional[float],
    existing_sl: Optional[float],
    tighten_fraction: float = 0.5,
    min_buffer_bps: float = 10.0,
) -> Optional[float]:
    """Return a stop-loss strictly no looser than ``existing_sl``.

    For LONG/BUY positions: ``new_sl >= existing_sl``.
    For SHORT/SELL positions: ``new_sl <= existing_sl``.
    """
    is_long = str(side or "").upper().strip() in ("BUY", "LONG")
    cur_sl = safe_float(existing_sl)
    px = safe_float(mark)
    frac = max(0.05, min(0.95, float(tighten_fraction)))
    buf_bps = max(1.0, float(min_buffer_bps))

    if px is None or px <= 0:
        return cur_sl

    min_buf = px * (buf_bps / 10000.0)
    if is_long:
        if cur_sl is None:
            return px - min_buf
        if px <= cur_sl:
            # Already at/below stop; never widen.
            return cur_sl
        dist = px - cur_sl
        new_dist = max(min_buf, dist * (1.0 - frac))
        candidate = px - new_dist
        return max(cur_sl, candidate)

    # SHORT / SELL
    if cur_sl is None:
        return px + min_buf
    if px >= cur_sl:
        # Already at/above stop; never widen.
        return cur_sl
    dist = cur_sl - px
    new_dist = max(min_buf, dist * (1.0 - frac))
    candidate = px + new_dist
    return min(cur_sl, candidate)


def compute_dynamic_atr_sl_tp(
    sl_bps: float,
    tp_bps: float,
    atr_bps: Optional[float] = None,
    *,
    sl_atr_mult: float = 1.5,
    min_sl_bps: float = 25.0,
    max_sl_bps: float = 500.0,
    min_rr: float = 2.0,
) -> Tuple[float, float]:
    """Compute ATR-scaled SL/TP in bps while ALWAYS enforcing mandatory positive SL/TP."""
    base_sl = safe_float(sl_bps, 50.0) or 50.0
    base_tp = safe_float(tp_bps, 150.0) or 150.0
    if base_sl <= 0:
        base_sl = 50.0
    if base_tp <= 0:
        base_tp = max(150.0, base_sl * min_rr)

    orig_rr = max(min_rr, base_tp / max(base_sl, 1e-9))
    final_sl = max(min_sl_bps, min(max_sl_bps, base_sl))

    atr = safe_float(atr_bps)
    if atr is not None and atr > 0:
        atr_sl = max(min_sl_bps, min(max_sl_bps, atr * max(0.5, float(sl_atr_mult))))
        final_sl = max(final_sl, atr_sl)

    final_tp = max(base_tp, final_sl * orig_rr)
    return round(final_sl, 2), round(final_tp, 2)


def extract_funding_summary(snapshot: Dict[str, Any], symbol: str) -> Dict[str, Optional[float]]:
    """Return avg/min/max funding rate across available venues for a symbol."""
    sym_data = (snapshot.get("symbols") or {}).get(symbol) or {}
    rates: List[float] = []
    for venue in KNOWN_VENUES:
        d = sym_data.get(venue)
        if not isinstance(d, dict):
            continue
        fr = safe_float(d.get("funding_rate"))
        if fr is not None:
            rates.append(fr)
    if not rates:
        return {"avg": None, "min": None, "max": None, "count": 0.0}
    return {
        "avg": sum(rates) / len(rates),
        "min": min(rates),
        "max": max(rates),
        "count": float(len(rates)),
    }


def evaluate_position_health(
    position: Dict[str, Any],
    snapshot: Dict[str, Any],
    decision: Optional[Dict[str, Any]] = None,
    cfg: Optional[Dict[str, float]] = None,
) -> PositionGuardVerdict:
    """Evaluate health of an open LONG/SHORT position.

    Returns a ``PositionGuardVerdict`` with:
    - ``action`` in ``("HOLD", "TIGHTEN_SL", "EMERGENCY_EXIT")``
    - ``severity`` in ``("INFO", "WARN", "CRITICAL")``
    - ``reasons`` list of structured reason codes
    - ``suggested_sl`` strictly monotonic (never widens risk beyond existing stop)
    - ``timestamp_ms`` integer epoch ms
    """
    conf = dict(DEFAULT_GUARD_CONFIG)
    if cfg:
        for k, v in cfg.items():
            fv = safe_float(v)
            if fv is not None:
                conf[k] = fv

    symbol = str(position.get("symbol") or "").upper()
    is_long = _is_long_side(position)
    dir_sign = 1.0 if is_long else -1.0
    existing_sl = safe_float(position.get("stop_loss"))

    snap = snapshot if isinstance(snapshot, dict) else {}
    sym_data = (snap.get("symbols") or {}).get(symbol) or {}
    glob = snap.get("global") or {}
    mark = _extract_mark_price(position, sym_data)

    critical_reasons: List[str] = []
    warn_reasons: List[str] = []

    # Collect venue metrics
    spreads: List[float] = []
    lasts: List[float] = []
    fundings: List[float] = []
    for venue in KNOWN_VENUES:
        d = sym_data.get(venue)
        if not isinstance(d, dict):
            continue
        sp = safe_float(d.get("bid_ask_spread_bps"))
        if sp is not None and sp >= 0:
            spreads.append(sp)
        px = safe_float(d.get("last"))
        if px is not None and px > 0:
            lasts.append(px)
        fr = safe_float(d.get("funding_rate"))
        if fr is not None:
            fundings.append(fr)

    max_spread = max(spreads) if spreads else 0.0
    divergence_bps = 0.0
    if len(lasts) >= 2:
        avg_px = sum(lasts) / len(lasts)
        if avg_px > 0:
            divergence_bps = (max(lasts) - min(lasts)) / avg_px * 10000.0
    avg_fr = (sum(fundings) / len(fundings)) if fundings else None
    max_fr = max(fundings) if fundings else None
    min_fr = min(fundings) if fundings else None

    # 1. Abrupt sentiment / Fear-&-Greed shift
    fgi = safe_float(glob.get("fear_greed_index"))
    prev_fgi = safe_float(position.get("entry_fgi"))
    if prev_fgi is None:
        prev_fgi = safe_float(glob.get("prev_fear_greed_index"))
    if fgi is not None:
        if is_long:
            abrupt_drop = prev_fgi is not None and (prev_fgi - fgi) >= conf["fgi_drop_exit"]
            if abrupt_drop:
                critical_reasons.append(f"SENTIMENT_ABRUPT_DROP:{prev_fgi:.0f}->{fgi:.0f}")
            if fgi <= conf["fgi_fear_exit"]:
                critical_reasons.append(f"SENTIMENT_EXTREME_FEAR:{fgi:.0f}")
            elif not abrupt_drop and prev_fgi is not None and (prev_fgi - fgi) >= conf["fgi_drop_tighten"]:
                warn_reasons.append(f"SENTIMENT_DETERIORATING:{prev_fgi:.0f}->{fgi:.0f}")
        else:
            abrupt_spike = prev_fgi is not None and (fgi - prev_fgi) >= conf["fgi_drop_exit"]
            if abrupt_spike:
                critical_reasons.append(f"SENTIMENT_ABRUPT_SPIKE:{prev_fgi:.0f}->{fgi:.0f}")
            if fgi >= conf["fgi_greed_exit"]:
                critical_reasons.append(f"SENTIMENT_EXTREME_GREED:{fgi:.0f}")
            elif not abrupt_spike and prev_fgi is not None and (fgi - prev_fgi) >= conf["fgi_drop_tighten"]:
                warn_reasons.append(f"SENTIMENT_STRENGTHENING:{prev_fgi:.0f}->{fgi:.0f}")

    # 2. Extreme funding-rate trap / flip against position
    entry_fr = safe_float(position.get("entry_funding_rate"))
    if avg_fr is not None:
        ext_fr = conf["extreme_funding_rate"]
        tgh_fr = conf["tighten_funding_rate"]
        if is_long:
            if entry_fr is not None and entry_fr < 0 and avg_fr >= tgh_fr:
                critical_reasons.append(f"FUNDING_FLIP_AGAINST_LONG:{entry_fr:.5f}->{avg_fr:.5f}")
            elif max_fr is not None and (max_fr >= ext_fr or avg_fr >= ext_fr):
                critical_reasons.append(f"EXTREME_FUNDING_TRAP_LONG:{max_fr:.5f}")
            elif max_fr is not None and (max_fr >= tgh_fr or avg_fr >= tgh_fr):
                warn_reasons.append(f"ELEVATED_FUNDING_LONG:{max_fr:.5f}")
        else:
            if entry_fr is not None and entry_fr > 0 and avg_fr <= -tgh_fr:
                critical_reasons.append(f"FUNDING_FLIP_AGAINST_SHORT:{entry_fr:.5f}->{avg_fr:.5f}")
            elif min_fr is not None and (min_fr <= -ext_fr or avg_fr <= -ext_fr):
                critical_reasons.append(f"EXTREME_FUNDING_TRAP_SHORT:{min_fr:.5f}")
            elif min_fr is not None and (min_fr <= -tgh_fr or avg_fr <= -tgh_fr):
                warn_reasons.append(f"ELEVATED_FUNDING_SHORT:{min_fr:.5f}")

    # 3. Wide spread / liquidity stress spike
    if max_spread >= conf["max_spread_bps"]:
        critical_reasons.append(f"WIDE_SPREAD_SPIKE:{max_spread:.1f}bps")
    elif max_spread >= conf["tighten_spread_bps"]:
        warn_reasons.append(f"SPREAD_WIDENING:{max_spread:.1f}bps")

    # 4. Cross-venue divergence spike
    if divergence_bps >= conf["max_venue_divergence_bps"]:
        critical_reasons.append(f"VENUE_DIVERGENCE_SPIKE:{divergence_bps:.1f}bps")
    elif divergence_bps >= conf["tighten_venue_divergence_bps"]:
        warn_reasons.append(f"VENUE_DIVERGENCE_ELEVATED:{divergence_bps:.1f}bps")

    # 5. OFI / microprice / queue imbalance reversal against position
    micro = _extract_microstructure(sym_data)
    micro_available = bool(micro.get("available", True)) if micro else False
    ofi_z = safe_float(micro.get("ofi_zscore")) if micro_available else None
    skew_bps = safe_float(micro.get("microprice_skew_bps")) if micro_available else None
    qi = safe_float(micro.get("queue_imbalance")) if micro_available else None

    if ofi_z is not None:
        adverse_ofi = dir_sign * ofi_z
        if adverse_ofi <= -conf["ofi_exit_abs"]:
            critical_reasons.append(f"OFI_REVERSAL_EXIT:{ofi_z:.2f}")
        elif adverse_ofi <= -conf["ofi_tighten_abs"]:
            warn_reasons.append(f"OFI_ADVERSE:{ofi_z:.2f}")

    if skew_bps is not None:
        adverse_skew = dir_sign * skew_bps
        if adverse_skew <= -conf["microprice_skew_exit_bps"]:
            critical_reasons.append(f"MICROPRICE_REVERSAL_EXIT:{skew_bps:.2f}bps")
        elif adverse_skew <= -conf["microprice_skew_tighten_bps"]:
            warn_reasons.append(f"MICROPRICE_ADVERSE:{skew_bps:.2f}bps")

    if qi is not None:
        adverse_qi = dir_sign * qi
        if adverse_qi <= -conf["queue_imbalance_exit"]:
            critical_reasons.append(f"QUEUE_IMBALANCE_REVERSAL_EXIT:{qi:.2f}")
        elif adverse_qi <= -conf["queue_imbalance_tighten"]:
            warn_reasons.append(f"QUEUE_IMBALANCE_ADVERSE:{qi:.2f}")

    # 6. Dual-Pass Critic veto / high-confidence opposite brain action
    if isinstance(decision, dict):
        llm_dec = decision.get("llm_decision") if isinstance(decision.get("llm_decision"), dict) else decision
        critic = decision.get("critic") if isinstance(decision.get("critic"), dict) else {}
        if not critic and isinstance(llm_dec.get("critic"), dict):
            critic = llm_dec["critic"]

        if critic:
            verdict_str = str(critic.get("verdict") or "").upper()
            if critic.get("approved") is False or verdict_str == "VETO":
                c_reasons = [str(r) for r in (critic.get("reasons") or [])[:2]]
                suffix = (":" + ",".join(c_reasons)) if c_reasons else ""
                critical_reasons.append(f"CRITIC_VETO{suffix}")

        dec_action = str(llm_dec.get("action") or "").upper()
        dec_conf = safe_float(llm_dec.get("confidence"), 0.0) or 0.0
        opposite = (is_long and dec_action == "SHORT") or (not is_long and dec_action == "LONG")
        if opposite:
            if dec_conf >= conf["opposite_action_min_conf"]:
                critical_reasons.append(f"BRAIN_OPPOSITE_FLIP:{dec_action}@{dec_conf:.2f}")
            elif dec_conf >= conf["opposite_action_warn_conf"]:
                warn_reasons.append(f"BRAIN_OPPOSITE_WARNING:{dec_action}@{dec_conf:.2f}")

    metrics: Dict[str, Any] = {
        "mark": mark,
        "fear_greed_index": fgi,
        "max_spread_bps": round(max_spread, 4),
        "venue_divergence_bps": round(divergence_bps, 4),
        "avg_funding_rate": round(avg_fr, 8) if avg_fr is not None else None,
        "ofi_zscore": ofi_z,
        "microprice_skew_bps": skew_bps,
        "queue_imbalance": qi,
    }

    if critical_reasons:
        return PositionGuardVerdict(
            action=ACTION_EMERGENCY_EXIT,
            severity=SEVERITY_CRITICAL,
            reasons=critical_reasons + warn_reasons,
            suggested_sl=existing_sl,
            timestamp_ms=now_ms(),
            metrics=metrics,
        )

    if warn_reasons:
        tightened = tighten_stop_monotonic(
            side="BUY" if is_long else "SELL",
            mark=mark,
            existing_sl=existing_sl,
            tighten_fraction=conf["tighten_fraction"],
            min_buffer_bps=conf["min_tighten_buffer_bps"],
        )
        return PositionGuardVerdict(
            action=ACTION_TIGHTEN_SL,
            severity=SEVERITY_WARN,
            reasons=warn_reasons,
            suggested_sl=tightened,
            timestamp_ms=now_ms(),
            metrics=metrics,
        )

    return PositionGuardVerdict(
        action=ACTION_HOLD,
        severity=SEVERITY_INFO,
        reasons=[],
        suggested_sl=existing_sl,
        timestamp_ms=now_ms(),
        metrics=metrics,
    )
