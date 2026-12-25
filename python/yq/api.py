"""FastAPI backend for the YADUVEER QUANT AI desktop app (local only).

Binds to 127.0.0.1. Serves the dashboard from desktop/ and JSON APIs under /api.
No authentication is needed because the server is local-only and read/paper-only.
Live trading endpoints do not exist in Phase 1.
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .quant_agents import AGENT_REGISTRY
from .core import APP_NAME, APP_VERSION, DESKTOP_DIR, now_ms
from .service import INTERVALS, SYMBOL_RE, QuantOS, json_safe

_os_instance: QuantOS | None = None

# Phase 16 testnet client (lazy)
_testnet_client = None


def get_testnet_client():
    global _testnet_client
    if _testnet_client is None:
        from .execution.binance_testnet import get_testnet_client as _gtc
        _testnet_client = _gtc()
    return _testnet_client


# Phase 17 unified engine (lazy)
_unified_engine = None


def get_unified_engine():
    global _unified_engine
    if _unified_engine is None:
        from .execution.ccxt_executor import get_unified_engine as _gue
        _unified_engine = _gue()
    return _unified_engine


# Phase 17 harness brain (lazy)
_harness_brain = None


def get_harness_brain():
    global _harness_brain
    if _harness_brain is None:
        from .harness.trading_brain import TradingHarnessBrain
        _harness_brain = TradingHarnessBrain()
    return _harness_brain


def get_os() -> QuantOS:
    global _os_instance
    if _os_instance is None:
        _os_instance = QuantOS(start_loop=True)
    return _os_instance


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_os()  # starts the background scan loop
    yield
    if _os_instance is not None:
        _os_instance.shutdown()


app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=lifespan, docs_url="/api/docs", redoc_url=None)

if DESKTOP_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(DESKTOP_DIR)), name="static")


def _symbol(symbol: str) -> str:
    s = (symbol or "").upper().strip()
    if not SYMBOL_RE.match(s):
        raise HTTPException(status_code=400, detail="Invalid symbol. Use uppercase letters and digits, e.g. BTCUSDT.")
    return s


def _interval(interval: str) -> str:
    if interval not in INTERVALS:
        raise HTTPException(status_code=400, detail=f"Invalid interval. Allowed: {', '.join(INTERVALS)}")
    return interval


class BacktestRequest(BaseModel):
    symbol: str = "BTCUSDT"
    interval: str = "5m"
    bars: int = Field(default=800, ge=150, le=1500)
    fees_bps: float | None = Field(default=None, ge=0, le=100)
    slippage_bps: float | None = Field(default=None, ge=0, le=100)
    risk_pct: float | None = Field(default=None, ge=0.05, le=5.0)
    allow_short: bool = True


class KillSwitchRequest(BaseModel):
    active: bool


class AutoTradeRequest(BaseModel):
    enabled: bool


class ResetRequest(BaseModel):
    starting_equity: float | None = Field(default=None, gt=0.5, le=10_000_000)


class CloseRequest(BaseModel):
    position_id: str = Field(min_length=3, max_length=64)


class ReviewRequest(BaseModel):
    symbol: str | None = None


class ChallengeSimRequest(BaseModel):
    start_capital_usd: float = Field(default=11.111111, gt=0.1, le=1_000_000)
    target_capital_usd: float = Field(default=1_000_000.0, gt=1.0, le=100_000_000)
    trades: int = Field(default=100, ge=1, le=1000)
    win_rate: float = Field(default=0.55, ge=0.0, le=1.0)
    reward_risk: float = Field(default=1.5, gt=0.05, le=20.0)
    risk_per_trade_pct: float = Field(default=1.0, gt=0.05, le=10.0)
    fees_bps_rt: float = Field(default=10.0, ge=0.0, le=200.0)
    slippage_bps_rt: float = Field(default=4.0, ge=0.0, le=200.0)
    funding_bps_per_trade: float = Field(default=1.0, ge=0.0, le=100.0)
    leverage: float = Field(default=3.0, ge=1.0, le=20.0)
    max_drawdown_limit_pct: float = Field(default=50.0, gt=1.0, le=99.0)
    runs: int = Field(default=2000, ge=100, le=10000)
    seed: int = 42


@app.get("/api/health")
def health():
    return {"ok": True, "name": APP_NAME, "version": APP_VERSION, "mode": "PAPER", "live_locked": True, "time_ms": now_ms()}


@app.get("/api/state")
def state():
    return get_os().state()


@app.get("/api/market")
def market(symbol: str = Query(default="BTCUSDT"), interval: str = Query(default="5m"), bars: int = Query(default=300, ge=60, le=1500)):
    return get_os().market(_symbol(symbol), _interval(interval), bars)


@app.get("/api/analysis")
def cached_analysis(symbol: str = Query(default="BTCUSDT")):
    return get_os().cached_analysis(_symbol(symbol))


@app.post("/api/scan")
def scan():
    quant = get_os()
    result = quant.scan_once(wait=True)
    if result is None:
        raise HTTPException(status_code=503, detail="Scan did not finish.")
    return {"ok": True, "ts_ms": result["ts_ms"], "duration_ms": result["duration_ms"],
            "summary": result["summary"], "errors": result["errors"]}


@app.post("/api/backtest")
def backtest(req: BacktestRequest):
    return get_os().backtest(_symbol(req.symbol), _interval(req.interval), req.bars,
                             req.fees_bps, req.slippage_bps, req.risk_pct, req.allow_short)


@app.get("/api/challenge")
def challenge():
    return get_os().challenge_payload()


@app.get("/api/stream/status")
def stream_status():
    return get_os().stream_status()


@app.get("/api/stream/symbol")
def stream_symbol(symbol: str = Query(default="BTCUSDT")):
    return get_os().stream_symbol(_symbol(symbol))


@app.get("/api/storage/status")
def storage_status():
    return get_os().storage_status()


@app.get("/api/orderflow/status")
def orderflow_status():
    """Phase 14.1 Order Flow MCP multi-pair monitor (read-only market data)."""
    return json_safe(get_os().orderflow_status())


@app.get("/api/reliability")
def reliability():
    """Phase 5 operational health: connections, queue, storage, clock, data integrity."""
    return get_os().reliability_status()


@app.get("/api/venues/contract")
def venue_contract():
    from .venue_contract import capability_matrix
    return capability_matrix()


@app.get("/api/research/catalog")
def research_catalog():
    return get_os().research_catalog()


@app.get("/api/research/overview")
def research_overview(symbol: str = Query(default="BTCUSDT"), interval: str = Query(default="15m"),
                      bars: int = Query(default=240, ge=80, le=600)):
    return get_os().research_overview(_symbol(symbol), _interval(interval), bars)


@app.get("/api/research/features")
def research_features(symbol: str = Query(default="BTCUSDT")):
    """Phase 14.2: fused order-flow features + metadata + quality (read-only)."""
    return get_os().research_features(_symbol(symbol))


@app.get("/api/research/regime")
def research_regime(symbol: str = Query(default="BTCUSDT")):
    """Phase 14.2: extended order-flow market regime (read-only)."""
    return get_os().research_regime(_symbol(symbol))


@app.get("/api/research/strategies")
def research_strategies(symbol: str = Query(default="BTCUSDT")):
    """Phase 14.2: 12 research strategy hypotheses evaluated on stored MCP data."""
    return get_os().research_strategies(_symbol(symbol))


@app.get("/api/research/signals")
def research_signals(symbol: str = Query(default="BTCUSDT")):
    """Phase 14.2: signal contract + strategy council verdict (research only)."""
    return get_os().research_signals(_symbol(symbol))


@app.get("/api/research/data-quality")
def research_data_quality(symbol: str = Query(default="BTCUSDT")):
    """Phase 14.2: data-quality gate, freshness and provider feed health."""
    return get_os().research_data_quality(_symbol(symbol))


@app.get("/api/research/portfolio")
def research_portfolio():
    return get_os().research_portfolio()


@app.get("/api/research/readiness")
def research_readiness():
    return get_os().research_readiness()


@app.post("/api/research/challenge-sim")
def research_challenge_sim(req: ChallengeSimRequest):
    return get_os().research_challenge_sim(req.model_dump())


@app.get("/api/evidence/status")
def evidence_status():
    """Phase 14.4: read-only evidence factory provider/stream/queue/resource status."""
    return get_os().evidence_status()


@app.get("/api/evidence/readiness")
def evidence_readiness(symbol: str | None = Query(default=None)):
    """Phase 14.4: per-symbol and per-strategy data readiness classification."""
    sym = _symbol(symbol) if symbol else None
    return get_os().evidence_readiness(sym)


@app.get("/api/evidence/datasets")
def evidence_datasets():
    """Phase 14.4: evidence store dataset inventory."""
    return get_os().evidence_datasets()


@app.get("/api/agents")
def agents():
    return {"agents": AGENT_REGISTRY, "note": ("Status is honest: ACTIVE means implemented for the current data path; "
            "PARTIAL means limited/proxy; PLANNED means not built yet. Phase 2 adds official public Binance "
            "USD-M WebSocket streams (aggregated L2 + aggTrade); no L3 order-by-order data.")}


@app.post("/api/kill-switch")
def kill_switch(req: KillSwitchRequest):
    return get_os().kill_switch(req.active)


@app.post("/api/auto-trade")
def auto_trade(req: AutoTradeRequest):
    return get_os().set_auto_trade(req.enabled)


@app.post("/api/paper/reset")
def paper_reset(req: ResetRequest):
    return {"ok": True, "account": get_os().paper_reset(req.starting_equity)}


@app.post("/api/paper/close")
def paper_close(req: CloseRequest):
    return get_os().close_position(req.position_id)


@app.post("/api/review")
def review(req: ReviewRequest):
    return get_os().llm_review(req.symbol)


# ---------------------------------------------------------------------------
# Phase 16 — Testnet execution + governance + leaderboards
# ---------------------------------------------------------------------------

import json as _json
from pathlib import Path as _Path

_REPORTS_DIR = _Path(__file__).resolve().parents[2] / "reports"


def _load_report(name: str):
    p = _REPORTS_DIR / name
    if not p.exists():
        return None
    try:
        return _json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


@app.get("/api/system/governance")
def system_governance():
    p15 = _load_report("phase15/PHASE15_STATUS.json")
    p14 = _load_report("phase14_7/PHASE14_7_STATUS.json")
    client = get_testnet_client()
    eligible = 0
    if p15 and isinstance(p15, dict):
        # try to count from validation file
        v = _load_report("phase15/STRATEGY_VALIDATION_180D.json")
        if isinstance(v, dict):
            eligible += len(v.get("eligible_rows", []) or [])
    if p14 and isinstance(p14, dict):
        v = _load_report("phase14_7/STRATEGY_VALIDATION_60D.json")
        if isinstance(v, dict):
            eligible += len(v.get("eligible_rows", []) or [])
    return {
        "live_authorized": "UNREACHABLE",
        "paper_eligible_count": eligible,
        "testnet_mode": client.mode,
        "kill_switch_active": client.kill_switch_active,
        "phase15_verdict": (p15 or {}).get("verdict"),
        "phase14_7_verdict": (p14 or {}).get("verdict"),
    }


@app.get("/api/research/leaderboards")
def research_leaderboards():
    v15 = _load_report("phase15/STRATEGY_VALIDATION_180D.json")
    v14 = _load_report("phase14_7/STRATEGY_VALIDATION_60D.json")
    ws = _load_report("phase14_7/ws_startup_check_2m.json")
    out = {"live_authorized": "UNREACHABLE", "phase15": None, "phase14_7": None, "ws_health": None}
    if isinstance(v15, dict):
        out["phase15"] = {
            "phase": v15.get("phase"),
            "verdict": (v15.get("summary") or {}).get("verdict"),
            "eligible_count": (v15.get("summary") or {}).get("eligible_count"),
            "total_rows": (v15.get("summary") or {}).get("total_rows"),
            "leaderboard": v15.get("leaderboard", []),
        }
    if isinstance(v14, dict):
        out["phase14_7"] = {
            "phase": v14.get("phase"),
            "verdict": (v14.get("summary") or {}).get("verdict"),
            "eligible_count": (v14.get("summary") or {}).get("eligible_count"),
            "total_rows": (v14.get("summary") or {}).get("total_rows"),
            "leaderboard": v14.get("leaderboard", []),
        }
    if isinstance(ws, dict):
        m = ws.get("metrics") or {}
        out["ws_health"] = {
            "events_written": m.get("events_written"),
            "queue_drops": m.get("queue_drops"),
            "process_rss_mb_peak": m.get("process_rss_mb_peak"),
            "events_per_sec": m.get("events_per_sec"),
        }
    return out


@app.get("/api/research/validation_365d")
def research_validation_365d():
    v19 = _load_report("phase19/STRATEGY_VALIDATION_365D.json")
    if not isinstance(v19, dict):
        return {"live_authorized": "UNREACHABLE", "phase19": None}
    return {
        "live_authorized": "UNREACHABLE",
        "phase19": {
            "phase": v19.get("phase"),
            "verdict": (v19.get("summary") or {}).get("verdict"),
            "eligible_count": (v19.get("summary") or {}).get("eligible_count"),
            "total_rows": (v19.get("summary") or {}).get("total_rows"),
            "leaderboard": v19.get("leaderboard", []),
            "elapsed_seconds": v19.get("elapsed_seconds"),
        },
    }


class TestnetKillSwitchRequest(BaseModel):
    active: bool = True


class TestnetDryRunOrderRequest(BaseModel):
    symbol: str = "BTCUSDT"
    side: str = "BUY"
    order_type: str = "MARKET"
    quantity: float = 0.001
    price: float | None = None


@app.get("/api/execution/testnet/status")
def testnet_status():
    client = get_testnet_client()
    return client.status()


@app.post("/api/execution/testnet/kill-switch")
def testnet_kill_switch(req: TestnetKillSwitchRequest = None):
    client = get_testnet_client()
    if req is not None and req.active is False:
        return client.reset_kill_switch()
    # default: activate
    if req is None:
        return client.activate_kill_switch()
    return client.activate_kill_switch() if req.active else client.reset_kill_switch()


@app.post("/api/execution/testnet/dry-run-order")
def testnet_dry_run_order(req: TestnetDryRunOrderRequest):
    client = get_testnet_client()
    return client.place_order(
        symbol=req.symbol,
        side=req.side,
        order_type=req.order_type,
        quantity=req.quantity,
        price=req.price,
    )


# ---------------------------------------------------------------------------
# Phase 17 — World Data Hub + Harness Brain + Unified Execution
# ---------------------------------------------------------------------------


@app.get("/api/world/snapshot")
def world_snapshot():
    """Phase 17: live multi-exchange ccxt + macro Fear & Greed snapshot."""
    from .data.world_data_hub import build_unified_snapshot
    return build_unified_snapshot()


@app.post("/api/harness/evaluate")
def harness_evaluate(symbol: str = Query(default="BTCUSDT")):
    """Phase 17: run TradingHarnessBrain on live snapshot; returns 4 scenario scores + HarnessDecision."""
    from .data.world_data_hub import build_unified_snapshot
    snap = build_unified_snapshot()
    brain = get_harness_brain()
    sym = _symbol(symbol)
    result = brain.evaluate(snap, symbol=sym)
    return result


@app.get("/api/harness/history")
def harness_history():
    """Phase 17: recent decisions from harness audit."""
    brain = get_harness_brain()
    return {"decisions": brain.recent_decisions(20)}


@app.get("/api/execution/unified/status")
def unified_execution_status():
    """Phase 17: unified execution engine status."""
    engine = get_unified_engine()
    brain = get_harness_brain()
    status = engine.status()
    status["llm_brain_status"] = "LLM_CONNECTED" if brain.llm.connected else "QUANT_SYNTH_FALLBACK"
    return status


@app.post("/api/execution/unified/order")
def unified_order(
    symbol: str = Query(default="BTCUSDT"),
    side: str = Query(default="BUY"),
    order_type: str = Query(default="MARKET"),
    quantity: float = Query(default=0.001),
    price: float | None = Query(default=None),
    stop_loss: float | None = Query(default=None),
    take_profit: float | None = Query(default=None),
    leverage: float | None = Query(default=None),
):
    """Phase 17: unified execution order (SHADOW_DRY_RUN by default)."""
    engine = get_unified_engine()
    sym = _symbol(symbol)
    try:
        return engine.place_order(
            symbol=sym, side=side, order_type=order_type, quantity=quantity,
            price=price, stop_loss=stop_loss, take_profit=take_profit, leverage=leverage,
        )
    except LiveExecutionBlockedError as e:
        raise HTTPException(status_code=403, detail=str(e))


# ---------------------------------------------------------------------------
# Phase 20 — LLM provider settings (NVIDIA-first, masked keys)
# ---------------------------------------------------------------------------


class LLMSettingsRequest(BaseModel):
    provider: str = "nvidia"
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None


class LLMTestRequest(BaseModel):
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None


@app.get("/api/settings/llm")
def settings_llm_get():
    """Phase 20: ordered LLM providers (NVIDIA #1), active model, masked key status."""
    from .harness import llm_providers
    return llm_providers.public_llm_payload()


@app.post("/api/settings/llm")
def settings_llm_save(req: LLMSettingsRequest):
    """Phase 20: save provider/model/base_url/key atomically to gitignored local_secrets.json."""
    from .harness import llm_providers
    try:
        cfg = llm_providers.save_llm_config(
            provider=req.provider, model=req.model, base_url=req.base_url, api_key=req.api_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    try:
        if _harness_brain is not None:
            _harness_brain.llm.reload()
    except Exception:
        pass
    payload = llm_providers.public_llm_payload(config=cfg)
    payload["ok"] = True
    return payload


@app.post("/api/settings/llm/test")
def settings_llm_test(req: LLMTestRequest = None):
    """Phase 20: tiny test prompt to the configured/selected provider (key never returned)."""
    from .harness import llm_providers
    cfg = llm_providers.load_llm_config()
    if req is not None:
        old_provider = cfg.get("provider")
        provider_id = (req.provider or old_provider or llm_providers.DEFAULT_PROVIDER_ID).strip().lower()
        p = llm_providers.get_provider(provider_id)
        if p is None:
            raise HTTPException(status_code=400, detail=f"Unknown LLM provider: {provider_id}")
        cfg = dict(cfg)
        cfg["provider"] = provider_id
        cfg["provider_name"] = p.get("name", provider_id)
        cfg["requires_key"] = bool(p.get("requires_key", True))
        if req.model:
            cfg["model"] = req.model.strip()
        elif provider_id != old_provider:
            cfg["model"] = llm_providers.default_model_for(provider_id)
        if req.base_url and req.base_url.strip():
            cfg["base_url"] = req.base_url.strip()
        elif provider_id != old_provider:
            cfg["base_url"] = str(p.get("base_url") or "").strip()
        if req.api_key and req.api_key.strip():
            cfg["api_key"] = req.api_key.strip()
        else:
            # Phase 22: use the saved per-provider key (never overwrite other providers).
            saved = llm_providers.get_saved_provider_key(provider_id)
            cfg["api_key"] = saved
    return llm_providers.test_llm_connection(cfg, timeout=10.0)


class LLMVerifyAllRequest(BaseModel):
    timeout: float | None = None


@app.get("/api/settings/llm/models")
def settings_llm_models(provider: str = Query(default="nvidia")):
    """Phase 22: live model discovery from the provider's /models endpoint (cached 10 min)."""
    from .harness import llm_providers
    pid = (provider or "nvidia").strip().lower()
    if llm_providers.get_provider(pid) is None:
        raise HTTPException(status_code=400, detail=f"Unknown LLM provider: {provider}")
    return llm_providers.discover_provider_models(pid, timeout=10.0)


@app.post("/api/settings/llm/verify-all")
def settings_llm_verify_all(req: LLMVerifyAllRequest = None):
    """Phase 22: verify every provider with a saved key and pick a working NVIDIA default if needed."""
    from .harness import llm_providers
    timeout = 8.0
    if req is not None and req.timeout:
        timeout = max(2.0, min(30.0, float(req.timeout)))
    res = llm_providers.verify_all_configured_providers(timeout=timeout)
    try:
        if _harness_brain is not None:
            _harness_brain.llm.reload()
    except Exception:
        pass
    try:
        from .harness.autopilot_loop import _autopilot_singleton
        if _autopilot_singleton is not None and getattr(_autopilot_singleton, "brain", None) is not None:
            _autopilot_singleton.brain.llm.reload()
    except Exception:
        pass
    return res


# ---------------------------------------------------------------------------
# Phase 21 — Exchange API, Risk Limits & Execution Mode settings
# ---------------------------------------------------------------------------


class ExchangeSettingsRequest(BaseModel):
    binance_testnet_api_key: str | None = None
    binance_testnet_api_secret: str | None = None
    binance_live_api_key: str | None = None
    binance_live_api_secret: str | None = None
    bybit_api_key: str | None = None
    bybit_api_secret: str | None = None
    delta_testnet_api_key: str | None = None
    delta_testnet_api_secret: str | None = None
    delta_live_api_key: str | None = None
    delta_live_api_secret: str | None = None
    max_order_notional_usd: float | None = None
    max_leverage: float | None = None
    max_daily_loss_pct: float | None = None
    max_open_positions: int | None = None
    mode: str | None = None
    confirm_phrase: str | None = None
    risk_profile: str | None = None
    active_exchange: str | None = None


class ExchangeTestRequest(BaseModel):
    mode: str | None = None


def _kill_switch_active_for_settings() -> bool:
    eng = _unified_engine
    return bool(getattr(eng, "kill_switch_active", False)) if eng is not None else False


def _reload_execution_settings() -> None:
    try:
        if _unified_engine is not None:
            _unified_engine.reload_settings()
    except Exception:
        pass
    try:
        from .harness.autopilot_loop import _autopilot_singleton
        if _autopilot_singleton is not None and getattr(_autopilot_singleton, "engine", None) is not None:
            _autopilot_singleton.engine.reload_settings()
    except Exception:
        pass


@app.get("/api/settings/exchange")
def settings_exchange_get():
    """Phase 21: active mode, risk limits, and masked exchange key flags."""
    from .execution import exchange_settings
    payload = exchange_settings.public_exchange_payload()
    payload["kill_switch_active"] = _kill_switch_active_for_settings()
    return payload


@app.post("/api/settings/exchange")
def settings_exchange_save(req: ExchangeSettingsRequest):
    """Phase 21: save exchange keys/risk/mode. LIVE_ARMED needs 2-step confirmation."""
    from .execution import exchange_settings
    keys = {
        "binance_testnet_api_key": req.binance_testnet_api_key,
        "binance_testnet_api_secret": req.binance_testnet_api_secret,
        "binance_live_api_key": req.binance_live_api_key,
        "binance_live_api_secret": req.binance_live_api_secret,
        "bybit_api_key": req.bybit_api_key,
        "bybit_api_secret": req.bybit_api_secret,
        "delta_testnet_api_key": req.delta_testnet_api_key,
        "delta_testnet_api_secret": req.delta_testnet_api_secret,
        "delta_live_api_key": req.delta_live_api_key,
        "delta_live_api_secret": req.delta_live_api_secret,
    }
    risk = {
        "max_order_notional_usd": req.max_order_notional_usd,
        "max_leverage": req.max_leverage,
        "max_daily_loss_pct": req.max_daily_loss_pct,
        "max_open_positions": req.max_open_positions,
    }
    try:
        cfg = exchange_settings.save_exchange_settings(
            exchange_keys=keys,
            risk=risk,
            mode=req.mode,
            confirm_phrase=req.confirm_phrase,
            kill_switch_active=_kill_switch_active_for_settings(),
            risk_profile=req.risk_profile,
            active_exchange=req.active_exchange,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _reload_execution_settings()
    payload = exchange_settings.public_exchange_payload()
    payload["ok"] = True
    payload["mode"] = cfg["mode"]
    payload["active_mode"] = cfg["mode"]
    payload["kill_switch_active"] = _kill_switch_active_for_settings()
    return payload


@app.post("/api/settings/exchange/test")
def settings_exchange_test(req: ExchangeTestRequest = None):
    """Phase 21: connectivity test. Read-only; never places an order."""
    from .execution import exchange_settings
    mode = req.mode if (req is not None and req.mode) else None
    return exchange_settings.test_exchange_connection(mode=mode, timeout=8.0)


@app.get("/")
def index():
    index_path = DESKTOP_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Desktop UI not found.")
    return FileResponse(str(index_path), media_type="text/html")


# ---------------------------------------------------------------------------
# Phase 18 — Autonomous Trading Harness Loop
# ---------------------------------------------------------------------------

from .harness.autopilot_loop import get_autopilot, reset_autopilot


class AutopilotStartRequest(BaseModel):
    interval_seconds: int = Field(default=60, ge=5, le=3600)
    min_confidence: float = Field(default=0.65, ge=0.0, le=1.0)


@app.get("/api/autopilot/status")
def autopilot_status():
    """Phase 18: autopilot running state, cycle count, positions, PnL, events."""
    ap = get_autopilot()
    return ap.status()


@app.post("/api/autopilot/start")
def autopilot_start(req: AutopilotStartRequest = None):
    """Phase 18: start the autonomous harness loop."""
    ap = get_autopilot()
    if req is not None:
        if req.interval_seconds:
            ap.interval_seconds = max(5, int(req.interval_seconds))
        if req.min_confidence is not None:
            ap.min_confidence = float(req.min_confidence)
    return ap.start()


@app.post("/api/autopilot/stop")
def autopilot_stop():
    """Phase 18: stop the autonomous harness loop."""
    ap = get_autopilot()
    return ap.stop()


@app.post("/api/autopilot/tick")
def autopilot_tick():
    """Phase 18: trigger one immediate cycle."""
    ap = get_autopilot()
    return ap.run_once()


# ---------------------------------------------------------------------------
# Phase 24 — Top 15 L1/L2 Matrix, Signal Engine v2 Catalog, Challenge Math
#            Lab, and Clean-Room Read-Only Agent Harness Tools (additive)
# ---------------------------------------------------------------------------


class ChallengeAnalyzeRequest(BaseModel):
    starting_capital_usd: float | None = Field(default=None, gt=0.0, le=100_000_000.0)
    starting_inr: float | None = Field(default=None, gt=0.0, le=10_000_000_000.0)
    usd_inr: float = Field(default=90.0, gt=0.0, le=10_000.0)
    target_capital_usd: float = Field(default=1_000_000.0, gt=0.0, le=1_000_000_000_000.0)
    num_trades: int = Field(default=100, ge=1, le=5000)
    num_days: float = Field(default=5.0, gt=0.0, le=3650.0)
    leverage: float = Field(default=40.0, gt=0.0, le=200.0)
    maintenance_margin_rate: float = Field(default=0.0125, ge=0.0, le=0.5)
    win_rate: float = Field(default=0.55, ge=0.0, le=1.0)
    risk_fraction_per_trade: float = Field(default=0.25, gt=0.0, le=1.0)
    reward_to_risk: float | None = Field(default=1.5, gt=0.0, le=100.0)
    avg_win_pct: float | None = Field(default=None, gt=0.0, le=1000.0)
    avg_loss_pct: float | None = Field(default=None, gt=0.0, le=1000.0)
    taker_fee_bps: float = Field(default=4.5, ge=0.0, le=500.0)
    maker_fee_bps: float = Field(default=1.5, ge=0.0, le=500.0)
    slippage_bps: float = Field(default=0.0, ge=0.0, le=500.0)
    execution_mode: str = Field(default="taker_taker", min_length=1, max_length=32)
    funding_bps_per_8h: float = Field(default=0.0, ge=-200.0, le=200.0)
    holding_hours_per_trade: float | None = Field(default=None, ge=0.0, le=720.0)
    mc_runs: int = Field(default=2000, ge=100, le=20000)
    seed: int = 42


class HarnessToolRunRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    args: dict = Field(default_factory=dict)


@app.get("/api/world/top15")
def world_top15(
    enabled_only: bool = Query(default=False),
    include_live: bool = Query(default=False),
    include_core_venues: bool = Query(default=True),
    timeout: float = Query(default=2.5, ge=0.5, le=10.0),
    depth: int = Query(default=20, ge=1, le=100),
):
    """Phase 24: Top 15 universe + multi-venue L1/L2_AGGREGATED reference status (never L3)."""
    from .data.world_data_hub import build_top15_reference_snapshot, load_top15_universe

    universe = load_top15_universe(enabled_only=enabled_only)
    if include_live:
        snap = build_top15_reference_snapshot(
            symbols=list(universe.get("symbols") or []),
            include_core_venues=include_core_venues,
            timeout=timeout,
            depth=depth,
            use_cache=True,
        )
        return json_safe({
            **snap,
            "l3_available": False,
            "live_fetched": True,
            "pairs": universe.get("pairs", []),
            "venue_data_levels": universe.get("venue_data_levels", snap.get("venue_data_levels", {})),
        })

    return json_safe({
        **universe,
        "l3_available": False,
        "live_fetched": False,
        "live_note": "Universe metadata loaded offline. Pass include_live=true to probe public no-key L1/L2 reference venues.",
    })


@app.get("/api/signals/v2/catalog")
def signals_v2_catalog():
    """Phase 24: Rank #1-#4 microstructure signal specs, honest L1/L2 levels, and fee hurdles."""
    from .research.quant_signals_v2 import get_signals_v2_catalog

    return json_safe(get_signals_v2_catalog())


@app.get("/api/challenge/scenarios")
def challenge_scenarios(
    mc_runs: int = Query(default=1000, ge=100, le=20000),
    seed: int = Query(default=42),
):
    """Phase 24: Standard high-leverage challenge & risk-of-ruin scenarios."""
    from .quant_math.challenge_analyzer import run_standard_scenarios

    return json_safe(run_standard_scenarios(mc_runs=mc_runs, seed=seed))


@app.post("/api/challenge/analyze")
def challenge_analyze(req: ChallengeAnalyzeRequest):
    """Phase 24: Interactive high-leverage challenge math + Monte Carlo ruin probability."""
    from .quant_math.challenge_analyzer import analyze_challenge

    if req.starting_capital_usd is None and req.starting_inr is None:
        raise HTTPException(status_code=400, detail="Provide starting_capital_usd or starting_inr.")
    try:
        res = analyze_challenge(
            starting_capital_usd=req.starting_capital_usd,
            starting_inr=req.starting_inr,
            usd_inr=req.usd_inr,
            target_capital_usd=req.target_capital_usd,
            num_trades=req.num_trades,
            num_days=req.num_days,
            leverage=req.leverage,
            maintenance_margin_rate=req.maintenance_margin_rate,
            win_rate=req.win_rate,
            risk_fraction_per_trade=req.risk_fraction_per_trade,
            reward_to_risk=req.reward_to_risk,
            avg_win_pct=req.avg_win_pct,
            avg_loss_pct=req.avg_loss_pct,
            taker_fee_bps=req.taker_fee_bps,
            maker_fee_bps=req.maker_fee_bps,
            slippage_bps=req.slippage_bps,
            execution_mode=req.execution_mode,
            funding_bps_per_8h=req.funding_bps_per_8h,
            holding_hours_per_trade=req.holding_hours_per_trade,
            mc_runs=req.mc_runs,
            seed=req.seed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return json_safe(res)


@app.get("/api/harness/tools")
def harness_tools_list():
    """Phase 24: List sanctioned clean-room read-only agent harness tools."""
    from .harness.clean_room_tools import list_available_tools

    return {
        "ok": True,
        "read_only_only": True,
        "shell_execution_enabled": False,
        "tools": list_available_tools(),
    }


@app.post("/api/harness/tools/run")
def harness_tools_run(req: HarnessToolRunRequest):
    """Phase 24: Execute a strictly allowlisted clean-room read-only repo tool."""
    from .harness.clean_room_tools import run_tool

    result = json_safe(run_tool(req.name, req.args if isinstance(req.args, dict) else {}))
    if result.get("blocked"):
        return JSONResponse(status_code=403, content=result)
    if not result.get("ok", False):
        return JSONResponse(status_code=400, content=result)
    return result
