"""Phase 22 master release smoke verification.

Checks (live where safe, mocked for all order paths):
1. Live NVIDIA model discovery + verify-all saved providers using the local
   config/local_secrets.json (logs ONLY counts, model names and masked keys).
2. Live Delta Exchange India public ticker (BTCUSD) + 4-venue WorldDataHub.
3. Dual-Pass Proposer + Critic decision check.
4. Mocked exchange-native SL/TP, fail-safe rollback and kill-switch flatten
   for Delta India and ccxt (never sends a real order).
5. Logo SVG/ICO and Windows Desktop + Start Menu shortcuts exist.

Run from the repo root:  python scripts/phase22_master_smoke.py
"""
from __future__ import annotations

import json
import os
import stat
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

os.environ.pop("YQ_ALLOW_LIVE_TRADING", None)
os.environ.pop("YQ_EXECUTION_MODE", None)

from yq.execution import exchange_settings as es  # noqa: E402
from yq.execution.delta_india import (  # noqa: E402
    DeltaIndiaClient,
    DELTA_INDIA_LIVE_BASE_URL,
    DELTA_INDIA_TESTNET_BASE_URL,
)
from yq.execution.ccxt_executor import UnifiedExecutionEngine  # noqa: E402
from yq.harness import llm_providers  # noqa: E402
from yq.harness import trading_brain as tb  # noqa: E402
from yq.data import world_data_hub as wdh  # noqa: E402

OUT_DIR = ROOT / "reports" / "phase22"
OUT_JSON = OUT_DIR / "PHASE22_MASTER_SMOKE.json"
OUT_MD = OUT_DIR / "PHASE22_REPORT.md"


def _rss_mb():
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / (1024 * 1024), 2)
    except Exception:
        return None


class _Resp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text or json.dumps(payload or {})

    def json(self):
        return self._payload


class FakeDeltaHttp:
    def __init__(self, fail_stop=False):
        self.requests = []
        self.orders = []
        self.fail_stop = fail_stop
        self.open_positions = [{"product_id": 27, "symbol": "BTCUSD", "size": 2, "side": "buy"}]
        self._seq = 0

    def request(self, method, url, headers=None, content=None):
        body = json.loads(content) if content else None
        self.requests.append({"method": method, "url": url, "headers": headers or {}, "body": body})
        path = url.split("delta.exchange")[-1].split("deltaex.org")[-1]
        if method == "GET" and path.startswith("/v2/products"):
            return _Resp(200, {"result": [{"id": 27, "symbol": "BTCUSD", "contract_value": "0.001", "state": "live", "contract_type": "perpetual_futures"}]})
        if method == "POST" and path.startswith("/v2/orders"):
            self.orders.append(body)
            if body and body.get("order_type") == "stop_market_order" and self.fail_stop:
                return _Resp(400, {"error": "stop rejected"}, text='{"error":"stop rejected"}')
            self._seq += 1
            if body and body.get("reduce_only") and body.get("order_type") == "market_order":
                self.open_positions = []
            return _Resp(200, {"result": {"id": f"SMOKE-{self._seq}", "success": True}})
        if method == "DELETE" and path.startswith("/v2/orders/all"):
            return _Resp(200, {"result": {"cancelled": True}})
        if method == "GET" and path.startswith("/v2/positions/margined"):
            return _Resp(200, {"result": list(self.open_positions)})
        if method == "POST" and path.startswith("/v2/positions/close_all"):
            return _Resp(200, {"result": {"ok": True}})
        return _Resp(404, {"error": "not found"}, text='{"error":"not found"}')


class FakeCCXT:
    def __init__(self, fail_stop=False, positions=None):
        self.calls = []
        self.fail_stop = fail_stop
        self.positions = list(positions or [])
        self._id = 0

    def create_order(self, symbol, otype, side, amount, price=None, params=None):
        self.calls.append({"type": otype, "side": side, "params": dict(params or {})})
        if otype == "STOP_MARKET" and self.fail_stop:
            raise RuntimeError("stop rejected")
        self._id += 1
        if otype == "market" and (params or {}).get("reduceOnly"):
            self.positions = []
        return {"id": f"CSMOKE-{self._id}", "status": "FILLED"}

    def cancel_all_orders(self, symbol=None):
        self.calls.append({"cancel_all_orders": True})
        return []

    def fetch_positions(self, symbols=None):
        return list(self.positions)

    def close(self):
        pass


def main() -> int:
    started = time.perf_counter()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    checks: dict = {}

    # 1. Live LLM discovery + verify-all (real local secret file; never printed).
    t0 = time.perf_counter()
    disc = llm_providers.discover_provider_models("nvidia", timeout=12.0)
    discovery = {
        "provider": "nvidia",
        "live": bool(disc.get("live")),
        "source": disc.get("source"),
        "models_count": int(disc.get("count") or 0),
        "has_key": bool(disc.get("has_key")),
        "key_masked": disc.get("key_masked"),
        "top_models": [m.get("id") for m in (disc.get("models") or [])[:10]],
        "error": disc.get("error"),
    }
    verify = llm_providers.verify_all_configured_providers(timeout=8.0)
    verify_safe = {
        "ok": bool(verify.get("ok")),
        "active_provider": verify.get("active_provider"),
        "active_model": verify.get("active_model"),
        "active_default_updated": bool(verify.get("active_default_updated")),
        "providers": [
            {
                "provider": p.get("provider"),
                "ok": p.get("ok"),
                "has_key": p.get("has_key"),
                "key_masked": p.get("key_masked"),
                "working_models_count": p.get("working_models_count"),
                "verified_model": p.get("verified_model"),
                "latency_ms": p.get("latency_ms"),
                "error": p.get("error"),
            }
            for p in (verify.get("providers") or [])
        ],
    }
    nv_verify = next((p for p in verify_safe["providers"] if p.get("provider") == "nvidia"), None)
    # Google/Agni failures can be external (quota/base URL), so the hard check is NVIDIA working.
    checks["live_llm"] = {
        "ok": bool(discovery["live"] and discovery["models_count"] >= 25 and nv_verify and nv_verify.get("ok")),
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "discovery": discovery,
        "verify_all": verify_safe,
    }

    # 2. Live Delta India public ticker + 4-venue WorldDataHub.
    t0 = time.perf_counter()
    ticker_out = {"ok": False}
    try:
        c = DeltaIndiaClient(base_url=DELTA_INDIA_LIVE_BASE_URL, timeout=10.0)
        try:
            t = c.get_ticker("BTCUSD")
            ticker_out = {
                "ok": t.get("last") is not None,
                "symbol": "BTCUSD",
                "last": t.get("last"),
                "bid": t.get("bid"),
                "ask": t.get("ask"),
                "bid_ask_spread_bps": t.get("bid_ask_spread_bps"),
                "source": t.get("source"),
            }
        finally:
            c.close()
    except Exception as exc:
        ticker_out["error"] = f"{type(exc).__name__}: {exc}"[:200]
    hub_out = {"ok": False}
    try:
        snap = wdh.build_unified_snapshot(["BTCUSDT"])
        sym = (snap.get("symbols") or {}).get("BTCUSDT") or {}
        venues = {}
        for v in ("binance", "bybit", "hyperliquid", "delta_india"):
            d = sym.get(v) or {}
            venues[v] = {"last": d.get("last"), "reached": d.get("last") is not None}
        hub_out = {
            "ok": sum(1 for v in venues.values() if v["reached"]) >= 2,
            "venues": venues,
            "venues_reached": [k for k, v in venues.items() if v["reached"]],
            "venues_total": 4,
        }
    except Exception as exc:
        hub_out["error"] = f"{type(exc).__name__}: {exc}"[:200]
    checks["live_market_data"] = {
        "ok": bool(ticker_out.get("ok") and hub_out.get("ok")),
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "delta_india_ticker": ticker_out,
        "world_data_hub": hub_out,
    }

    # 3. Dual-Pass Proposer + Critic.
    crit_sample_snapshot = {
        "symbols": {
            "BTCUSDT": {
                "binance": {"last": 50000.0, "bid_ask_spread_bps": 2.0, "funding_rate": 0.0001},
                "bybit": {"last": 50001.0, "bid_ask_spread_bps": 2.0, "funding_rate": 0.0001},
                "delta_india": {"last": 50000.0, "bid_ask_spread_bps": 2.0, "funding_rate": 0.0001},
                "hyperliquid": {"last": 50001.0, "bid_ask_spread_bps": 2.0, "funding_rate": 0.0001},
            }
        },
        "global": {"fear_greed_index": 50},
    }
    weak = tb.run_adversarial_critic(
        {"action": "LONG", "confidence": 0.55, "stop_loss_bps": 100.0, "take_profit_bps": 120.0},
        crit_sample_snapshot, "BTCUSDT",
        risk_profile={"name": "BALANCED", "min_rr": 2.0, "min_confidence": 0.65},
    )
    good = tb.run_adversarial_critic(
        {"action": "LONG", "confidence": 0.8, "stop_loss_bps": 100.0, "take_profit_bps": 300.0},
        crit_sample_snapshot, "BTCUSDT",
        risk_profile={"name": "BALANCED", "min_rr": 2.0, "min_confidence": 0.65},
    )
    live_decision = None
    try:
        brain = tb.LLMBrainClient()
        bars_1h = wdh.fetch_recent_ohlcv("BTCUSDT", "1h", 30)
        bars_4h = wdh.fetch_recent_ohlcv("BTCUSDT", "4h", 30)
        live_decision = brain.decide(snap, "BTCUSDT", bars_1h, bars_4h)
    except Exception as exc:
        live_decision = {"error": f"{type(exc).__name__}: {exc}"[:200]}
    checks["dual_pass_critic"] = {
        "ok": bool(weak.get("approved") is False and good.get("approved") is True),
        "weak_rr_veto": {"approved": weak.get("approved"), "reasons": weak.get("reasons")},
        "good_setup_approved": {"approved": good.get("approved"), "verdict": good.get("verdict")},
        "live_decision": {
            "action": (live_decision or {}).get("action"),
            "proposed_action": (live_decision or {}).get("proposed_action"),
            "confidence": (live_decision or {}).get("confidence"),
            "critic": (live_decision or {}).get("critic"),
            "error": (live_decision or {}).get("error"),
        },
    }

    # 4. Mocked exchange-native SL/TP + rollback + kill-switch flatten.
    delta_http = FakeDeltaHttp(fail_stop=False)
    dc = DeltaIndiaClient(base_url=DELTA_INDIA_TESTNET_BASE_URL, api_key="mock-key", api_secret="mock-secret", http_client=delta_http)
    d_order = dc.place_order("BTCUSDT", "BUY", quantity=1, stop_loss=49000.0, take_profit=52000.0)
    d_types = [o.get("order_type") for o in delta_http.orders]

    roll_http = FakeDeltaHttp(fail_stop=True)
    rc = DeltaIndiaClient(base_url=DELTA_INDIA_TESTNET_BASE_URL, api_key="mock-key", api_secret="mock-secret", http_client=roll_http)
    r_order = rc.place_order("BTCUSDT", "BUY", quantity=1, stop_loss=49000.0)
    r_types = [o.get("order_type") for o in roll_http.orders]

    ks_http = FakeDeltaHttp()
    kc = DeltaIndiaClient(base_url=DELTA_INDIA_TESTNET_BASE_URL, api_key="mock-key", api_secret="mock-secret", http_client=ks_http)
    ks_res = kc.activate_kill_switch()

    # ccxt path mocked engine (temp data dir + temp secrets file, no real network order).
    import tempfile
    tmp_dir = Path(tempfile.mkdtemp(prefix="yq-phase22-smoke-"))
    _orig_es_path = es.DEFAULT_SECRETS_PATH
    es.DEFAULT_SECRETS_PATH = tmp_dir / "local_secrets.json"
    es.save_exchange_settings(
        active_exchange="binance",
        exchange_keys={
            "binance_testnet_api_key": "smoke-testnet-key-1111",
            "binance_testnet_api_secret": "smoke-testnet-secret-2222",
        },
    )
    ccxt_engine = UnifiedExecutionEngine(mode="BINANCE_TESTNET", data_dir=str(tmp_dir))
    ccxt_engine.exchange_venue = "binance"
    fake_ccxt = FakeCCXT()
    ccxt_engine._exchange = fake_ccxt
    ccxt_order = ccxt_engine.place_order("BTCUSDT", "BUY", "MARKET", 0.001, 50000.0, stop_loss=49000.0, take_profit=52000.0)
    ccxt_types = [c["type"] for c in fake_ccxt.calls if "type" in c]
    fake_ccxt_roll = FakeCCXT(fail_stop=True)
    ccxt_engine._exchange = fake_ccxt_roll
    ccxt_roll = ccxt_engine.place_order("ETHUSDT", "BUY", "MARKET", 0.001, 3000.0, stop_loss=2900.0)
    fake_ccxt_ks = FakeCCXT(positions=[{"symbol": "BTC/USDT:USDT", "side": "long", "contracts": 0.001}])
    ccxt_engine._exchange = fake_ccxt_ks
    ccxt_ks = ccxt_engine.activate_kill_switch()
    ccxt_engine.close()
    es.DEFAULT_SECRETS_PATH = _orig_es_path
    checks["mocked_exchange_native_safety"] = {
        "ok": bool(
            d_order.get("ok") and d_types == ["market_order", "stop_market_order", "take_profit_market"]
            and r_order.get("ok") is False and r_order.get("position_closed") is True
            and r_types == ["market_order", "stop_market_order", "market_order"]
            and ks_res.get("verified_flat") is True
            and ccxt_order.get("ok") and "STOP_MARKET" in ccxt_types
            and ccxt_roll.get("ok") is False and ccxt_roll.get("rollback", {}).get("ok") is True
            and ccxt_ks.get("verified_flat") is True
        ),
        "delta_india": {
            "sl_tp_order_types": d_types,
            "sl_tp_order_id": d_order.get("stop_loss_order_id"),
            "rollback_order_types": r_types,
            "rollback_ok": r_order.get("position_closed"),
            "kill_switch_verified_flat": ks_res.get("verified_flat"),
        },
        "ccxt_binance": {
            "order_types": ccxt_types,
            "rollback_ok": ccxt_roll.get("rollback", {}).get("ok"),
            "kill_switch_verified_flat": ccxt_ks.get("verified_flat"),
        },
    }

    # 5. Logo + Windows shortcuts.
    svg = ROOT / "desktop" / "assets" / "yaduveer_logo.svg"
    ico = ROOT / "desktop" / "assets" / "yaduveer_logo.ico"
    home = Path.home()
    desktop_l = [home / "OneDrive" / "Desktop" / "YADUVEER QUANT OS.lnk", home / "Desktop" / "YADUVEER QUANT OS.lnk"]
    desktop_found = next((p for p in desktop_l if p.exists() and p.stat().st_size > 0), None)
    programs_lnk = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "YADUVEER QUANT OS.lnk"
    checks["logo_and_shortcuts"] = {
        "ok": bool(
            svg.exists() and svg.stat().st_size > 200
            and ico.exists() and ico.stat().st_size > 1000
            and desktop_found is not None
            and programs_lnk.exists() and programs_lnk.stat().st_size > 0
        ),
        "svg_path": str(svg),
        "svg_bytes": svg.stat().st_size if svg.exists() else 0,
        "ico_path": str(ico),
        "ico_bytes": ico.stat().st_size if ico.exists() else 0,
        "desktop_shortcut": str(desktop_found) if desktop_found else None,
        "desktop_shortcut_bytes": desktop_found.stat().st_size if desktop_found else 0,
        "start_menu_shortcut": str(programs_lnk),
        "start_menu_shortcut_bytes": programs_lnk.stat().st_size if programs_lnk.exists() else 0,
    }

    peak_rss = _rss_mb()
    checks["peak_rss_mb"] = peak_rss
    all_passed = all(bool(v.get("ok")) for k, v in checks.items() if isinstance(v, dict) and "ok" in v) and (peak_rss is None or peak_rss < 400)

    result = {
        "phase": "phase22",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "all_checks_passed": all_passed,
        "elapsed_seconds": round(time.perf_counter() - started, 2),
        "peak_rss_mb": peak_rss,
        "checks": checks,
        "safety": {
            "default_mode": es.load_exchange_config()["mode"],
            "mock_exchange_only": True,
            "raw_keys_logged": False,
        },
    }
    OUT_JSON.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")

    # Markdown report.
    llm = checks["live_llm"]
    mkt = checks["live_market_data"]
    crit = checks["dual_pass_critic"]
    mock = checks["mocked_exchange_native_safety"]
    logo = checks["logo_and_shortcuts"]
    lines = [
        "# Phase 22 — Final Production Release Report",
        "",
        f"Generated: {result['generated_at_utc']}",
        f"All checks passed: **{all_passed}**",
        f"Elapsed: {result['elapsed_seconds']} s · Peak RSS: {peak_rss} MB",
        "",
        "## 1. Live LLM model discovery & provider verification",
        f"- NVIDIA live discovery: `{llm['discovery']['models_count']}` chat models (source={llm['discovery']['source']}, live={llm['discovery']['live']})",
        f"- NVIDIA key: `{llm['discovery']['key_masked']}` · active model: `{llm['verify_all']['active_model']}` · default updated: {llm['verify_all']['active_default_updated']}",
        "- Provider verify-all results:",
    ]
    for p in llm["verify_all"]["providers"]:
        lines.append(
            f"  - `{p['provider']}`: ok={p['ok']} · working_models={p['working_models_count']} · "
            f"verified_model={p['verified_model']} · {p['latency_ms']} ms · key={p['key_masked']} · error={p['error']}"
        )
    lines += [
        "",
        "## 2. Delta Exchange India public ticker + 4-venue WorldDataHub",
        f"- Delta India BTCUSD: last={mkt['delta_india_ticker'].get('last')} bid={mkt['delta_india_ticker'].get('bid')} ask={mkt['delta_india_ticker'].get('ask')} spread={mkt['delta_india_ticker'].get('bid_ask_spread_bps')} bps",
        f"- WorldDataHub venues reached: {mkt['world_data_hub'].get('venues_reached')} ({mkt['world_data_hub'].get('venues_total')} venues)",
        "",
        "## 3. Dual-Pass Adversarial Critic",
        f"- Weak R:R veto: {crit['weak_rr_veto']['reasons']}",
        f"- Good setup approved: {crit['good_setup_approved']}",
        f"- Live decision: action={crit['live_decision'].get('action')} proposed={crit['live_decision'].get('proposed_action')} critic={(crit['live_decision'].get('critic') or {}).get('verdict')}",
        "",
        "## 4. Mocked exchange-native SL/TP, rollback and kill-switch flatten",
        f"- Delta India order types: {mock['delta_india']['sl_tp_order_types']}",
        f"- Delta India rollback: {mock['delta_india']['rollback_order_types']} · closed={mock['delta_india']['rollback_ok']}",
        f"- Delta India kill-switch verified flat: {mock['delta_india']['kill_switch_verified_flat']}",
        f"- ccxt Binance order types: {mock['ccxt_binance']['order_types']}",
        f"- ccxt rollback ok: {mock['ccxt_binance']['rollback_ok']} · kill-switch verified flat: {mock['ccxt_binance']['kill_switch_verified_flat']}",
        "",
        "## 5. Logo & Windows install",
        f"- SVG: `{logo['svg_path']}` ({logo['svg_bytes']} bytes)",
        f"- ICO: `{logo['ico_path']}` ({logo['ico_bytes']} bytes)",
        f"- Desktop shortcut: `{logo['desktop_shortcut']}`",
        f"- Start Menu shortcut: `{logo['start_menu_shortcut']}`",
        "",
        "## Safety",
        "- No real orders were placed. All order-path checks used in-process mocks.",
        "- Raw keys are never logged or written to reports; only masked values appear.",
        "- Default execution mode stays SHADOW_DRY_RUN.",
    ]
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({
        "all_checks_passed": all_passed,
        "elapsed_seconds": result["elapsed_seconds"],
        "peak_rss_mb": peak_rss,
        "nvidia_models": llm["discovery"]["models_count"],
        "active_model": llm["verify_all"]["active_model"],
        "providers": [(p["provider"], p["ok"], p["verified_model"]) for p in llm["verify_all"]["providers"]],
        "delta_ticker": mkt["delta_india_ticker"].get("last"),
        "venues_reached": mkt["world_data_hub"].get("venues_reached"),
        "checks": {k: v.get("ok") for k, v in checks.items() if isinstance(v, dict) and "ok" in v},
    }, indent=2))
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
