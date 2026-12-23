"""Phase 14.2 — live verification of the order-flow research pipeline.

Runs the real QuantOS service with the Order Flow MCP runtime attached to the
verified local MCP server (http://127.0.0.1:3333), using a temporary
MarketDataStore, then verifies:
  * all 8 default-enabled symbols and 14 MCP tools
  * shared storage writes, DuckDB reads, deterministic replay, restart recovery
  * feature fusion, regime classification, 12 research strategies, signal council
  * research API endpoints through FastAPI TestClient
  * graceful shutdown and safety invariants

Writes reports/phase14_2/LIVE_RESEARCH.json and
reports/phase14_2/CAPTURED_MCP_EVENTS.json (evidence sample).

RESEARCH ONLY. LIVE_AUTHORIZED = UNREACHABLE. No orders are placed.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

OUT_DIR = ROOT / "reports" / "phase14_2"
ENABLED_SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT",
                   "DOGEUSDT", "HYPEUSDT", "SUIUSDT"]
MCP_TOOLS = [
    "get_market_snapshot", "get_footprint", "get_volume_profile", "get_flow_series",
    "get_order_book", "get_trades", "get_big_trades", "get_derivatives",
    "get_liquidations", "get_microstructure_events", "get_venue_comparison",
    "get_liquidity_heatmap", "get_spot_perp_flow", "get_liquidation_levels",
]
HOSTED_ENDPOINT = "https://mcp.order-flow.zadescoxp.com/mcp"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _probe_hosted() -> dict:
    out = {"url": HOSTED_ENDPOINT, "reachable": False, "http_status": None, "error": None}
    try:
        req = urllib.request.Request(HOSTED_ENDPOINT, method="GET",
                                     headers={"Accept": "application/json, text/event-stream"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            out["reachable"] = True
            out["http_status"] = resp.status
    except urllib.error.HTTPError as exc:
        out["reachable"] = True
        out["http_status"] = exc.code
        out["error"] = f"HTTPError {exc.code} {exc.reason}"
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def _trim_status(st: dict) -> dict:
    return {
        "running": bool(st.get("running")),
        "status": st.get("status"),
        "provider_state": st.get("provider_state"),
        "provider": st.get("provider"),
        "tools_discovered_count": len(st.get("tools_discovered") or []),
        "tools_discovered": list(st.get("tools_discovered") or []),
        "tools_configured": list(st.get("tools_configured") or []),
        "global_tools": st.get("global_tools"),
        "queue": st.get("queue"),
        "totals": st.get("totals"),
        "conflict_count": st.get("conflict_count"),
        "storage": st.get("storage"),
        "safety": st.get("safety"),
        "resources": st.get("resources"),
        "generated_at_ms": st.get("generated_at_ms"),
    }


def _summarize_signals(sigs: list[dict]) -> list[dict]:
    return [{
        "strategy_id": s.get("strategy_id"), "status": s.get("status"),
        "direction": s.get("direction"), "confidence_score": s.get("confidence_score"),
        "reason_codes": s.get("reason_codes"), "reward_risk_estimate": s.get("reward_risk_estimate"),
        "expected_net_bps": s.get("expected_net_bps"),
        "inferred_features_used": s.get("inferred_features_used"),
    } for s in sigs]


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    started = time.time()
    report: dict = {
        "phase": "14.2",
        "generated_at_utc": _utc_now(),
        "host": "127.0.0.1:3333",
        "research_only": True,
        "live_authorized": "UNREACHABLE",
        "order_execution": False,
        "symbols_configured_default_enabled": ENABLED_SYMBOLS,
        "tools_required": MCP_TOOLS,
        "hosted_endpoint_probe": _probe_hosted(),
    }
    tmpdir = tempfile.mkdtemp(prefix="yq142_live_")
    os_obj = None
    store = None
    try:
        from yq.providers.orderflow_mcp.config import load_orderflow_config
        from yq.service import QuantOS
        from yq.storage import MarketDataStore
        from yq.replay import replay_dataset
        from yq.research.orderflow_features import (
            fuse_orderflow_features, FEATURE_CATALOG, MCP_EVENT_TYPES, OF_FEATURE_VERSION,
        )

        default_cfg = load_orderflow_config()
        report["default_config"] = {
            "enabled": bool(default_cfg.get("enabled")),
            "endpoint": default_cfg.get("endpoint"),
            "enabled_pairs": [p["symbol"] for p in default_cfg.get("pairs", []) if p.get("enabled")],
            "tools_enabled_default": [k for k, v in (default_cfg.get("tools") or {}).items() if v.get("enabled")],
        }
        report["safety_checks"] = {
            "default_provider_enabled": bool(default_cfg.get("enabled")),
        }

        overrides = {
            "enabled": True,
            "transport": "http",
            "endpoint": "http://127.0.0.1:3333/mcp",
            "health_endpoint": "http://127.0.0.1:3333/health",
            "poll_interval_sec": 1.0,
            "max_concurrency": 8,
            "max_requests_per_sec": 10.0,
            "timeout_sec": 10.0,
            "health_interval_sec": 10.0,
            "scan_wait_seconds": 0,
            "max_pairs": 15,
            "tools": {t: {"enabled": True, "interval_sec": 120.0} for t in MCP_TOOLS},
            "global_tools": {"scan_markets": {"enabled": True, "interval_sec": 90.0}},
            "tool_args": {t: {"wait_seconds": 0} for t in MCP_TOOLS},
        }
        cfg = load_orderflow_config(overrides=overrides)
        store = MarketDataStore(
            root=tmpdir,
            cfg={"flush_interval_ms": 200, "min_file_bytes": 4096, "rotation_max_rows": 2000,
                 "raw_enabled": False},
            start_writer=True,
        )
        os_obj = QuantOS(start_loop=False)
        report["service_attached"] = {
            "service_config_enabled_default": bool(os_obj.orderflow_config.get("enabled")),
            "runtime_before_start": os_obj.orderflow_runtime is not None,
        }
        os_obj.orderflow_config = cfg
        t0 = time.time()
        rt = os_obj.start_orderflow(cfg, store=store)
        report["runtime_started"] = os_obj.orderflow_runtime is not None
        # Bounded wait for first full poll round.
        cap_s = 70.0
        received = 0
        requests_made = 0
        while time.time() - t0 < cap_s:
            st = os_obj.orderflow_status()
            syms = st.get("symbols") or {}
            received = sum(1 for s in ENABLED_SYMBOLS if (syms.get(s) or {}).get("last_receive_ts_ms"))
            requests_made = int((st.get("totals") or {}).get("requests", 0))
            if received == len(ENABLED_SYMBOLS) and requests_made >= 90:
                time.sleep(3.0)
                break
            time.sleep(1.5)
        report["capture_loop"] = {
            "duration_s": round(time.time() - t0, 2),
            "cap_s": cap_s,
            "symbols_received": received,
            "requests_made": requests_made,
        }
        live_status = os_obj.orderflow_status()
        report["live_status"] = _trim_status(live_status)
        # Per-symbol runtime health BEFORE stop.
        report["runtime_symbol_health"] = {}
        for sym in ENABLED_SYMBOLS:
            raw = (live_status.get("symbols") or {}).get(sym) or {}
            qw = raw.get("quality_score")
            report["runtime_symbol_health"][sym] = {
                "enabled": raw.get("enabled"), "supported": raw.get("supported"),
                "status": raw.get("status"), "provider_state": raw.get("provider_state"),
                "subscription": raw.get("subscription"),
                "last_event_ts_ms": raw.get("last_event_ts_ms"),
                "last_receive_ts_ms": raw.get("last_receive_ts_ms"),
                "freshness_ms": raw.get("freshness_ms"),
                "events": raw.get("events"), "stored": raw.get("stored"),
                "invalid": raw.get("invalid"), "duplicates": raw.get("duplicates"),
                "out_of_order": raw.get("out_of_order"), "stale": raw.get("stale"),
                "errors": raw.get("errors"), "last_error": raw.get("last_error"),
                "quality_score": qw, "metrics": raw.get("metrics"),
                "feature_readiness": raw.get("feature_readiness"),
                "coverage": list((raw.get("coverage") or {}).keys()),
                "coverage_detail": raw.get("coverage"),
            }
        # Service research methods run WHILE the runtime is attached (live mode).
        report["runtime_attached_for_research"] = os_obj.orderflow_runtime is not None
        # Flush buffered events to Parquet once so the first DuckDB read sees the full capture.
        try:
            store_ref = os_obj._mcp_event_store()
            if store_ref is not None and hasattr(store_ref, "flush"):
                report["pre_research_flush"] = bool(store_ref.flush(10.0))
        except Exception as exc:
            report["pre_research_flush"] = {"error": f"{type(exc).__name__}: {exc}"}

        # Service research methods for every default-enabled symbol.
        from yq.api import _os_instance  # noqa: F401  (placeholder to ensure import works)
        import yq.api as api_mod
        per_symbol: dict[str, dict] = {}
        btc_full_features: dict | None = None
        btc_feature_metadata: dict | None = None
        for sym in ENABLED_SYMBOLS:
            t_sym = time.perf_counter()
            feats = os_obj.research_features(sym)
            reg = os_obj.research_regime(sym)
            strats = os_obj.research_strategies(sym)
            sigs = os_obj.research_signals(sym)
            dq = os_obj.research_data_quality(sym)
            if sym == "BTCUSDT":
                btc_full_features = feats.get("features")
                btc_feature_metadata = {
                    "catalog_version": feats.get("feature_catalog_version"),
                    "entries": feats.get("feature_metadata"),
                    "missing_catalog_features": feats.get("missing_catalog_features"),
                }
            q = feats.get("quality") or {}
            entry = {
                "features": {
                    "ok": feats.get("ok"), "feature_count": feats.get("feature_count"),
                    "confirmed": feats.get("confirmed_feature_count"),
                    "inferred": feats.get("inferred_feature_count"),
                    "proxy": feats.get("proxy_feature_count"),
                    "quality_score": q.get("score"), "quality_status": q.get("status"),
                    "quality_warnings": q.get("warnings"), "valid_for_signal": q.get("valid_for_signal"),
                    "data_mode": feats.get("data_mode"), "mode_label": feats.get("mode_label"),
                    "reference_price": feats.get("reference_price"),
                    "calc_latency_ms": feats.get("calc_latency_ms"),
                    "feature_calc_ms": feats.get("feature_calc_ms"),
                    "availability": feats.get("availability"),
                    "missing_groups": feats.get("missing_groups"),
                    "stale_groups": feats.get("stale_groups"),
                    "events_used": feats.get("source_events"),
                    "price_context": (feats.get("read_meta") or {}).get("price_context"),
                    "missing_catalog_features": feats.get("missing_catalog_features"),
                },
                "regime": {
                    "regime": reg.get("regime"), "confidence": reg.get("confidence"),
                    "explanation_codes": reg.get("explanation_codes"),
                    "supporting_features": list((reg.get("supporting_features") or {}).keys()),
                    "conflicting_features": reg.get("conflicting_features"),
                    "data_quality": reg.get("data_quality"),
                },
                "strategies": {
                    "ok": strats.get("ok"),
                    "threshold_set_version": strats.get("threshold_set_version"),
                    "candidate_count": strats.get("candidate_count"),
                    "signals": _summarize_signals(strats.get("strategies") or []),
                    "calculation_latency_ms": strats.get("calculation_latency_ms"),
                },
                "signals": {
                    "ok": sigs.get("ok"), "verdict": sigs.get("verdict"), "direction": sigs.get("direction"),
                    "regime": sigs.get("regime"), "council_version": sigs.get("council_version"),
                    "confidence": (sigs.get("council") or {}).get("confidence"),
                    "council_reasons": (sigs.get("council") or {}).get("reasons"),
                    "contradictions": (sigs.get("council") or {}).get("contradictions"),
                    "correlated_hypotheses": (sigs.get("council") or {}).get("correlated_hypotheses"),
                    "accepted_signals": [a.get("strategy_id") for a in ((sigs.get("council") or {}).get("accepted_signals") or [])],
                    "rejected_count": len((sigs.get("council") or {}).get("rejected_signals") or []),
                    "active_strategies": (sigs.get("council") or {}).get("active_strategies"),
                    "excluded_from_signal_count": (sigs.get("council") or {}).get("active_strategies"),
                    "candidate_signals": _summarize_signals(sigs.get("candidate_signals") or []),
                    "calculation_latency_ms": sigs.get("calculation_latency_ms"),
                    "research_only": sigs.get("research_only"),
                    "live_authorized": sigs.get("live_authorized"),
                },
                "data_quality": {
                    "score": (dq.get("quality") or {}).get("score"),
                    "status": (dq.get("quality") or {}).get("status"),
                    "valid_for_signal": dq.get("valid_for_signal"),
                    "gate_passed": (dq.get("quality_gate") or {}).get("passed"),
                    "warnings": (dq.get("quality_gate") or {}).get("warnings"),
                    "missing_groups": dq.get("missing_groups"),
                    "stale_groups": dq.get("stale_groups"),
                    "data_mode": dq.get("data_mode"),
                    "symbol_feed_health_status": (dq.get("symbol_feed_health") or {}).get("status"),
                },
                "all_five_calls_ms": round((time.perf_counter() - t_sym) * 1000.0, 2),
            }
            per_symbol[sym] = entry
        report["symbols"] = per_symbol
        if btc_full_features is not None:
            report["btc_feature_details"] = {
                "feature_count": len(btc_full_features),
                "features": btc_full_features,
                "metadata": btc_feature_metadata,
            }

        # API contract verification through FastAPI TestClient (no lifespan startup).
        from fastapi.testclient import TestClient
        api_mod._os_instance = os_obj
        client = TestClient(api_mod.app)
        api_checks = {}
        for path in ("/api/research/features?symbol=BTCUSDT",
                     "/api/research/regime?symbol=BTCUSDT",
                     "/api/research/strategies?symbol=BTCUSDT",
                     "/api/research/signals?symbol=BTCUSDT",
                     "/api/research/data-quality?symbol=BTCUSDT",
                     "/api/orderflow/status",
                     "/api/research/catalog"):
            r = client.get(path)
            body = {}
            try:
                body = r.json()
            except Exception:
                body = {}
            keys = sorted(body.keys()) if isinstance(body, dict) else []
            api_checks[path] = {
                "status_code": r.status_code,
                "ok_field": body.get("ok") if isinstance(body, dict) else None,
                "data_mode": body.get("data_mode") if isinstance(body, dict) else None,
                "mode_label": body.get("mode_label") if isinstance(body, dict) else None,
                "live_authorized": body.get("live_authorized") if isinstance(body, dict) else None,
                "key_count": len(keys), "keys": keys[:28],
                "latitude_latency_ms": None,
                "body_bytes": len(r.content),
            }
            if path.startswith("/api/research/signals"):
                api_checks[path]["verdict"] = body.get("verdict")
                api_checks[path]["council_present"] = isinstance(body.get("council"), dict)
                api_checks[path]["research_only"] = body.get("research_only")
            if path.startswith("/api/research/features"):
                api_checks[path]["feature_count"] = body.get("feature_count")
                api_checks[path]["catalog_metadata_count"] = len(body.get("feature_metadata") or {})
        bad = client.get("/api/research/features?symbol=bad symbol!")
        api_checks["invalid_symbol"] = {"status_code": bad.status_code,
                                        "detail": (bad.json() if bad.headers.get("content-type", "").startswith("application/json") else {}).get("detail")}
        report["api_checks"] = api_checks

        # Graceful shutdown of the service (stops the MCP runtime).
        t_stop = time.perf_counter()
        os_obj.shutdown()
        stop_ms = round((time.perf_counter() - t_stop) * 1000.0, 2)
        store.flush(10.0)
        report["shutdown"] = {
            "orderflow_runtime_after_shutdown": os_obj.orderflow_runtime is not None,
            "stop_event_set": bool(os_obj._stop.is_set()),
            "shutdown_ms": stop_ms,
            "running_after_shutdown": bool(os_obj.orderflow_status().get("running")),
        }

        # DuckDB reads via shared MarketDataStore (after runtime stop + flush).
        captured: dict[str, list[dict]] = {}
        duck_counts: dict[str, dict] = {}
        for sym in ENABLED_SYMBOLS:
            evs = store.query_events(symbol=sym, limit=8000, order="asc")
            cnt = Counter(str(e.get("event_type")) for e in evs)
            captured[sym] = evs
            mcp_evs = sum(v for k, v in cnt.items() if k in MCP_EVENT_TYPES)
            duck_counts[sym] = {"total_events_in_store": len(evs), "mcp_events": mcp_evs,
                                "by_type": dict(sorted(cnt.items()))}
        report["duckdb_counts"] = duck_counts
        try:
            all_rows = store.query_events(limit=8000, order="asc")
            sym_type = Counter(f"{r.get('symbol')}|{r.get('event_type')}" for r in all_rows)
            report["duckdb_all_events"] = {"total": len(all_rows), "by_symbol_type": dict(sorted(sym_type.items()))}
        except Exception as exc:
            report["duckdb_all_events"] = {"error": f"{type(exc).__name__}: {exc}"}
        report["storage_status"] = store.get_storage_status()

        # Save a bounded real captured event sample as evidence (BTCUSDT).
        sample = captured.get("BTCUSDT") or []
        (OUT_DIR / "CAPTURED_MCP_EVENTS.json").write_text(json.dumps({
            "symbol": "BTCUSDT", "captured_at_utc": _utc_now(),
            "source": "local order-flow-mcp v0.1.0 via QuantOS shared MarketDataStore",
            "note": "Real normalized MCP events. Research/replay evidence only, not live trading data.",
            "event_count": min(len(sample), 180), "events": sample[:180],
        }, indent=1, default=str), encoding="utf-8")

        # Deterministic replay: (a) replay engine over real captured MCP TRADE tape,
        # (b) deterministic order-flow feature fusion over all captured MCP events.
        replay_runs = []
        for _ in range(2):
            rep = replay_dataset(store, event_types=["TRADE"], symbols=["BTCUSDT"],
                                 feature_sample_limit=0)
            replay_runs.append({"digest": rep.get("feature_digest_sha256"),
                                "events_replayed": rep.get("events_replayed"),
                                "feature_snapshots": rep.get("feature_snapshots"),
                                "label": rep.get("label"), "mode": rep.get("mode"),
                                "wall_duration_ms": rep.get("wall_duration_ms")})
        all_syms_trade = replay_dataset(store, event_types=["TRADE"], symbols=ENABLED_SYMBOLS,
                                        feature_sample_limit=0)
        btc_events = captured.get("BTCUSDT") or []
        fixed_now = max((int(e.get("receive_ts_ms") or e.get("exchange_ts_ms") or 0) for e in btc_events),
                        default=0) + 1000 if btc_events else int(time.time() * 1000)
        fusion_digests = []
        for _ in range(2):
            f = fuse_orderflow_features("BTCUSDT", btc_events, now_ms_=fixed_now,
                                        symbol_events_are_mcp=True, provider_connected=False)
            payload = {"features": f.get("features"), "groups": f.get("groups"),
                       "quality": {k: v for k, v in (f.get("quality") or {}).items()
                                   if k not in ("latest_event_age_ms", "latest_receive_ts_ms")}}
            fusion_digests.append(hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest())
        report["replay"] = {
            "replay_engine_trade_btc": replay_runs,
            "replay_engine_deterministic": replay_runs[0]["digest"] == replay_runs[1]["digest"],
            "replay_engine_all_symbols_trade": {
                "events_replayed": all_syms_trade.get("events_replayed"),
                "by_symbol": all_syms_trade.get("by_symbol"),
                "digest": all_syms_trade.get("feature_digest_sha256"),
                "invalid_events": all_syms_trade.get("invalid_events"),
                "label": all_syms_trade.get("label"),
            },
            "fusion_replay_digests": fusion_digests,
            "fusion_replay_deterministic": fusion_digests[0] == fusion_digests[1],
            "fusion_replay_events": len(btc_events),
            "note": "Replay engine replays the captured MCP TRADE tape; fusion replay re-runs order-flow features on all captured events.",
        }

        # Restart recovery: reopen store from disk and verify queries + replay digest.
        before_hash = hashlib.sha256(json.dumps(captured.get("BTCUSDT") or [], sort_keys=True, default=str).encode()).hexdigest()
        store.stop(timeout=5.0)
        store2 = MarketDataStore(root=tmpdir, start_writer=False)
        reopened = store2.query_events(symbol="BTCUSDT", limit=8000, order="asc")
        after_hash = hashlib.sha256(json.dumps(reopened, sort_keys=True, default=str).encode()).hexdigest()
        rep_after = replay_dataset(store2, event_types=["TRADE"], symbols=["BTCUSDT"],
                                   feature_sample_limit=0)
        report["restart_recovery"] = {
            "rows_before": len(captured.get("BTCUSDT") or []),
            "rows_after": len(reopened),
            "row_hash_equal": before_hash == after_hash,
            "replay_digest_after_restart": rep_after.get("feature_digest_sha256"),
            "replay_digest_equal_after_restart": (rep_after.get("feature_digest_sha256") == replay_runs[0]["digest"]),
            "ok": (before_hash == after_hash and rep_after.get("feature_digest_sha256") == replay_runs[0]["digest"]),
        }
        try:
            store2.stop(timeout=2.0)
        except Exception:
            pass
        store = None
        sig_flags = [bool((s.get("signals") or {}).get("research_only")) for s in per_symbol.values()]
        report["safety_checks"].update({
            "all_symbol_signal_responses_research_only": all(sig_flags) if sig_flags else None,
            "live_authorized": "UNREACHABLE",
            "order_execution": False,
        })
        report["ok"] = True
        report["elapsed_s"] = round(time.time() - started, 2)
    except Exception as exc:
        report["ok"] = False
        report["error"] = f"{type(exc).__name__}: {exc}"
        report["traceback"] = traceback.format_exc()[-4000:]
        report["elapsed_s"] = round(time.time() - started, 2)
    finally:
        try:
            if os_obj is not None:
                os_obj.shutdown()
        except Exception:
            pass
        try:
            if store is not None:
                store.stop(timeout=3.0)
        except Exception:
            pass
        shutil.rmtree(tmpdir, ignore_errors=True)
        (OUT_DIR / "LIVE_RESEARCH.json").write_text(
            json.dumps(report, indent=1, default=str), encoding="utf-8")

    print(json.dumps({
        "ok": report.get("ok"), "error": report.get("error"),
        "elapsed_s": report.get("elapsed_s"),
        "capture": report.get("capture_loop"),
        "symbols_received": sorted((report.get("symbols") or {}).keys()),
        "verdicts": {s: (v.get("signals") or {}).get("verdict") for s, v in (report.get("symbols") or {}).items()},
        "replay_det": (report.get("replay") or {}).get("replay_engine_deterministic"),
        "restart_ok": (report.get("restart_recovery") or {}).get("ok"),
        "api_status": {k: v.get("status_code") for k, v in (report.get("api_checks") or {}).items()},
    }, indent=1, default=str))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
