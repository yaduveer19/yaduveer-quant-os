"""Multi-Scenario LLM Trading Harness Brain.

4 parallel scenario evaluators scored on every unified snapshot + recent 1h/4h bars.
Pluggable LLM provider adapter enforcing strict JSON schema output.
Deterministic Quant Synthesizer fallback when no LLM API key is set.
Append every evaluation + scenario breakdown to data/harness_audit/decisions.jsonl.
"""

from __future__ import annotations

import json
import os
import time
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, TypedDict

import httpx

from ..core import now_ms, safe_float, log
from ..data.world_data_hub import build_unified_snapshot


def _recent_bars(os_instance, symbol, interval="1h", lookback=20):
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


class LLMBrainClient:
    def __init__(self):
        self.api_base = os.environ.get("YQ_LLM_API_BASE", "").rstrip("/")
        self.api_key = os.environ.get("YQ_LLM_API_KEY", "").strip()
        self.model = os.environ.get("YQ_LLM_MODEL", "gpt-4o-mini")
        self.connected = bool(self.api_base and self.api_key)
        if self.connected:
            try:
                r = httpx.get(self.api_base + "/models", headers={"Authorization": "Bearer " + self.api_key}, timeout=5.0)
                self.connected = r.status_code < 500
            except Exception:
                self.connected = False

    def decide(self, snapshot, symbol, bars_1h, bars_4h):
        if self.connected:
            return self._llm_decide(snapshot, symbol, bars_1h, bars_4h)
        else:
            return self._quant_synth_decide(snapshot, symbol, bars_1h, bars_4h)

    def _llm_decide(self, snapshot, symbol, bars_1h, bars_4h):
        prompt = self._build_prompt(snapshot, symbol, bars_1h, bars_4h)
        headers = {"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"}
        payload = {"model": self.model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.0, "response_format": {"type": "json_object"}}
        try:
            r = httpx.post(self.api_base + "/chat/completions", headers=headers, json=payload, timeout=15.0)
            if r.status_code == 200:
                raw = r.json().get("choices", [{}])[0].get("message", {}).get("content", "{}")
                return self._parse_llm_output(raw)
        except Exception as exc:
            log.warning("LLM decide failed: %s", exc)
        return self._quant_synth_decide(snapshot, symbol, bars_1h, bars_4h)

    def _build_prompt(self, snapshot, symbol, bars_1h, bars_4h):
        return "You are a trading brain. Return JSON with keys: action, symbol, scenario, confidence, entry_type, stop_loss_bps, take_profit_bps, rationale."

    @staticmethod
    def _parse_llm_output(raw):
        try:
            obj = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return {"action": "FLAT", "symbol": "", "scenario": "parse_error", "confidence": 0.0, "entry_type": "MARKET", "stop_loss_bps": 0.0, "take_profit_bps": 0.0, "rationale": "LLM output parse failed"}
        action = obj.get("action", "FLAT")
        if action not in ("LONG", "SHORT", "FLAT"):
            action = "FLAT"
        symbol = obj.get("symbol", "")
        scenario = obj.get("scenario", "unknown")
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
        if bars_1h is None or bars_4h is None:
            from ..api import get_os
            os_inst = get_os()
            bars_1h = _recent_bars(os_inst, symbol, "1h", 20)
            bars_4h = _recent_bars(os_inst, symbol, "4h", 20)
        scores = []
        scores.append(_score_trend_breakout(snapshot, bars_1h, bars_4h))
        scores.append(_score_crowded_squeeze(snapshot, bars_1h, bars_4h))
        scores.append(_score_mean_reversion(snapshot, bars_1h, bars_4h))
        scores.append(_score_risk_off_chop(snapshot, bars_1h, bars_4h))
        decision = self.llm.decide(snapshot, symbol, bars_1h, bars_4h)
        result = {
            "timestamp": now_ms(),
            "symbol": symbol,
            "scenarios": {s["scenario"]: {"score": s["score"], "rationale": s["rationale"]} for s in scores},
            "llm_decision": {"action": decision["action"], "symbol": decision["symbol"], "scenario": decision["scenario"], "confidence": decision["confidence"], "entry_type": decision["entry_type"], "stop_loss_bps": decision["stop_loss_bps"], "take_profit_bps": decision["take_profit_bps"], "rationale": decision["rationale"]},
            "extreme_fear": snapshot.get("global", {}).get("fear_greed_index") is not None and snapshot["global"]["fear_greed_index"] <= 25,
        }
        audit_rec = {"timestamp": result["timestamp"], "symbol": symbol, "scenarios": {s["scenario"]: s for s in scores}, "llm_decision": result["llm_decision"]}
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
