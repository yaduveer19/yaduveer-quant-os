"""Phase 25 regression tests: UI polish, dark inputs, honest Challenge presets,
Market Terminal timeout/fallback, formatting helpers, and launcher bind-race guard.
"""
from __future__ import annotations

import importlib.util
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS_PATH = ROOT / "desktop" / "styles.css"
HTML_PATH = ROOT / "desktop" / "index.html"
JS_PATH = ROOT / "desktop" / "app.js"
LAUNCHER_PATH = ROOT / "desktop" / "launcher.py"


def _load_launcher():
    spec = importlib.util.spec_from_file_location("yq_desktop_launcher_p25", LAUNCHER_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_styles_dark_inputs_and_compact_banner():
    css = CSS_PATH.read_text(encoding="utf-8")
    assert 'input[type="password"]' in css
    assert "textarea" in css
    assert "#dash-kpis" in css
    assert ".ap-controls" in css
    assert "flex-wrap: nowrap" in css


def test_index_html_clean_icons_no_hardcoded_ws_and_honest_presets():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert "145.5k events" not in html
    assert "waiting for live stream" in html
    assert "ch-preset-1k-opt" in html
    assert "ch-avg-win" in html
    assert "ch-avg-loss" in html
    assert "ch-funding-bps" in html
    assert "ap-controls" in html
    assert "v1.0 · Phase 25" in html
    for emoji in ("🌍", "🤖", "🧠"):
        assert emoji not in html


def test_app_js_fixes_raw_json_timestamps_timeout_and_presets():
    js = JS_PATH.read_text(encoding="utf-8")
    assert "JSON.stringify(d.basis_bps" not in js
    assert "AbortController" in js
    assert "timeoutMs" in js
    assert "cached fallback" in js
    assert "fmtEpoch(" in js
    assert "fmtBasis(" in js
    assert '"145.5k"' not in js
    banner_block = js.split("function updatePhase16Banner(")[1].split("function renderGovernance(")[0]
    assert "ws_health" not in banner_block
    assert "_vs_" in js
    assert "1k_40x_opt" in js
    assert "avg_win_pct: 1.0, avg_loss_pct: 1.5" in js
    assert "avg_win_pct: 0.45, avg_loss_pct: 0.15" in js
    assert 'startBtn.disabled = Boolean(d.running)' in js
    assert 'stopBtn.disabled = !Boolean(d.running)' in js
    assert 'harness: ["LLM Trading Brain"' in js


def test_launcher_wait_health_checks_own_server_started():
    mod = _load_launcher()

    class _FakeServer:
        started = False

    alive = threading.Thread(target=lambda: None)
    # Thread already finished -> immediately False
    assert mod.wait_health("http://127.0.0.1:1", timeout=0.4, server=_FakeServer(), thread=alive) is False

    # Thread alive, server.started still False -> must NOT treat another listener as ours
    ev = threading.Event()
    waiter = threading.Thread(target=ev.wait, daemon=True)
    waiter.start()
    try:
        assert mod.wait_health("http://127.0.0.1:1", timeout=0.35, server=_FakeServer(), thread=waiter) is False
    finally:
        ev.set()
        waiter.join(timeout=1.0)


def test_challenge_realistic_preset_matches_analyzer_honest_ruin():
    from yq.quant_math.challenge_analyzer import analyze_challenge

    realistic = analyze_challenge(
        starting_inr=1000.0,
        usd_inr=90.0,
        target_capital_usd=1_000_000.0,
        num_trades=100,
        num_days=5.0,
        leverage=40.0,
        maintenance_margin_rate=0.0125,
        win_rate=0.75,
        risk_fraction_per_trade=1.0,
        avg_win_pct=1.0,
        avg_loss_pct=1.5,
        taker_fee_bps=4.5,
        maker_fee_bps=1.5,
        slippage_bps=5.0,
        funding_bps_per_8h=1.0,
        execution_mode="taker_taker",
        mc_runs=500,
        seed=42,
    )
    assert realistic["monte_carlo"]["p_hit_target"] == 0.0
    assert realistic["monte_carlo"]["p_ruin"] == 1.0
    assert realistic["verdict"] == "NEGATIVE_EXPECTANCY_HOSTILE"
