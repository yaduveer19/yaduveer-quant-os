"""Multi-Scenario LLM Trading Harness Brain.

4 parallel scenario evaluators scored on every unified snapshot + recent 1h/4h bars.
Pluggable LLM provider adapter enforcing strict JSON schema output.
Deterministic Quant Synthesizer fallback when no LLM API key is set.
Append every evaluation + scenario breakdown to data/harness_audit/decisions.jsonl.
"""

from __future__ import annotations

import json
import logging
import os
import time
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, TypedDict

import httpx

from ..core import now_ms, safe_float

log = logging.getLogger(__name__)
from ..data.world_data_hub import build_unified_snapshot
from . import llm_providers


def _recent_bars(os_instance, symbol, interval="1h", lookback=20):
    """Recent bars via the offline-safe world data feed (ccxt -> Vision fallback)."""
    try:
        from ..data.world_data_hub import fetch_recent_ohlcv
        bars = fetch_recent_ohlcv(symbol, timeframe=interval, limit=lookback * 2)
        if bars:
            return bars
    except Exception:
        pass
    if os_instance is not None:
        try:
            bars = os_instance.market(symbol, interval, lookback * 2)
            if isinstance(bars, dict) and bars.get("ok"):
                return bars.get("bars", bars.get("candles", []))
        except Exception:
            pass
    return []


class ScenarioScore(TypedDict, total=False):
    scenario: str
    score: float
    rationale: str


class HarnessDecision(TypedDict, total=False):
    action: str
    symbol: str
    scenario: str
    confidence: float
    entry_type: str
    stop_loss_bps: float
    take_profit_bps: float
    rationale: str


SCENARIOS = [
    "SCENARIO_TREND_BREAKOUT",
    "SCENARIO_CROWDED_SQUEEZE",
    "SCENARIO_MEAN_REVERSION",
    "SCENARIO_RISK_OFF_CHOP",
]


def _score_trend_breakout(snapshot, bars_1h, bars_4h):
    prices = {}
    for ex, data in snapshot.get("symbols", {}).get("BTCUSDT", {}).items():
        if isinstance(data, dict) and data.get("last") is not None:
            prices[ex] = data["last"]
    alignment = 0.0
    if len(prices) >= 2:
        vals = list(prices.values())
        alignment = (max(vals) - min(vals)) / (sum(vals) / len(vals)) * 10000.0
    conv_score = max(0.0, 1.0 - abs(alignment) / 10000.0)
    trend_up_4h = False
    if len(bars_4h) >= 20:
        closes_4h = [safe_float(c.get("close")) for c in bars_4h[-20:]]
        if all(closes_4h[i] <= closes_4h[i + 1] for i in range(len(closes_4h) - 1)):
            trend_up_4h = True
    momentum_1h = 0.0
    if len(bars_1h) >= 2:
        c0 = safe_float(bars_1h[-1].get("close"))
        c1 = safe_float(bars_1h[-2].get("close"))
        if c1 and c1 > 0:
            momentum_1h = (c0 - c1) / c1 * 1000.0
    score = max(0.0, min(1.0, conv_score + 0.3 * (1.0 if trend_up_4h else 0.0) + 0.2 * max(0, min(1.0, abs(momentum_1h) / 500.0))))
    rationale = "Trend breakout: 4h trend=%s, cross-exchange convergence=%.2f, 1h momentum=%.1f bps" % ("up" if trend_up_4h else "down", conv_score, momentum_1h)
    return {"scenario": "SCENARIO_TREND_BREAKOUT", "score": round(score, 3), "rationale": rationale}


def _score_crowded_squeeze(snapshot, bars_1h, bars_4h):
    funding_vals = []
    for ex, data in snapshot.get("symbols", {}).get("BTCUSDT", {}).items():
        if isinstance(data, dict):
            fr = data.get("funding_rate")
            if fr is not None:
                funding_vals.append(fr)
    funding_extreme = 0.0
    if funding_vals:
        avg_funding = sum(funding_vals) / len(funding_vals)
        funding_extreme = min(1.0, abs(avg_funding) / 0.01)
    basis_data = snapshot.get("symbols", {}).get("BTCUSDT", {}).get("basis_bps", {}) or {}
    max_basis = 0.0
    for k, v in basis_data.items():
        if v is not None:
            max_basis = max(max_basis, abs(v))
    mean_rev_signal = 0.0
    if len(bars_1h) >= 2:
        last_close = safe_float(bars_1h[-1].get("close"))
        open_close = safe_float(bars_1h[-1].get("open"))
        if last_close and last_close > 0 and open_close and open_close > 0:
            mean_rev_signal = (last_close - open_close) / open_close * 10000.0
    score = max(0.0, min(1.0, 0.4 * funding_extreme + 0.3 * min(1.0, max_basis / 5000.0) + 0.3 * min(1.0, abs(mean_rev_signal) / 2000.0)))
    rationale = "Crowded squeeze: funding extreme=%.2f, max basis=%.0f bps, 1h mean-rev=%.0f bps" % (funding_extreme, max_basis, mean_rev_signal)
    return {"scenario": "SCENARIO_CROWDED_SQUEEZE", "score": round(score, 3), "rationale": rationale}


def _score_mean_reversion(snapshot, bars_1h, bars_4h):
    fgi = snapshot.get("global", {}).get("fear_greed_index")
    extreme = 0.0
    if fgi is not None:
        if fgi <= 25:
            extreme = (25 - fgi) / 25.0
        elif fgi >= 75:
            extreme = (fgi - 75) / 25.0
    basis_data = snapshot.get("symbols", {}).get("BTCUSDT", {}).get("basis_bps", {}) or {}
    avg_spread = 0.0
    valid = [v for v in basis_data.values() if v is not None]
    if valid:
        avg_spread = sum(valid) / len(valid)
    exhaustion = 0.0
    if len(bars_1h) >= 2:
        last_close = safe_float(bars_1h[-1].get("close"))
        prev_close = safe_float(bars_1h[-2].get("close"))
        if prev_close and prev_close > 0:
            exhaustion = (last_close - prev_close) / prev_close * 10000.0
    score = max(0.0, min(1.0, 0.5 * extreme + 0.3 * min(1.0, abs(avg_spread) / 3000.0) + 0.2 * min(1.0, abs(exhaustion) / 1000.0)))
    rationale = "Mean reversion: FGI=%s, extreme=%.2f, avg spread=%.0f bps, 1h exhaustion=%.0f bps" % (fgi, extreme, avg_spread, exhaustion)
    return {"scenario": "SCENARIO_MEAN_REVERSION", "score": round(score, 3), "rationale": rationale}


def _score_risk_off_chop(snapshot, bars_1h, bars_4h):
    fgi = snapshot.get("global", {}).get("fear_greed_index")
    extreme_fear = fgi is not None and fgi <= 25
    prices = {}
    for ex, data in snapshot.get("symbols", {}).get("BTCUSDT", {}).items():
        if isinstance(data, dict) and data.get("last") is not None:
            prices[ex] = data["last"]
    conflicting = 0.0
    if len(prices) >= 2:
        vals = list(prices.values())
        spread_pct = (max(vals) - min(vals)) / (sum(vals) / len(vals)) * 100.0
        conflicting = 1.0 if spread_pct > 1.0 else 0.0
    chop_score = 0.0
    if len(bars_4h) >= 10:
        dirs = []
        for c in bars_4h[-10:]:
            co = safe_float(c.get("close"))
            oo = safe_float(c.get("open"))
            if oo and oo > 0:
                dirs.append(1 if co > oo else (-1 if co < oo else 0))
        if len(dirs) >= 4:
            alternations = sum(1 for i in range(1, len(dirs)) if dirs[i] * dirs[i - 1] < 0)
            chop_score = alternations / (len(dirs) - 1)
    score = max(0.0, min(1.0, 0.5 * (1.0 if extreme_fear else 0.0) + 0.3 * chop_score + 0.2 * conflicting))
    rationale = "Risk off chop: extreme fear=%s, conflicting venues=%.0f, chop score=%.2f" % (extreme_fear, conflicting, chop_score)
    return {"scenario": "SCENARIO_RISK_OFF_CHOP", "score": round(score, 3), "rationale": rationale}


def _get_microstructure(snapshot: Dict[str, Any], symbol: str = "BTCUSDT") -> Dict[str, Any]:
    syms = snapshot.get("symbols") or {}
    d = syms.get(symbol) or syms.get((symbol or "").upper()) or {}
    micro = d.get("microstructure") if isinstance(d, dict) else None
    if not isinstance(micro, dict):
        micro = ((d.get("hyperliquid") or {}).get("microstructure") if isinstance(d, dict) else None) or {}
    return micro if isinstance(micro, dict) else {}


# ---------------------------------------------------------------------------
# Phase 22 — Risk profile + Dual-Pass Adversarial Critic (Proposer + Skeptic)
# ---------------------------------------------------------------------------

_DEFAULT_PROFILE = {
    "name": "BALANCED",
    "min_rr": 2.0,
    "min_confidence": 0.65,
    "atr_trailing_stop": False,
    "mandatory_exchange_sl_tp": True,
}

# Adversarial critic thresholds.
MAX_SPREAD_BPS = 15.0
MAX_VENUE_DIVERGENCE_BPS = 50.0
MAX_ABS_FUNDING_RATE = 0.0015


def load_active_risk_profile() -> Dict[str, Any]:
    """Read the active selectable risk profile from exchange_settings."""
    profile = dict(_DEFAULT_PROFILE)
    try:
        from ..execution import exchange_settings as _es
        cfg = _es.load_exchange_config()
        name = str(cfg.get("profile") or "BALANCED").upper()
        p = (_es.RISK_PROFILES.get(name) or _es.RISK_PROFILES.get("BALANCED") or {})
        profile.update({
            "name": name if name in _es.RISK_PROFILES else "BALANCED",
            "min_rr": float(p.get("min_rr", 2.0)),
            "min_confidence": float(p.get("min_confidence", 0.65)),
            "atr_trailing_stop": bool(p.get("atr_trailing_stop", False)),
            "mandatory_exchange_sl_tp": bool(p.get("mandatory_exchange_sl_tp", True)),
        })
    except Exception:
        pass
    return profile


def market_risk_context(snapshot: Dict[str, Any], symbol: str = "BTCUSDT") -> Dict[str, Any]:
    """Extract spread, cross-venue divergence and funding context for the critic."""
    sym_data = (snapshot.get("symbols") or {}).get(symbol) or {}
    spreads = []
    lasts = []
    fundings = []
    for venue in ("binance", "bybit", "hyperliquid", "delta_india"):
        d = sym_data.get(venue)
        if not isinstance(d, dict):
            continue
        sp = safe_float(d.get("bid_ask_spread_bps"))
        if sp is not None and sp >= 0:
            spreads.append(sp)
        last = safe_float(d.get("last"))
        if last is not None and last > 0:
            lasts.append(last)
        fr = safe_float(d.get("funding_rate"))
        if fr is not None:
            fundings.append(fr)
    max_spread = max(spreads) if spreads else 0.0
    divergence = 0.0
    if len(lasts) >= 2:
        avg = sum(lasts) / len(lasts)
        if avg > 0:
            divergence = (max(lasts) - min(lasts)) / avg * 10000.0
    max_abs_funding = max((abs(f) for f in fundings), default=0.0)
    return {
        "max_spread_bps": round(max_spread, 4),
        "venue_divergence_bps": round(divergence, 4),
        "max_abs_funding_rate": round(max_abs_funding, 8),
        "venues_seen": len(lasts),
    }


def run_adversarial_critic(
    decision: Dict[str, Any],
    snapshot: Dict[str, Any],
    symbol: str = "BTCUSDT",
    risk_profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Deterministic Skeptic / Risk-Officer critic pass.

    Actively checks failure modes: missing stop, weak reward-to-risk, low
    confidence, wide spread, venue divergence and extreme funding trap.
    """
    profile = risk_profile or load_active_risk_profile()
    min_rr = float(profile.get("min_rr", 2.0))
    min_conf = float(profile.get("min_confidence", 0.65))
    action = str(decision.get("action") or "FLAT").upper()
    ctx = market_risk_context(snapshot, symbol)
    if action not in ("LONG", "SHORT"):
        return {
            "approved": True,
            "verdict": "APPROVED",
            "reasons": [],
            "engine": "quant_critic",
            "checks": ctx,
            "profile": profile.get("name", "BALANCED"),
            "min_rr": min_rr,
            "min_confidence": min_conf,
        }
    reasons: List[str] = []
    sl_bps = safe_float(decision.get("stop_loss_bps"), 0.0) or 0.0
    tp_bps = safe_float(decision.get("take_profit_bps"), 0.0) or 0.0
    confidence = safe_float(decision.get("confidence"), 0.0) or 0.0
    if sl_bps <= 0:
        reasons.append("MISSING_STOP_LOSS")
    else:
        rr = tp_bps / sl_bps
        if rr < min_rr - 1e-9:
            reasons.append("WEAK_RR:%.2f<%.2f" % (rr, min_rr))
    if confidence < min_conf - 1e-9:
        reasons.append("LOW_CONFIDENCE:%.2f<%.2f" % (confidence, min_conf))
    if ctx["max_spread_bps"] > MAX_SPREAD_BPS:
        reasons.append("WIDE_SPREAD:%.1fbps" % ctx["max_spread_bps"])
    if ctx["venue_divergence_bps"] > MAX_VENUE_DIVERGENCE_BPS:
        reasons.append("VENUE_DIVERGENCE:%.1fbps" % ctx["venue_divergence_bps"])
    if ctx["max_abs_funding_rate"] > MAX_ABS_FUNDING_RATE:
        reasons.append("FUNDING_TRAP:%.5f" % ctx["max_abs_funding_rate"])
    approved = len(reasons) == 0
    return {
        "approved": approved,
        "verdict": "APPROVED" if approved else "VETO",
        "reasons": reasons,
        "engine": "quant_critic",
        "checks": ctx,
        "profile": profile.get("name", "BALANCED"),
        "min_rr": min_rr,
        "min_confidence": min_conf,
    }


def _apply_microstructure_scores(scores: List[Dict[str, Any]], micro: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Tilt the 4 scenario scores with live L1/L2 Stoikov microprice + queue imbalance."""
    if not micro or not micro.get("available"):
        return scores
    skew = safe_float(micro.get("microprice_skew_bps"), 0.0) or 0.0
    qi = safe_float(micro.get("queue_imbalance"), 0.0) or 0.0
    signal = max(-1.0, min(1.0, 0.6 * (skew / 2.0) + 0.4 * qi))
    for s in scores:
        name = s.get("scenario", "")
        base = safe_float(s.get("score"), 0.0) or 0.0
        adj = 0.0
        if "TREND_BREAKOUT" in name:
            adj = 0.12 * max(0.0, signal)
        elif "MEAN_REVERSION" in name:
            adj = 0.12 * max(0.0, -signal)
        elif "CROWDED_SQUEEZE" in name:
            adj = 0.08 * abs(signal)
        if adj:
            s["score"] = round(max(0.0, min(1.0, base + adj)), 3)
            s["rationale"] = str(s.get("rationale", "")) + " | micro skew=%.2f bps, queue=%.2f" % (skew, qi)
    return scores


class LLMBrainClient:
    def __init__(self):
        self.provider = llm_providers.DEFAULT_PROVIDER_ID
        self.api_base = ""
        self.api_key = ""
        self.model = ""
        self.requires_key = True
        self.connected = False
        self.reload()

    def reload(self) -> Dict[str, Any]:
        """Reload active provider/model/base_url/key from secrets + env vars."""
        cfg = llm_providers.load_llm_config()
        self.provider = cfg.get("provider") or llm_providers.DEFAULT_PROVIDER_ID
        self.api_base = str(cfg.get("base_url") or "").rstrip("/")
        self.api_key = str(cfg.get("api_key") or "").strip()
        self.model = str(cfg.get("model") or "").strip()
        self.requires_key = bool(cfg.get("requires_key", True))
        # No network call on init: missing key => deterministic fallback immediately.
        self.connected = bool(self.api_base and (self.api_key or not self.requires_key))
        return self.status()

    def status(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.api_base,
            "connected": self.connected,
            "has_key": bool(self.api_key),
            "key_masked": llm_providers.mask_api_key(self.api_key),
            "risk_profile": load_active_risk_profile().get("name", "BALANCED"),
            "mode": "LLM_CONNECTED" if self.connected else "QUANT_SYNTH_FALLBACK",
        }

    def decide(self, snapshot, symbol, bars_1h, bars_4h):
        self.reload()
        if self.connected:
            proposal = self._llm_decide(snapshot, symbol, bars_1h, bars_4h)
        else:
            proposal = self._quant_synth_decide(snapshot, symbol, bars_1h, bars_4h)
        return self._apply_adversarial_critic(proposal, snapshot, symbol, bars_1h, bars_4h)

    def _apply_adversarial_critic(self, proposal, snapshot, symbol, bars_1h, bars_4h):
        """Pass 2: Skeptic / Risk-Officer Critic. Veto downgrades to FLAT."""
        profile = load_active_risk_profile()
        proposed_action = str(proposal.get("action") or "FLAT").upper()
        critic = self.critic_review(proposal, snapshot, symbol, bars_1h, bars_4h, risk_profile=profile)
        out = dict(proposal)
        out["critic"] = critic
        out["proposed_action"] = proposed_action
        if not critic.get("approved", True) and proposed_action in ("LONG", "SHORT"):
            reasons = ", ".join(critic.get("reasons") or [])
            out["action"] = "FLAT"
            out["rationale"] = str(proposal.get("rationale") or "") + " | CRITIC VETO: " + reasons
        return out

    def critic_review(self, decision, snapshot, symbol, bars_1h=None, bars_4h=None, risk_profile=None):
        """Run the deterministic critic, then optional LLM skeptic pass."""
        profile = risk_profile or load_active_risk_profile()
        quant = run_adversarial_critic(decision, snapshot, symbol, risk_profile=profile)
        if not quant.get("approved", True):
            return quant
        if not self.connected or not self.api_base:
            return quant
        action = str(decision.get("action") or "FLAT").upper()
        if action not in ("LONG", "SHORT"):
            return quant
        llm_res = self._llm_critic(decision, snapshot, symbol, bars_1h or [], bars_4h or [], profile)
        if llm_res is None:
            return quant
        reasons = list(quant.get("reasons") or []) + list(llm_res.get("reasons") or [])
        approved = bool(llm_res.get("approved", True)) and len(reasons) == 0
        out = dict(quant)
        out["approved"] = approved
        out["verdict"] = "APPROVED" if approved else "VETO"
        out["reasons"] = reasons
        out["engine"] = "dual_pass_llm+quant_critic"
        return out

    def _llm_critic(self, decision, snapshot, symbol, bars_1h, bars_4h, profile):
        ctx = market_risk_context(snapshot, symbol)
        prompt = (
            "You are the SKEPTIC RISK-OFFICER CRITIC. Review this proposed trade and find failure modes: "
            "wide spread, venue divergence, extreme funding trap, weak reward-to-risk, low confidence. "
            "Return strict JSON with keys: approved (boolean), reasons (array of short strings), verdict. "
            "Risk profile: %s min_rr=%.2f min_confidence=%.2f. "
            "Market context: max_spread_bps=%.2f venue_divergence_bps=%.2f max_abs_funding_rate=%.6f venues=%d. "
            "Proposal: %s"
            % (
                profile.get("name", "BALANCED"), float(profile.get("min_rr", 2.0)),
                float(profile.get("min_confidence", 0.65)),
                ctx["max_spread_bps"], ctx["venue_divergence_bps"],
                ctx["max_abs_funding_rate"], ctx["venues_seen"],
                json.dumps(decision)[:1200],
            )
        )
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
        }
        try:
            r = httpx.post(self.api_base + "/chat/completions", headers=headers, json=payload, timeout=6.0)
            if r.status_code != 200:
                return None
            raw = r.json().get("choices", [{}])[0].get("message", {}).get("content") or "{}"
            obj = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(obj, dict):
                return None
            approved = bool(obj.get("approved", True))
            reasons = obj.get("reasons") if isinstance(obj.get("reasons"), list) else []
            reasons = [str(x)[:120] for x in reasons]
            if not approved and not reasons:
                reasons = ["LLM_CRITIC_VETO"]
            return {"approved": approved, "reasons": reasons}
        except Exception as exc:
            log.warning("LLM critic pass failed: %s", exc)
            return None

    def _llm_decide(self, snapshot, symbol, bars_1h, bars_4h):
        prompt = self._build_prompt(snapshot, symbol, bars_1h, bars_4h)
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        payload = {"model": self.model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.0, "response_format": {"type": "json_object"}}
        try:
            r = httpx.post(self.api_base + "/chat/completions", headers=headers, json=payload, timeout=8.0)
            if r.status_code == 200:
                raw = r.json().get("choices", [{}])[0].get("message", {}).get("content") or "{}"
                return self._parse_llm_output(raw)
        except Exception as exc:
            log.warning("LLM decide failed: %s", exc)
        return self._quant_synth_decide(snapshot, symbol, bars_1h, bars_4h)

    def _build_prompt(self, snapshot, symbol, bars_1h, bars_4h):
        micro = _get_microstructure(snapshot, symbol)
        micro_text = ""
        if micro.get("available"):
            micro_text = " Live L2 microstructure: microprice_skew_bps=%.3f, queue_imbalance=%.3f, ofi_z=%.3f." % (
                safe_float(micro.get("microprice_skew_bps"), 0.0) or 0.0,
                safe_float(micro.get("queue_imbalance"), 0.0) or 0.0,
                safe_float(micro.get("ofi_zscore"), 0.0) or 0.0,
            )
        return "You are a trading brain. Return strict JSON with keys: action, symbol, scenario, confidence, entry_type, stop_loss_bps, take_profit_bps, rationale." + micro_text

    @staticmethod
    def _normalize_scenario(scenario, action="FLAT") -> str:
        """Map free-text LLM scenario text to a known scenario id."""
        raw = str(scenario or "").strip()
        up = raw.upper()
        if up in SCENARIOS:
            return up
        if up.startswith("SCENARIO_"):
            candidate = "SCENARIO_" + up[len("SCENARIO_"):]
            if candidate in SCENARIOS:
                return candidate
        low = raw.lower()
        if "squeeze" in low or "crowded" in low:
            return "SCENARIO_CROWDED_SQUEEZE"
        if "reversion" in low or "mean" in low or "fade" in low:
            return "SCENARIO_MEAN_REVERSION"
        if "chop" in low or "risk" in low or "range" in low:
            return "SCENARIO_RISK_OFF_CHOP"
        if "trend" in low or "breakout" in low or "momentum" in low or "bull" in low:
            return "SCENARIO_TREND_BREAKOUT"
        if action == "LONG":
            return "SCENARIO_TREND_BREAKOUT"
        if action == "SHORT":
            return "SCENARIO_MEAN_REVERSION"
        return "SCENARIO_RISK_OFF_CHOP"

    @staticmethod
    def _parse_llm_output(raw):
        try:
            obj = json.loads(raw)
            if not isinstance(obj, dict):
                raise TypeError("LLM output is not a JSON object")
        except (json.JSONDecodeError, TypeError):
            return {"action": "FLAT", "symbol": "", "scenario": "SCENARIO_RISK_OFF_CHOP", "confidence": 0.0, "entry_type": "MARKET", "stop_loss_bps": 0.0, "take_profit_bps": 0.0, "rationale": "LLM output parse failed"}
        action = obj.get("action", "FLAT")
        if action not in ("LONG", "SHORT", "FLAT"):
            action = "FLAT"
        symbol = obj.get("symbol", "")
        scenario = LLMBrainClient._normalize_scenario(obj.get("scenario", "unknown"), action)
        confidence = safe_float(obj.get("confidence"), 0.0)
        if confidence is None or confidence < 0.0 or confidence > 1.0:
            confidence = 0.0
        entry_type = obj.get("entry_type", "MARKET")
        if entry_type not in ("MARKET", "LIMIT"):
            entry_type = "MARKET"
        stop_loss_bps = safe_float(obj.get("stop_loss_bps"), 0.0)
        take_profit_bps = safe_float(obj.get("take_profit_bps"), 0.0)
        rationale = obj.get("rationale", "LLM decided")
        return {"action": action, "symbol": symbol, "scenario": scenario, "confidence": round(confidence, 3), "entry_type": entry_type, "stop_loss_bps": round(stop_loss_bps, 1), "take_profit_bps": round(take_profit_bps, 1), "rationale": rationale}

    def _quant_synth_decide(self, snapshot, symbol, bars_1h, bars_4h):
        scores = []
        scores.append(_score_trend_breakout(snapshot, bars_1h, bars_4h))
        scores.append(_score_crowded_squeeze(snapshot, bars_1h, bars_4h))
        scores.append(_score_mean_reversion(snapshot, bars_1h, bars_4h))
        scores.append(_score_risk_off_chop(snapshot, bars_1h, bars_4h))
        scores = _apply_microstructure_scores(scores, _get_microstructure(snapshot, symbol))
        extreme_fear = snapshot.get("global", {}).get("fear_greed_index") is not None and snapshot["global"]["fear_greed_index"] <= 25
        risk_off = next((s for s in scores if s.get("scenario") == "SCENARIO_RISK_OFF_CHOP"), None)
        scored = sorted(scores, key=lambda s: s.get("score", 0.0), reverse=True)
        if extreme_fear and scored and scored[0].get("score", 0.0) > 0.5:
            roc_rationale = (risk_off or {}).get("rationale", "Risk off chop override")
            return {"action": "FLAT", "symbol": symbol, "scenario": "SCENARIO_RISK_OFF_CHOP", "confidence": 1.0, "entry_type": "MARKET", "stop_loss_bps": 0.0, "take_profit_bps": 0.0, "rationale": roc_rationale}
        best = scored[0] if scored else {"scenario": "SCENARIO_RISK_OFF_CHOP", "score": 0.0, "rationale": "no data"}
        scenario_name = best.get("scenario", "")
        if "TREND_BREAKOUT" in scenario_name:
            action = "LONG"
        elif "CROWDED_SQUEEZE" in scenario_name:
            action = "LONG"
        elif "MEAN_REVERSION" in scenario_name:
            action = "SHORT" if extreme_fear else "LONG"
        else:
            action = "FLAT"
        confidence = best.get("score", 0.0)
        return {"action": action, "symbol": symbol, "scenario": scenario_name, "confidence": round(confidence, 3), "entry_type": "MARKET", "stop_loss_bps": round(50.0 * (1.0 - confidence), 1), "take_profit_bps": round(150.0 * confidence, 1), "rationale": best["rationale"]}


class TradingHarnessBrain:
    def __init__(self, data_dir=None):
        self.data_dir = Path(data_dir) if data_dir else Path(".") / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.harness_audit_path = self.data_dir / "harness_audit" / "decisions.jsonl"
        self.harness_audit_path.parent.mkdir(parents=True, exist_ok=True)
        self.llm = LLMBrainClient()
        self.decision_history = []
        try:
            if self.harness_audit_path.exists():
                lines = self.harness_audit_path.read_text().splitlines()
                for ln in lines:
                    ln = ln.strip()
                    if ln:
                        try:
                            self.decision_history.append(json.loads(ln))
                        except json.JSONDecodeError:
                            pass
        except Exception:
            pass

    def evaluate(self, snapshot, symbol="BTCUSDT", bars_1h=None, bars_4h=None):
        if bars_1h is None:
            bars_1h = _recent_bars(None, symbol, "1h", 20)
        if bars_4h is None:
            bars_4h = _recent_bars(None, symbol, "4h", 20)
        scores = []
        scores.append(_score_trend_breakout(snapshot, bars_1h, bars_4h))
        scores.append(_score_crowded_squeeze(snapshot, bars_1h, bars_4h))
        scores.append(_score_mean_reversion(snapshot, bars_1h, bars_4h))
        scores.append(_score_risk_off_chop(snapshot, bars_1h, bars_4h))
        micro = _get_microstructure(snapshot, symbol)
        scores = _apply_microstructure_scores(scores, micro)
        decision = self.llm.decide(snapshot, symbol, bars_1h, bars_4h)
        result = {
            "timestamp": now_ms(),
            "symbol": symbol,
            "scenarios": {s["scenario"]: {"score": s["score"], "rationale": s["rationale"]} for s in scores},
            "llm_decision": {"action": decision["action"], "symbol": decision["symbol"], "scenario": decision["scenario"], "confidence": decision["confidence"], "entry_type": decision["entry_type"], "stop_loss_bps": decision["stop_loss_bps"], "take_profit_bps": decision["take_profit_bps"], "rationale": decision["rationale"], "proposed_action": decision.get("proposed_action", decision["action"]), "critic": decision.get("critic", {})},
            "critic": decision.get("critic", {}),
            "microstructure": micro,
            "llm_status": self.llm.status(),
            "extreme_fear": snapshot.get("global", {}).get("fear_greed_index") is not None and snapshot["global"]["fear_greed_index"] <= 25,
        }
        audit_rec = {"timestamp": result["timestamp"], "symbol": symbol, "scenarios": {s["scenario"]: s for s in scores}, "llm_decision": result["llm_decision"], "microstructure": micro}
        try:
            with open(self.harness_audit_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(audit_rec, default=str) + "\n")
        except Exception as exc:
            log.warning("harness audit write failed: %s", exc)
        self.decision_history.append(result)
        if len(self.decision_history) > 200:
            self.decision_history = self.decision_history[-200:]
        return result

    def recent_decisions(self, n=20):
        return self.decision_history[-n:] if self.decision_history else []
