/* YADUVEER QUANT AI - desktop dashboard (vanilla JS, no external libraries). */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const isNum = (n) => n !== null && n !== undefined && n !== "" && Number.isFinite(Number(n));
const fmt = (n, d = 2) => (isNum(n) ? Number(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }) : "—");
const fmtPct = (n, d = 2) => (isNum(n) ? `${Number(n) > 0 ? "+" : ""}${fmt(n, d)}%` : "—");
const fmtUsd = (n, d = 2) => (isNum(n) ? `${Number(n) < 0 ? "-" : ""}$${fmt(Math.abs(Number(n)), d)}` : "—");
const fmtSignUsd = (n, d = 2) => (isNum(n) ? `${Number(n) > 0 ? "+" : Number(n) < 0 ? "-" : ""}$${fmt(Math.abs(Number(n)), d)}` : "—");
const fmtPrice = (n) => {
  if (!isNum(n)) return "—";
  const v = Number(n);
  const d = Math.abs(v) >= 1000 ? 2 : Math.abs(v) >= 10 ? 4 : Math.abs(v) >= 1 ? 5 : 7;
  return v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
};
const fmtCompact = (n) => {
  if (!isNum(n)) return "—";
  const v = Number(n);
  const a = Math.abs(v);
  if (a >= 1e12) return (v / 1e12).toFixed(2) + "T";
  if (a >= 1e9) return (v / 1e9).toFixed(2) + "B";
  if (a >= 1e6) return (v / 1e6).toFixed(2) + "M";
  if (a >= 1e3) return (v / 1e3).toFixed(2) + "K";
  return fmt(v, 2);
};
const timeStr = (ms) => (isNum(ms) ? new Date(Number(ms)).toLocaleTimeString([], { hour12: false }) : "—");
const dateTimeStr = (ms) => (isNum(ms) ? new Date(Number(ms)).toLocaleString([], { month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }) : "—");
const fmtEpoch = (ts) => {
  if (ts === null || ts === undefined || ts === "") return "—";
  if (typeof ts === "string" && !/^\d+(\.\d+)?$/.test(ts.trim())) {
    const parsed = Date.parse(ts);
    if (Number.isFinite(parsed)) ts = parsed;
    else return ts;
  }
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return "—";
  const ms = n < 1e12 ? n * 1000 : n;
  const ageSec = Math.max(0, Math.round((Date.now() - ms) / 1000));
  const ageStr = ageSec < 60 ? `${ageSec}s ago` : ageSec < 3600 ? `${Math.round(ageSec / 60)}m ago` : `${Math.round(ageSec / 3600)}h ago`;
  return `${timeStr(ms)} (${ageStr})`;
};
const fmtBasis = (b) => {
  if (!b || typeof b !== "object") return isNum(b) ? `${fmt(b, 2)} bps` : "—";
  const entries = Object.entries(b).filter(([, v]) => isNum(v));
  if (!entries.length) return "—";
  return entries.map(([k, v]) => {
    const lbl = k
      .replace(/binance/gi, "bin")
      .replace(/bybit/gi, "byb")
      .replace(/hyperliquid/gi, "hl")
      .replace(/delta_india/gi, "dlt")
      .replace(/_bps$/i, "")
      .replace(/_vs_/gi, "/")
      .replace(/_/g, " ");
    return `${lbl} ${Number(v) > 0 ? "+" : ""}${fmt(v, 2)} bps`;
  }).join(" · ");
};
const hexA = (hex, a) => {
  const h = hex.replace("#", "");
  const n = parseInt(h.length === 3 ? h.split("").map((c) => c + c).join("") : h, 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
};
const sideBadge = (side) => {
  const s = String(side || "NO_TRADE").toUpperCase();
  if (s === "BUY" || s === "LONG") return '<span class="badge green">BUY</span>';
  if (s === "SELL" || s === "SHORT") return '<span class="badge red">SELL</span>';
  return `<span class="badge gray">${esc(s.replace("_", " "))}</span>`;
};
const badgeKind = (text) => {
  const t = String(text || "").toUpperCase();
  if (["ACTIVE", "OK", "APPROVE", "APPROVED", "TARGET", "TARGETS", "BUY", "LONG", "HOOK_ONLY", "HEALTHY", "VALID", "LIVE_PUBLIC_STREAM", "CONNECTED"].includes(t)) return "green";
  if (["REJECT", "REJECTED", "INVALID", "STALE", "STOP", "SELL", "SHORT", "STOPPED", "HALT", "DISCONNECTED", "ERROR", "LOW_DISK", "NOT_CONFIGURED", "UNHEALTHY", "FAILED", "MISMATCH"].includes(t)) return "red";
  if (["DEGRADED", "PARTIAL", "PAPER_ONLY", "RECONNECTING"].includes(t)) return "amber";
  if (["FORMULAS_ONLY", "CODE_READY_UNREACHABLE", "NO_TRADE", "NOT_APPLICABLE_PAPER"].includes(t)) return "blue";
  if (["PLANNED", "OFFLINE", "DISABLED", "STREAM_OFF", "UNKNOWN", "NOT_RUN"].includes(t)) return "gray";
  return "cyan";
};
const badge = (text, kind) => `<span class="badge ${kind || badgeKind(text)}">${esc(String(text ?? "—").replace(/_/g, " "))}</span>`;
const chips = (items, kind) => (items && items.length ? `<div class="chips">${items.map((c) => `<span class="chip ${kind || ""}">${esc(c)}</span>`).join("")}</div>` : '<span class="muted">—</span>');

const VIEWS = {
  dashboard: ["Command Center", "Live public market scan · paper execution only"],
  terminal: ["Market Terminal", "Live public WebSocket stream (L2 + trades), features, agents and the risk verdict"],
  swarm: ["Agent Swarm", "35 agents · deterministic specialists + Signal Council"],
  lab: ["Backtest Lab", "Historical simulation with costs — not live results"],
  research: ["Quant Research", "Features, regime, MTF, 10 strategies, council evidence & readiness (live locked)"],
  paper: ["Paper Trading", "Simulated account · no exchange keys · no real orders"],
  risk: ["Risk Center", "Deterministic limits, veto log and kill switch"],
  arena: ["Challenge Arena", "INR 1,000 → USD 1,000,000 target: honest math and paper tracker"],
  reliability: ["Reliability Center", "Phase 5: connection, order-book, queue, storage, clock and event-loss health"],
  governance: ["Governance & Testnet", "Phase 16: validated strategies, testnet execution controls and safety gates"],
  world: ["World Data & Harness", "Phase 17: multi-exchange ccxt snapshots + Fear & Greed + BTC dominance"],
  autopilot: ["Auto-Pilot Harness", "Phase 18: autonomous trading harness loop with live SL/TP/trailing-stop"],
  harness: ["LLM Trading Brain", "Dual-Pass adversarial critic, provider hub, exchange/risk settings & clean-room tools"],
  data: ["Data & Settings", "WebSocket feed health, storage, sources, safety state and audit log"],
};

const S = {
  state: null,
  view: "dashboard",
  cached: null,
  cachedScan: null,
  challenge: null,
  backtest: null,
  terminalBusy: false,
  labBusy: false,
  stream: null,
  streamSymbol: null,
  reliability: null,
  leaderboards: null,
  validation365d: null,
  llmSettings: null,
  llmModels: {},
  exchangeSettings: null,
  timers: [],
};

let toastTimer = null;
function showToast(msg, kind = "") {
  const el = $("#toast");
  el.textContent = msg;
  el.className = `toast show ${kind}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = "toast"; }, 4200);
}

async function api(path, opts = {}) {
  const timeoutMs = Number(opts.timeoutMs || 25000);
  const fetchOpts = { ...opts };
  delete fetchOpts.timeoutMs;
  const ctrl = (typeof AbortController !== "undefined" && !fetchOpts.signal) ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
  let res;
  try {
    res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...fetchOpts,
      signal: fetchOpts.signal || (ctrl ? ctrl.signal : undefined),
      body: fetchOpts.body && typeof fetchOpts.body !== "string" ? JSON.stringify(fetchOpts.body) : fetchOpts.body,
    });
  } catch (err) {
    if (err && err.name === "AbortError") throw new Error(`Request timed out after ${Math.round(timeoutMs / 1000)}s`);
    throw err;
  } finally {
    if (timer) clearTimeout(timer);
  }
  let data = null;
  try { data = await res.json(); } catch (e) { data = null; }
  if (!res.ok) {
    const detail = data && (data.detail || data.error) ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return data;
}

/* ------------------------------------------------------------------ charts */
function setupCanvas(cv, h) {
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(280, cv.clientWidth || 760);
  cv.width = Math.round(w * dpr);
  cv.height = Math.round(h * dpr);
  cv.style.height = `${h}px`;
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  ctx.font = "11px Segoe UI, sans-serif";
  return { ctx, w, h };
}

function drawEquity(cv, points, { height = 220, color = "#22d3ee", baseline = null } = {}) {
  const { ctx, w, h } = setupCanvas(cv, height);
  ctx.fillStyle = "#08101c";
  ctx.fillRect(0, 0, w, h);
  if (!points || points.length < 2) {
    ctx.fillStyle = "#7d8aa3";
    ctx.font = "12.5px Segoe UI, sans-serif";
    ctx.fillText("Equity curve appears after a few scans / trades.", 16, h / 2);
    return;
  }
  const vals = points.map((p) => (typeof p === "number" ? p : Number(p.equity)));
  const pad = { l: 8, r: 72, t: 14, b: 20 };
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (baseline !== null && baseline > 0) { lo = Math.min(lo, baseline); hi = Math.max(hi, baseline); }
  const span = hi - lo || Math.max(1e-9, Math.abs(hi) * 0.01);
  lo -= span * 0.08; hi += span * 0.08;
  const X = (i) => pad.l + (i / (points.length - 1)) * (w - pad.l - pad.r);
  const Y = (v) => pad.t + (1 - (v - lo) / (hi - lo)) * (h - pad.t - pad.b);
  ctx.strokeStyle = "#152238";
  ctx.lineWidth = 1;
  ctx.fillStyle = "#7d8aa3";
  ctx.textAlign = "left";
  for (let g = 0; g <= 4; g++) {
    const v = lo + ((hi - lo) * g) / 4;
    const y = Y(v);
    ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(w - pad.r, y); ctx.stroke();
    ctx.fillText(fmt(v, Math.abs(v) >= 1000 ? 0 : 2), w - pad.r + 6, y + 4);
  }
  if (baseline !== null && baseline > 0) {
    ctx.strokeStyle = "rgba(130,148,173,0.5)";
    ctx.setLineDash([4, 4]);
    ctx.beginPath(); ctx.moveTo(pad.l, Y(baseline)); ctx.lineTo(w - pad.r, Y(baseline)); ctx.stroke();
    ctx.setLineDash([]);
  }
  const grad = ctx.createLinearGradient(0, pad.t, 0, h - pad.b);
  grad.addColorStop(0, hexA(color, 0.28));
  grad.addColorStop(1, hexA(color, 0.0));
  ctx.beginPath();
  vals.forEach((v, i) => { if (i === 0) ctx.moveTo(X(i), Y(v)); else ctx.lineTo(X(i), Y(v)); });
  ctx.lineTo(X(vals.length - 1), h - pad.b);
  ctx.lineTo(X(0), h - pad.b);
  ctx.closePath();
  ctx.fillStyle = grad;
  ctx.fill();
  ctx.beginPath();
  vals.forEach((v, i) => { if (i === 0) ctx.moveTo(X(i), Y(v)); else ctx.lineTo(X(i), Y(v)); });
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.8;
  ctx.stroke();
  const last = vals[vals.length - 1];
  ctx.fillStyle = color;
  ctx.beginPath(); ctx.arc(X(vals.length - 1), Y(last), 3.2, 0, Math.PI * 2); ctx.fill();
}

function drawCandles(cv, candles, { height = 380, showBars = 200 } = {}) {
  const { ctx, w, h } = setupCanvas(cv, height);
  ctx.fillStyle = "#08101c";
  ctx.fillRect(0, 0, w, h);
  const data = (candles || []).slice(-showBars);
  if (data.length < 2) {
    ctx.fillStyle = "#7d8aa3";
    ctx.font = "12.5px Segoe UI, sans-serif";
    ctx.fillText("No candles loaded.", 16, h / 2);
    return;
  }
  const pad = { l: 8, r: 74, t: 12, b: 20 };
  const plotW = w - pad.l - pad.r;
  const plotH = h - pad.t - pad.b;
  const priceH = plotH * 0.78;
  const volTop = pad.t + priceH + 8;
  const volH = plotH - priceH - 8;
  let lo = Math.min(...data.map((c) => c.low));
  let hi = Math.max(...data.map((c) => c.high));
  const span = hi - lo || Math.max(1e-9, hi * 0.01);
  lo -= span * 0.06; hi += span * 0.06;
  const Y = (v) => pad.t + (1 - (v - lo) / (hi - lo)) * priceH;
  ctx.strokeStyle = "#152238";
  ctx.lineWidth = 1;
  ctx.fillStyle = "#7d8aa3";
  ctx.textAlign = "left";
  for (let g = 0; g <= 4; g++) {
    const v = lo + ((hi - lo) * g) / 4;
    const y = Y(v);
    ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(w - pad.r, y); ctx.stroke();
    ctx.fillText(fmtPrice(v), w - pad.r + 6, y + 4);
  }
  const step = plotW / data.length;
  const cw = Math.max(1.2, step * 0.64);
  const maxVol = Math.max(...data.map((c) => c.volume || 0), 1e-9);
  const green = "#16c784", red = "#f05252";
  data.forEach((c, i) => {
    const cx = pad.l + step * (i + 0.5);
    const up = c.close >= c.open;
    const col = up ? green : red;
    ctx.strokeStyle = col;
    ctx.beginPath(); ctx.moveTo(cx, Y(c.high)); ctx.lineTo(cx, Y(c.low)); ctx.stroke();
    const yo = Y(c.open), yc = Y(c.close);
    const top = Math.min(yo, yc);
    const bh = Math.max(1, Math.abs(yc - yo));
    ctx.fillStyle = col;
    ctx.fillRect(cx - cw / 2, top, cw, bh);
    const vh = Math.max(0.5, ((c.volume || 0) / maxVol) * volH * 0.92);
    ctx.fillStyle = hexA(col, 0.45);
    ctx.fillRect(cx - cw / 2, volTop + (volH - vh), cw, vh);
  });
  const last = data[data.length - 1];
  const lastY = Y(last.close);
  ctx.strokeStyle = hexA(last.close >= last.open ? green : red, 0.8);
  ctx.setLineDash([3, 3]);
  ctx.beginPath(); ctx.moveTo(pad.l, lastY); ctx.lineTo(w - pad.r, lastY); ctx.stroke();
  ctx.setLineDash([]);
  const tagText = fmtPrice(last.close);
  const tagW = ctx.measureText(tagText).width + 12;
  ctx.fillStyle = last.close >= last.open ? green : red;
  ctx.fillRect(w - pad.r + 2, lastY - 9, Math.min(tagW, pad.r - 4), 18);
  ctx.fillStyle = "#041018";
  ctx.font = "bold 10.5px Segoe UI, sans-serif";
  ctx.fillText(tagText, w - pad.r + 8, lastY + 3.5);
  ctx.font = "11px Segoe UI, sans-serif";
  ctx.fillStyle = "#7d8aa3";
  const labelIdx = [0, Math.floor(data.length / 2), data.length - 1];
  labelIdx.forEach((idx, k) => {
    const c = data[idx];
    const t = new Date(c.open_time);
    const s = showBars >= 200 && c.open_time ? `${t.toLocaleDateString([], { month: "short", day: "2-digit" })} ${t.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false })}` : t.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
    ctx.textAlign = k === 0 ? "left" : k === 2 ? "right" : "center";
    const x = k === 0 ? pad.l : k === 2 ? w - pad.r : pad.l + plotW / 2;
    ctx.fillText(s, x, h - 5);
  });
  ctx.textAlign = "left";
}

/* ------------------------------------------------------------------ chrome */
function updateChrome() {
  const st = S.state;
  if (!st) return;
  $("#side-version").textContent = `v1.0 · Phase 25 (core ${st.app.version})`;
  const pill = $("#scan-pill");
  const sc = st.scan;
  const status = sc.running ? "scanning…" : sc.last_ts_ms ? `scan #${sc.count} · ${timeStr(sc.last_ts_ms)}` : "scan: waiting";
  pill.textContent = status;
  pill.style.borderColor = sc.errors && sc.errors.length ? "rgba(245,165,36,0.5)" : "";
  const killBtn = $("#btn-kill");
  const killOn = st.account && st.account.kill_switch;
  killBtn.textContent = killOn ? "Kill switch ACTIVE" : "Kill switch";
  killBtn.className = killOn ? "btn danger" : "btn";
  const [title, sub] = VIEWS[S.view] || VIEWS.dashboard;
  $("#view-title").textContent = title;
  $("#view-sub").textContent = sub;
  updatePhase16Banner(S.governance);
}

function populateSymbols() {
  const st = S.state;
  if (!st) return;
  const list = st.watchlist && st.watchlist.length ? st.watchlist : ["BTCUSDT"];
  ["#term-symbol", "#swarm-symbol", "#lab-symbol", "#res-symbol"].forEach((sel) => {
    const el = $(sel);
    if (!el) return;
    const cur = el.value;
    el.innerHTML = list.map((s) => `<option value="${esc(s)}">${esc(s)}</option>`).join("");
    if (cur && list.includes(cur)) el.value = cur;
  });
}

function kpi(label, value, sub = "", cls = "") {
  return `<div class="kpi ${cls}"><div class="k">${esc(label)}</div><div class="v">${value}</div>${sub ? `<div class="s">${sub}</div>` : ""}</div>`;
}

function table(headers, rows, emptyText = "No rows yet.") {
  if (!rows || !rows.length) return `<div class="empty">${esc(emptyText)}</div>`;
  const head = headers.map((h) => `<th class="${h.num ? "num" : ""}">${esc(h.label ?? h)}</th>`).join("");
  const body = rows.map((r) => `<tr>${r.map((cell, i) => `<td class="${headers[i] && headers[i].num ? "num" : ""}">${cell}</td>`).join("")}</tr>`).join("");
  return `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}

/* ------------------------------------------------------------------ dashboard */
function renderDashboard() {
  const st = S.state;
  if (!st) return;
  const a = st.account;
  const eq = (st.equity_curve || []).map((p) => ({ ts: p.ts_ms, equity: p.equity }));
  const autoLabel = st.auto_trade_paper ? '<span class="badge green">ON</span>' : '<span class="badge gray">OFF</span>';
  $("#dash-kpis").innerHTML = [
    kpi("Paper Equity", fmtUsd(a.equity, 2), `start ${fmtUsd(a.starting_equity, 2)} · ${fmtPct(a.total_return_pct)}`, a.equity >= a.starting_equity ? "accent" : "bad"),
    kpi("Win Rate", a.win_rate === null ? "—" : `${fmt(a.win_rate * 100, 1)}%`, `${a.wins}W / ${a.losses}L closed`),
    kpi("Open Positions", String(a.open_positions), `${a.open_symbols.join(", ") || "none"}`, a.open_positions ? "warn" : ""),
    kpi("Max Drawdown", `${fmt(a.drawdown_pct, 2)}%`, `peak ${fmtUsd(a.peak_equity, 2)}`, a.drawdown_pct > 5 ? "bad" : ""),
    kpi("Scans", String(st.scan.count), st.scan.last_ts_ms ? `last ${timeStr(st.scan.last_ts_ms)} · ${fmt(st.scan.last_duration_ms, 0)} ms` : "waiting"),
    kpi("Auto Paper Trade", autoLabel, "approved signals only"),
    kpi("Kill Switch", a.kill_switch ? '<span class="badge red">ACTIVE</span>' : '<span class="badge green">OFF</span>', a.cooldown_active ? "loss-streak cooldown" : "no cooldown", a.kill_switch ? "bad" : ""),
    kpi("Live Trading", '<span class="badge red">LOCKED</span>', "no keys, no orders"),
  ].join("");
  $("#dash-scan-info").textContent = st.scan.errors && st.scan.errors.length ? `${st.scan.errors.length} data warning(s)` : `every ${st.scan.interval_sec}s · ${st.scan.scan_interval} bars`;
  const rows = (st.summary || []).map((m) => [
    `<strong>${esc(m.symbol)}</strong><div class="muted" style="font-size:11px">${esc(m.regime || "—")} · DQ ${esc(m.dq_status || "—")}</div>`,
    `<span class="mono">${fmtPrice(m.price)}</span>`,
    `<span class="${(m.change_pct || 0) >= 0 ? "pos" : "neg"}">${fmtPct(m.change_pct, 2)}</span>`,
    fmt(m.rsi, 1),
    fmt(m.funding_apr_pct, 2) + "%",
    fmtPct(m.oi_change_pct, 2),
    `${sideBadge(m.side)} <span class="mono">${fmt((m.confidence || 0) * 100, 0)}%</span>`,
    `${badge(m.risk_action, m.risk_action === "APPROVE" ? "green" : m.risk_action === "NO_TRADE" ? "gray" : "red")}
      <div class="muted" style="font-size:10.5px;white-space:normal;max-width:170px">${esc((m.risk_rejects || []).slice(0, 2).join(", "))}</div>`,
  ]);
  $("#dash-markets").innerHTML = table(
    ["Symbol", { label: "Price", num: true }, { label: "24h", num: true }, { label: "RSI", num: true }, { label: "Funding APR", num: true }, { label: "OI chg", num: true }, "Council", "Risk"],
    rows,
    st.scan.count ? "No scan data yet." : "First scan is running. Results appear in a few seconds."
  );
  $("#dash-pos-count").textContent = `${(st.positions || []).length} open`;
  const posRows = (st.positions || []).map((p) => [
    `<strong>${esc(p.symbol)}</strong>`,
    sideBadge(p.side),
    fmt(p.qty, 5),
    `<span class="mono">${fmtPrice(p.entry)}</span>`,
    `<span class="mono">${fmtPrice(p.mark)}</span>`,
    `<span class="mono">${fmtPrice(p.stop)} / ${fmtPrice(p.target)}</span>`,
    `<span class="${p.unrealized_pnl >= 0 ? "pos" : "neg"}">${fmtSignUsd(p.unrealized_pnl, 3)}</span>`,
    `<span class="${p.unrealized_pct >= 0 ? "pos" : "neg"}">${fmtPct(p.unrealized_pct, 2)}</span>`,
  ]);
  $("#dash-positions").innerHTML = table(["Symbol", "Side", { label: "Qty", num: true }, { label: "Entry", num: true }, { label: "Mark", num: true }, { label: "Stop / Target", num: true }, { label: "uPnL", num: true }, { label: "uPnL %", num: true }], posRows, "No open paper positions.");
  const trRows = (st.trades || []).slice(0, 6).map((t) => [
    dateTimeStr(t.closed_at_ms), `<strong>${esc(t.symbol)}</strong>`, sideBadge(t.side),
    `<span class="mono">${fmtPrice(t.entry)} → ${fmtPrice(t.exit)}</span>`,
    `<span class="${t.pnl >= 0 ? "pos" : "neg"}">${fmtSignUsd(t.pnl, 3)}</span>`,
    `<span class="${t.r_multiple >= 0 ? "pos" : "neg"}">${fmt(t.r_multiple, 2)}R</span>`,
    badge(t.exit_reason),
  ]);
  $("#dash-trades").innerHTML = table(["Closed", "Symbol", "Side", { label: "Entry → Exit", num: true }, { label: "PnL", num: true }, { label: "R", num: true }, "Exit"], trRows, "No closed paper trades yet.");
  drawEquity($("#dash-equity"), eq, { height: 220, baseline: a.starting_equity });
  const sources = st.data_sources || [];
  $("#dash-sources").innerHTML = sources.length
    ? sources.map((s) => `<span class="chip ${s.ok ? "green" : "red"}" title="${esc(s.last_error || "")}">${esc(s.source.replace(/_/g, " "))} · ${s.ok ? fmt(s.latency_ms, 0) + " ms" : "fail"}</span>`).join("")
    : '<span class="muted">No requests yet.</span>';
  const vRows = (st.recent_verdicts || []).slice(0, 8).map((v) => [
    timeStr(v.ts_ms), `<strong>${esc(v.symbol)}</strong>`, sideBadge(v.side),
    `<span class="mono">${fmt((v.confidence || 0) * 100, 0)}%</span>`,
    badge(v.action, v.action === "APPROVE" ? "green" : v.action === "NO_TRADE" ? "gray" : "red"),
    `<span class="muted" style="font-size:11px">${esc((v.action === "APPROVE" ? v.council_codes : v.rejects || []).slice(0, 2).join(", "))}</span>`,
  ]);
  $("#dash-verdicts").innerHTML = table(["Time", "Symbol", "Side", { label: "Conf", num: true }, "Risk", "Codes"], vRows, "No verdicts yet.");
}

/* ------------------------------------------------------------------ terminal */
function renderBook(book) {
  if (!book || !book.bids || !book.bids.length || !book.asks || !book.asks.length) {
    return '<div class="empty">Order book not available.</div>';
  }
  const asks = book.asks.slice().reverse();
  const bids = book.bids;
  const maxQ = Math.max(...asks.map((x) => x[1]), ...bids.map((x) => x[1]), 1e-9);
  const row = (lvl, side) => {
    const w = Math.max(2, Math.min(100, (lvl[1] / maxQ) * 100));
    return `<div class="book-row ${side}"><div class="bar" style="width:${w}%"></div><span class="p">${fmtPrice(lvl[0])}</span><span>${fmt(lvl[1], 4)}</span></div>`;
  };
  const bestBid = bids[0][0], bestAsk = book.asks[0][0];
  const mid = (bestBid + bestAsk) / 2;
  const spBps = ((bestAsk - bestBid) / mid) * 10000;
  return asks.map((l) => row(l, "ask")).join("") +
    `<div class="book-mid">${fmtPrice(mid)} <small>spread ${fmt(spBps, 2)} bps</small></div>` +
    bids.map((l) => row(l, "bid")).join("");
}

/* ------------------------------------------------------------------ live stream panel */
function renderStreamPanel(ss, st, err) {
  const mode = $("#term-stream-mode");
  const warn = $("#term-stream-warn");
  const box = $("#term-stream");
  const bookHint = $("#term-book-hint");
  if (!mode || !warn || !box) return;
  if (err) {
    mode.innerHTML = badge("STREAM ERROR", "red");
    warn.innerHTML = `<div class="banner red"><strong>Stream status unavailable:</strong> ${esc(err)}. The Order Book card shows REST snapshot data only.</div>`;
    box.innerHTML = "";
    return;
  }
  const s = st || {};
  const snap = ss || {};
  const running = !!s.running;
  const feed = snap.feed_status || "UNKNOWN";
  const reasons = (snap.reasons || []).join(", ");
  mode.innerHTML = `${badge(s.data_mode === "LIVE_PUBLIC_STREAM" ? "LIVE PUBLIC STREAM" : "OFFLINE", s.data_mode === "LIVE_PUBLIC_STREAM" ? "green" : "gray")} ${badge(feed, badgeKind(feed))}`;
  if (!running) {
    warn.innerHTML = `<div class="banner"><strong>STREAM OFF — REST snapshot fallback.</strong> The WebSocket runtime is not running, so no live book or flow is shown here. Other cards on this screen use REST snapshot data (not streaming).${s.note ? ` ${esc(s.note)}` : ""}</div>`;
    box.innerHTML = '<div class="empty">Streaming runtime is off. REST snapshot fallback is active — this is not live streaming.</div>';
    if (bookHint) bookHint.textContent = "REST top 12 (not streaming)";
    return;
  }
  if (snap.mode === "OFFLINE" || !snap.symbol) {
    warn.innerHTML = `<div class="banner"><strong>STREAM OFFLINE.</strong> No live stream data for this symbol.</div>`;
    box.innerHTML = '<div class="empty">No live stream data for this symbol.</div>';
    if (bookHint) bookHint.textContent = "REST top 12 (not streaming)";
    return;
  }
  if (feed !== "HEALTHY") {
    warn.innerHTML = `<div class="banner red"><strong>FEED ${esc(feed)} — streaming data is not trusted.</strong> ${reasons ? `Reasons: ${esc(reasons)}. ` : ""}The Signal Council and Risk Engine are blocked for this symbol until the feed is HEALTHY (fail-closed).</div>`;
  } else {
    warn.innerHTML = '<div class="banner cyan"><strong>Live public WebSocket stream · HEALTHY.</strong> Official Binance USD-M Futures public streams: aggregated L2 depth@100ms + aggTrade + markPrice@1s + bookTicker. Aggregated L2 only — not L3 order-by-order data. Paper/research only; no orders.</div>';
  }
  const b = snap.book || {};
  const f = snap.features || {};
  const fl = snap.flow || {};
  const storage = snap.storage || {};
  const bookStatus = snap.book_status || {};
  const dropped = isNum(snap.dropped_events) ? snap.dropped_events : (isNum(s.dropped_events) ? s.dropped_events : 0);
  const feat = (k, v, sub = "") => `<div class="feat"><div class="k">${esc(k)}</div><div class="v">${v}</div>${sub ? `<div class="s">${esc(sub)}</div>` : ""}</div>`;
  box.innerHTML = `
    <div class="stream-grid">
      <div>
        <div class="feature-grid" style="margin-bottom:10px">
          ${feat("Feed status", badge(feed, badgeKind(feed)), `book ${bookStatus.status || "—"} · ${bookStatus.reason || "—"}`)}
          ${feat("Best bid", fmtPrice(snap.best_bid), isNum(snap.best_bid_qty) ? `qty ${fmt(snap.best_bid_qty, 4)}` : "")}
          ${feat("Best ask", fmtPrice(snap.best_ask), isNum(snap.best_ask_qty) ? `qty ${fmt(snap.best_ask_qty, 4)}` : "")}
          ${feat("Spread", isNum(snap.spread_bps) ? fmt(snap.spread_bps, 2) + " bps" : "—", isNum(snap.spread) ? fmtPrice(snap.spread) : "")}
          ${feat("Mid-price", fmtPrice(snap.mid))}
          ${feat("Microprice", fmtPrice(snap.microprice), isNum(snap.microprice_dev_bps) ? `dev ${fmt(snap.microprice_dev_bps, 2)} bps` : "")}
          ${feat("Book imbalance OBI(5)", isNum(snap.obi_5) ? fmt(snap.obi_5, 3) : "—", `OBI(20) ${isNum(snap.obi_20) ? fmt(snap.obi_20, 3) : "—"}`)}
          ${feat("Weighted imbalance 20", isNum(snap.weighted_imbalance_20) ? fmt(snap.weighted_imbalance_20, 3) : "—", "depth-weighted, top 20")}
          ${feat("Buy volume (60s)", fmt(snap.buy_volume, 4), `sell ${fmt(snap.sell_volume, 4)}`)}
          ${feat("Trade delta (60s)", `<span class="${(snap.trade_delta || 0) >= 0 ? "pos" : "neg"}">${fmt(snap.trade_delta, 4)}</span>`, "aggTrade-derived, separate from OFI")}
          ${feat("CVD (session)", fmt(fl.cvd, 4), "cumulative trade delta")}
          ${feat("Trade count (60s)", fmt(snap.trade_count, 0), `intensity ${fmt(snap.trade_intensity_per_sec, 2)}/s`)}
          ${feat("OFI last / 20 steps", isNum(f.ofi_last) ? fmt(f.ofi_last, 3) : "—", `steps ${fmt(f.ofi_steps_20, 3)} · cum ${fmt(f.ofi_cumulative, 2)}`)}
          ${feat("Book update rate", isNum(snap.update_rate_per_sec) ? fmt(snap.update_rate_per_sec, 1) + "/s" : "—", `last update id ${snap.last_update_id ?? "—"}`)}
          ${feat("Book sync", badge(bookStatus.status || "—", bookStatus.status === "VALID" ? "green" : "red"), `levels ${snap.levels_bid ?? "—"} bid / ${snap.levels_ask ?? "—"} ask`)}
          ${feat("Feed freshness", isNum(snap.feed_age_ms) ? fmt(snap.feed_age_ms, 0) + " ms" : "—", `last event ${timeStr(snap.last_event_ts_ms)}`)}
          ${feat("Dropped events", String(dropped), `sequence gaps ${snap.sequence_gaps ?? 0} · resyncs ${snap.book_resyncs ?? 0}`)}
          ${feat("Storage", badge(storage.status || "—", badgeKind(storage.status)), isNum(storage.events_written) ? `${storage.events_written} events saved` : "Parquet + DuckDB")}
        </div>
        <div class="hint">Calc version ${esc((f.provenance || {}).calc_version || "—")} · last event ${timeStr(snap.last_event_ts_ms)} · received ${timeStr(snap.last_receive_ts_ms)} · source ${esc(snap.source || "ws_native")} (${esc(snap.venue || "BINANCE")} ${esc(snap.market_type || "PERP_USDT")}) · data ${esc(snap.data_level || "L2_AGGREGATED+DEPTH_AND_AGGTRADE")}</div>
      </div>
      <div>
        <div class="hint" style="margin-bottom:6px">Live L2 depth · aggregated, not L3</div>
        <div id="term-stream-dom" class="book">${b.valid ? renderBook(b) : '<div class="empty">Book not synchronized — no trusted depth.</div>'}</div>
      </div>
    </div>
    <div class="card-h" style="margin-top:12px"><h2>Recent Trades · aggTrade</h2><span class="hint">buyer-maker flag → aggressor side · aggregated fills, not full order history</span></div>
    <div class="table-wrap small trades-list">${table(["Time", "Side", "Price", { label: "Qty", num: true }, { label: "Delta", num: true }], (snap.recent_trades || []).map((t) => [
      timeStr(t.exchange_ts_ms),
      sideBadge(t.aggressor === "BUY" ? "BUY" : t.aggressor === "SELL" ? "SELL" : "—"),
      `<span class="mono">${fmtPrice(t.px)}</span>`,
      fmt(t.qty, 4),
      `<span class="${t.delta > 0 ? "pos" : "neg"}">${fmt(t.delta, 4)}</span>`,
    ]), "No trades received yet.")}</div>`;
  if (bookHint) bookHint.textContent = bookStatus.status === "VALID" ? "WebSocket L2 · top 12 (aggregated)" : "REST top 12 — stream book not valid";
}

async function loadStream() {
  if (S.view !== "terminal") return;
  const sym = $("#term-symbol").value || "BTCUSDT";
  try {
    const [st, ss] = await Promise.all([api("/api/stream/status"), api(`/api/stream/symbol?symbol=${encodeURIComponent(sym)}`)]);
    S.stream = st;
    S.streamSymbol = ss;
    renderStreamPanel(ss, st);
  } catch (e) {
    renderStreamPanel(null, null, e.message);
  }
}

function renderTerminal(a) {
  const f = a.features || {};
  const dec = a.decision || {};
  const risk = a.risk || {};
  const book = f.book || {};
  const d = f.derivatives || {};
  const cross = f.cross || {};
  const prof = f.profile || {};
  const dq = f.dq || {};
  const ticker = a.ticker || {};
  const head = $("#term-head");
  if (!f.ok) {
    head.innerHTML = `<span class="sym">${esc(a.symbol)}</span>${badge("NO FEATURE DATA", "red")}<span class="muted">${esc(a.error || dq.flags ? (a.error || (dq.flags || []).join(", ")) : "Waiting for enough candles from the exchange.")}</span>`;
  } else {
    head.innerHTML = `
      <span class="sym">${esc(a.symbol)} <span class="muted" style="font-size:12px;font-weight:500">BINANCE PERP · ${esc(a.interval)}</span></span>
      <span class="px">${fmtPrice(f.price)}</span>
      <span class="${(ticker.change_pct || 0) >= 0 ? "pos" : "neg"}" style="font-weight:700">${fmtPct(ticker.change_pct, 2)} <span class="muted" style="font-weight:400">24h</span></span>
      ${badge(dec.regime || f.regime_label || "UNKNOWN", "cyan")}
      ${badge("DQ " + (dq.status || "?"), dq.status === "OK" ? "green" : dq.status === "DEGRADED" ? "amber" : "red")}
      ${f.stream ? badge("FEED " + (f.stream.feed_status || "?"), badgeKind(f.stream.feed_status)) : badge("REST SNAPSHOT · NOT STREAMING", "gray")}
      <span class="muted">mark ${fmtPrice(d.mark)} · funding ${fmt(d.funding_apr_pct, 2)}% APR · ${f.dq && f.dq.source === "ws_native" ? "stream feed age" : "REST book age"} ${dq.age_ms === null || dq.age_ms === undefined ? "—" : fmt(dq.age_ms, 0) + " ms"}</span>`;
  }
  drawCandles($("#term-chart"), a.candles || [], { height: 380, showBars: parseInt($("#term-bars").value, 10) || 200 });
  $("#term-book").innerHTML = renderBook(a.book_view);
  const bookHintEl = $("#term-book-hint");
  if (bookHintEl) bookHintEl.textContent = (a.book_view && a.book_view.source === "ws_native_l2") ? "WebSocket L2 · top 12 (aggregated)" : "REST top 12 (not streaming)";
  const feat = (k, v, s = "") => `<div class="feat"><div class="k">${esc(k)}</div><div class="v">${v}</div>${s ? `<div class="s">${esc(s)}</div>` : ""}</div>`;
  $("#term-features").innerHTML = [
    feat("Spread", isNum(book.spread_bps) ? fmt(book.spread_bps, 2) + " bps" : "—", `max ${fmt((S.state && S.state.config_public.risk.max_spread_bps), 1)} bps`),
    feat("Microprice dev", isNum(book.micro_dev_bps) ? fmt(book.micro_dev_bps, 2) + " bps" : "—", "microprice − mid"),
    feat("OBI top 5", isNum(book.obi5) ? fmt(book.obi5, 3) : "—", "bid vs ask depth"),
    feat("CVD slope", isNum(f.cvd_slope) ? fmt(f.cvd_slope, 3) : "—", `delta ${fmt(f.delta_12, 2)} (12 bars)`),
    feat("VWAP dev", isNum(f.vwap_dev_bps) ? fmt(f.vwap_dev_bps, 2) + " bps" : "—", `VWAP ${fmtPrice(f.vwap)}`),
    feat("RSI (14)", fmt(f.rsi, 1), `z-score ${fmt(f.zscore20, 2)}`),
    feat("ATR", fmt(f.atr_pct, 2) + "%", `${fmtPrice(f.atr)} · stop ${fmt((S.state && S.state.config_public.risk.stop_atr_mult), 1)}×ATR`),
    feat("RV ratio", fmt(f.rv_ratio, 2), `short ${fmt(f.rv_short, 4)} / long ${fmt(f.rv_long, 4)}`),
    feat("Trend", esc(f.trend || "—"), `strength ${fmt(f.trend_strength, 2)} · ROC10 ${fmtPct(f.roc10, 2)}`),
    feat("Funding", isNum(d.funding_apr_pct) ? fmt(d.funding_apr_pct, 2) + "% APR" : "—", `rate ${isNum(d.funding_rate) ? fmt(d.funding_rate, 5) : "—"}`),
    feat("Open interest", fmtCompact(d.oi), `Δ ${fmtPct(d.oi_change_pct, 2)} · L/S ${fmt(d.long_short_ratio, 2)}`),
    feat("Basis", isNum(cross.spot_perp_basis_bps) ? fmt(cross.spot_perp_basis_bps, 2) + " bps" : "—", `Bybit diff ${fmt(cross.bybit_diff_bps, 2)} bps`),
    feat("Volume z", fmt(f.volume_z, 2), feats_label(f)),
    feat("Value area", prof.poc ? fmtPrice(prof.poc) : "—", prof.poc ? `VAH ${fmtPrice(prof.vah)} · VAL ${fmtPrice(prof.val)}` : "profile unavailable"),
    ...(f.stream_flow ? [
      feat("Stream delta 60s", isNum(f.stream_flow.delta_60s) ? fmt(f.stream_flow.delta_60s, 4) : "—", `trades ${fmt(f.stream_flow.trade_count_60s, 0)} · aggTrade`),
      feat("CVD (stream)", isNum(f.stream_flow.cvd) ? fmt(f.stream_flow.cvd, 4) : "—", `buy ${fmt(f.stream_flow.buy_volume_60s, 4)} / sell ${fmt(f.stream_flow.sell_volume_60s, 4)}`),
    ] : []),
  ].join("");

  const decHtml = dec.side === "NO_TRADE"
    ? `<div class="verdict-head">${sideBadge("NO_TRADE")}<span class="verdict-big">NO TRADE</span><span class="muted">confidence ${fmt((dec.confidence || 0) * 100, 1)}%</span></div>
       <div class="muted" style="margin-bottom:8px">The council abstained. Reason codes:</div>${chips(dec.rationale_codes, "amber")}
       <div class="kv" style="margin-top:10px"><span class="k">Regime</span><span>${esc(dec.regime || "—")}</span><span class="k">Active weight</span><span>${fmt(dec.score, 3)} net · ${dec.supporters || 0} supporting / ${dec.opponents || 0} opposing</span></div>`
    : `<div class="verdict-head">${sideBadge(dec.side)}<span class="verdict-big">${esc(dec.action || dec.side)}</span><span class="muted">confidence ${fmt((dec.confidence || 0) * 100, 1)}% (uncalibrated)</span>${badge(dec.regime || "—", "cyan")}</div>
       <div class="feature-grid" style="margin-bottom:10px">
         ${feat("Entry", fmtPrice(dec.entry))}${feat("Stop", fmtPrice(dec.stop))}${feat("Target", fmtPrice(dec.target))}${feat("Gross RR", fmt(dec.rr_gross, 2))}
       </div>
       <div class="kv">
         <span class="k">Net weighted score</span><span>${fmt(dec.score, 3)} (support ${fmt(dec.support_weighted, 3)} vs oppose ${fmt(dec.oppose_weighted, 3)})</span>
         <span class="k">Support / oppose</span><span>${dec.supporters || 0} agents supporting · ${dec.opponents || 0} opposing</span>
         <span class="k">Rationale</span><span>${chips(dec.rationale_codes, "green")}</span>
       </div>`;
  $("#term-decision").innerHTML = decHtml;

  const rOk = risk.approved === true;
  const riskHtml = `
    <div class="verdict-head">${badge(risk.action || "REJECT", rOk ? "green" : (risk.action === "NO_TRADE" ? "gray" : "red"))}
      <span class="verdict-big">${rOk ? "APPROVED" : esc((risk.action || "REJECT").replace("_", " "))}</span>
      ${rOk ? `<span class="muted">binding: ${esc(risk.binding_constraint || "—")}</span>` : ""}
    </div>
    ${(risk.rejects && risk.rejects.length) ? `<div class="muted" style="margin-bottom:6px">Rejection / veto codes:</div>${chips(risk.rejects, "red")}` : ""}
    ${(risk.rationale_codes && risk.rationale_codes.length) ? `<div style="margin-bottom:8px">${chips(risk.rationale_codes, "green")}</div>` : ""}
    <div class="kv">
      <span class="k">Order size (paper)</span><span>${fmt(risk.qty, 6)} units · notional ${fmtUsd(risk.notional_usd, 2)}</span>
      <span class="k">Risk budget</span><span>${fmtUsd(risk.risk_amount_usd, 4)} (${fmt(risk.risk_pct_equity, 3)}% of equity incl. costs)</span>
      <span class="k">Est. stop loss</span><span>${fmtUsd(risk.estimated_stop_loss_usd, 4)}</span>
      <span class="k">Leverage used</span><span>${fmt(risk.leverage_used, 2)}x (paper cap ${fmt((S.state && S.state.config_public.risk.max_leverage), 1)}x)</span>
      <span class="k">RR after costs</span><span>${fmt(risk.rr_net, 3)} (min ${fmt((S.state && S.state.config_public.risk.min_rr), 2)})</span>
      <span class="k">EV in R</span><span>${fmt(risk.ev_r, 3)} — screening only, confidence is not calibrated</span>
    </div>
    ${(risk.notes && risk.notes.length) ? `<div class="hint" style="margin-top:8px">${esc(risk.notes.join(" "))}</div>` : ""}`;
  $("#term-risk").innerHTML = riskHtml;

  const votes = (a.proposals || []).map((p) => [
    `${sideBadge(p.signal === "ABSTAIN" ? "ABSTAIN" : p.signal)}`,
    `<strong>${esc(p.agent.replace(/_/g, " "))}</strong><div class="muted" style="font-size:10.5px">weight ${fmt((dec.weights || {})[p.agent], 2)}</div>`,
    `<span class="${p.score > 0 ? "pos" : p.score < 0 ? "neg" : "muted"}">${fmt(p.score, 3)}</span>`,
    `${fmt((p.confidence || 0) * 100, 0)}%`,
    `<span class="muted" style="font-size:11px">${esc((p.rationale_codes || []).join(", "))}</span>`,
  ]);
  $("#term-votes").innerHTML = table(["Signal", "Strategy agent", { label: "Score", num: true }, { label: "Conf", num: true }, "Reason codes"], votes, "No strategy proposals yet.");

  const aa = (a.analysis_agents || []).map((ag) => `
    <div class="agent-row">
      <div class="n">${esc(ag.number)}</div>
      <div><div class="name">${esc(ag.agent.replace(/_/g, " "))}</div><div class="sum">${esc(ag.summary || "")}</div></div>
      <div>${badge(ag.status === "OK" ? "OK" : ag.status, ag.status === "OK" ? "green" : ag.status === "ABSTAIN" ? "gray" : badgeKind(ag.status))}</div>
    </div>`).join("");
  $("#term-analysis").innerHTML = aa || '<div class="empty">No analysis agents ran.</div>';
}

function feats_label(f) {
  const parts = [];
  if (f.absorption) parts.push("absorption");
  if (f.sweep_down) parts.push("sweep ↓ reclaim");
  if (f.sweep_up) parts.push("sweep ↑ reject");
  return parts.join(" · ") || "no flow event";
}

let terminalAutoSeq = 0;
async function loadMarket(showError = true) {
  if (S.terminalBusy) return;
  S.terminalBusy = true;
  const seq = ++terminalAutoSeq;
  const sym = $("#term-symbol").value || "BTCUSDT";
  const iv = $("#term-interval").value || "15m";
  const status = $("#term-status");
  status.textContent = "loading live public data…";
  const btn = $("#term-refresh");
  btn.disabled = true;
  try {
    const a = await api(`/api/market?symbol=${encodeURIComponent(sym)}&interval=${encodeURIComponent(iv)}&bars=300`, { timeoutMs: 18000 });
    if (seq !== terminalAutoSeq) return;
    S.analysis = a;
    renderTerminal(a);
    loadStream();
    status.textContent = `updated ${timeStr(Date.now())} · ${fmt(a.latency_ms, 0)} ms${a.errors && a.errors.length ? ` · partial: ${a.errors.join(", ")}` : ""}`;
    $("#term-narrative").textContent = "Rule-based summary (LLM brain lives under LLM Trading Brain). Never sends real orders in SHADOW_DRY_RUN.";
  } catch (e) {
    try {
      const cached = await api(`/api/analysis?symbol=${encodeURIComponent(sym)}`, { timeoutMs: 6000 });
      if (seq === terminalAutoSeq && cached && cached.ok) {
        S.analysis = cached;
        renderTerminal(cached);
        loadStream();
        status.textContent = `cached fallback (${timeStr(Date.now())}) · live fetch failed: ${e.message}`;
        return;
      }
    } catch (_) { /* ignore fallback error */ }
    status.textContent = `error: ${e.message}`;
    if (showError) showToast(`Market load failed: ${e.message}`, "err");
  } finally {
    S.terminalBusy = false;
    btn.disabled = false;
  }
}

async function generateReview() {
  const sym = $("#term-symbol").value || "BTCUSDT";
  const box = $("#term-narrative");
  box.textContent = "Generating review…";
  try {
    const r = await api("/api/review", { method: "POST", body: { symbol: sym } });
    if (r.ok) {
      box.textContent = `[${r.symbol} · source: ${r.source}] ${r.narrative}`;
    } else {
      box.textContent = r.error || "No review available.";
    }
  } catch (e) {
    box.textContent = `Review failed: ${e.message}`;
  }
}

/* ------------------------------------------------------------------ swarm */
async function loadCached() {
  const sym = $("#swarm-symbol").value || "BTCUSDT";
  $("#swarm-hint").textContent = "Loading latest scan analysis…";
  try {
    const a = await api(`/api/analysis?symbol=${encodeURIComponent(sym)}`);
    S.cached = a;
    S.cachedScan = S.state ? S.state.scan.count : null;
    renderSwarm();
    $("#swarm-hint").textContent = a.ok ? `Scan #${S.state ? S.state.scan.count : "?"} · ${a.symbol} · ${a.interval}` : (a.error || "No analysis yet.");
  } catch (e) {
    $("#swarm-hint").textContent = `Error: ${e.message}`;
  }
}

function renderSwarm() {
  const st = S.state;
  const a = S.cached;
  const registry = (st && st.agents_registry) || [];
  const dec = (a && a.decision) || {};
  const propByAgent = {};
  ((a && a.proposals) || []).forEach((p) => { propByAgent[p.agent] = p; });
  const obsByAgent = {};
  ((a && a.analysis_agents) || []).forEach((p) => { obsByAgent[p.agent] = p; });
  $("#swarm-council").innerHTML = a && a.ok
    ? `<div class="verdict-head">${sideBadge(dec.side || "NO_TRADE")}<span class="verdict-big">${esc(dec.side || "NO_TRADE")}</span><span class="muted">confidence ${fmt((dec.confidence || 0) * 100, 1)}% · regime ${esc(dec.regime || "—")} · net ${fmt(dec.score, 3)} · ${dec.supporters || 0} support / ${dec.opponents || 0} oppose</span></div>
       ${chips(dec.rationale_codes || [], dec.side === "NO_TRADE" ? "amber" : "green")}
       <div class="table-wrap" style="margin-top:12px">${table(["Strategy agent", "Signal", { label: "Score", num: true }, { label: "Conf", num: true }, { label: "Regime weight", num: true }, { label: "Latency ms", num: true }, "Reason codes"],
         ((a.proposals || []).map((p) => [
           `<strong>${esc(p.agent.replace(/_/g, " "))}</strong>`,
           sideBadge(p.signal === "ABSTAIN" ? "ABSTAIN" : p.signal),
           `<span class="${p.score > 0 ? "pos" : p.score < 0 ? "neg" : "muted"}">${fmt(p.score, 3)}</span>`,
           `${fmt((p.confidence || 0) * 100, 0)}%`,
           fmt((dec.weights || {})[p.agent], 2),
           fmt(p.latency_ms, 2),
           `<span class="muted" style="font-size:11px">${esc((p.rationale_codes || []).join(", "))}</span>`,
         ])), "No proposals.")}</div>`
    : '<div class="empty">No scan analysis loaded yet. Wait for the first scan or press "Load latest analysis".</div>';

  const groups = [["data", "Data agents 1–6"], ["analysis", "Analysis agents 7–19"], ["strategy", "Strategy agents 20–26"], ["system", "System agents 27–35"]];
  $("#swarm-groups").innerHTML = groups.map(([g, title]) => {
    const items = registry.filter((x) => x.group === g);
    if (!items.length) return "";
    const cards = items.map((ag) => {
      const p = propByAgent[ag.agent];
      const obs = obsByAgent[ag.agent];
      let live = "";
      if (p) {
        live = `<div class="live">${sideBadge(p.signal === "ABSTAIN" ? "ABSTAIN" : p.signal)} <span class="mono">score ${fmt(p.score, 3)}</span> <span class="muted">${esc((p.rationale_codes || []).join(", "))}</span></div>`;
      } else if (obs) {
        live = `<div class="live">${badge(obs.status, obs.status === "OK" ? "green" : obs.status === "ABSTAIN" ? "gray" : badgeKind(obs.status))} <span class="muted">${esc((obs.summary || "").slice(0, 130))}</span></div>`;
      }
      return `<div class="agent-card">
        <div class="top"><span class="num">#${esc(ag.n)} · class ${esc(ag.cls)}</span>${badge(ag.status, badgeKind(ag.status))}</div>
        <div class="nm">${esc(ag.name)}</div>
        <div class="note">${esc(ag.note || "")}</div>
        ${live}
      </div>`;
    }).join("");
    return `<div class="agent-group"><h3>${esc(title)}</h3><div class="agent-cards">${cards}</div></div>`;
  }).join("");
}

/* ------------------------------------------------------------------ paper */
function renderPaper() {
  const st = S.state;
  if (!st) return;
  const a = st.account;
  const eq = (st.equity_curve || []).map((p) => ({ ts: p.ts_ms, equity: p.equity }));
  $("#paper-kpis").innerHTML = [
    kpi("Equity", fmtUsd(a.equity, 2), `${fmtPct(a.total_return_pct)} from ${fmtUsd(a.starting_equity, 2)}`, a.equity >= a.starting_equity ? "accent" : "bad"),
    kpi("Cash balance", fmtUsd(a.cash_balance, 2), `unrealized ${fmtSignUsd(a.unrealized_pnl, 3)}`),
    kpi("Realized PnL", fmtSignUsd(a.realized_pnl, 3), `fees included`),
    kpi("Win rate", a.win_rate === null ? "—" : `${fmt(a.win_rate * 100, 1)}%`, `${a.wins}W / ${a.losses}L`),
    kpi("Profit factor", a.profit_factor === null ? "—" : fmt(a.profit_factor, 2), `avg win ${fmtUsd(a.avg_win, 3)} / loss ${fmtUsd(a.avg_loss, 3)}`),
    kpi("Avg R multiple", isNum(a.avg_r_multiple) ? `${fmt(a.avg_r_multiple, 2)}R` : "—", `${a.closed_trades} closed trades`),
    kpi("Expectancy", fmtSignUsd(a.expectancy_usd, 3), "per closed trade"),
    kpi("Drawdown", `${fmt(a.drawdown_pct, 2)}%`, `daily ${fmtPct(a.daily_pnl_pct)}`),
  ].join("");
  const autoEl = $("#paper-auto");
  if (document.activeElement !== autoEl) autoEl.checked = !!st.auto_trade_paper;
  const startEl = $("#paper-start");
  if (document.activeElement !== startEl && (!startEl.value || Number(startEl.value) === 11.11)) startEl.value = Number(a.starting_equity).toFixed(2);
  const pos = st.positions || [];
  $("#paper-positions").innerHTML = pos.length ? table(
    ["Symbol", "Side", { label: "Qty", num: true }, { label: "Entry", num: true }, { label: "Mark", num: true }, { label: "Stop", num: true }, { label: "Target", num: true }, { label: "Notional", num: true }, { label: "uPnL", num: true }, "Opened", ""],
    pos.map((p) => [
      `<strong>${esc(p.symbol)}</strong>`, sideBadge(p.side), fmt(p.qty, 6), fmtPrice(p.entry), fmtPrice(p.mark), fmtPrice(p.stop), fmtPrice(p.target),
      fmtUsd(p.notional, 2), `<span class="${p.unrealized_pnl >= 0 ? "pos" : "neg"}">${fmtSignUsd(p.unrealized_pnl, 3)}</span>`, timeStr(p.opened_at_ms),
      `<button class="btn small danger-ghost" data-close="${esc(p.id)}">Close</button>`,
    ]), "No open paper positions."
  ) : '<div class="empty">No open paper positions. The scanner opens paper trades only after council approval AND risk-engine approval.</div>';
  const trades = st.trades || [];
  $("#paper-trade-count").textContent = `${trades.length} shown · max 1000 kept`;
  $("#paper-trades").innerHTML = table(
    ["Closed", "Symbol", "Side", { label: "Qty", num: true }, { label: "Entry", num: true }, { label: "Exit", num: true }, { label: "PnL", num: true }, { label: "R", num: true }, "Exit reason", "Conf"],
    trades.map((t) => [
      dateTimeStr(t.closed_at_ms), `<strong>${esc(t.symbol)}</strong>`, sideBadge(t.side), fmt(t.qty, 5),
      fmtPrice(t.entry), fmtPrice(t.exit), `<span class="${t.pnl >= 0 ? "pos" : "neg"}">${fmtSignUsd(t.pnl, 3)}</span>`,
      `<span class="${t.r_multiple >= 0 ? "pos" : "neg"}">${fmt(t.r_multiple, 2)}R</span>`,
      badge(t.exit_reason, t.exit_reason === "TARGET" ? "green" : t.exit_reason === "STOP" ? "red" : t.exit_reason === "KILL_SWITCH" ? "amber" : "gray"),
      `${fmt((t.confidence || 0) * 100, 0)}%`,
    ]), "No closed paper trades yet."
  );
  drawEquity($("#paper-equity"), eq, { height: 220, baseline: a.starting_equity });
}

/* ------------------------------------------------------------------ risk */
function renderRisk() {
  const st = S.state;
  if (!st) return;
  const a = st.account;
  const killCard = $(".kill-card");
  if (killCard) killCard.classList.toggle("active", !!a.kill_switch);
  const killText = $("#risk-kill-text");
  if (killText) {
    killText.textContent = a.kill_switch
      ? `ACTIVE since ${dateTimeStr(a.kill_switch_at_ms)}. All open paper positions were closed. New entries are blocked until you reset it.`
      : `Inactive. Activating it closes all open paper positions and blocks every new entry (paper and live path).`;
  }
  const kOn = $("#risk-kill-on"), kOff = $("#risk-kill-off");
  if (kOn) kOn.disabled = !!a.kill_switch;
  if (kOff) kOff.disabled = !a.kill_switch;
  $("#risk-status").innerHTML = [
    kpi("Kill switch", a.kill_switch ? '<span class="badge red">ACTIVE</span>' : '<span class="badge green">OFF</span>', a.kill_switch ? "entries blocked" : "entries allowed by gate", a.kill_switch ? "bad" : ""),
    kpi("Drawdown", `${fmt(a.drawdown_pct, 2)}%`, `halt at ${fmt(st.config_public.risk.max_drawdown_pct, 1)}%`, a.drawdown_pct >= st.config_public.risk.max_drawdown_pct ? "bad" : ""),
    kpi("Daily PnL", fmtPct(a.daily_pnl_pct, 2), `halt at −${fmt(st.config_public.risk.max_daily_loss_pct, 1)}%`),
    kpi("Loss streak", String(a.consecutive_losses), a.cooldown_active ? `cooldown until ${timeStr(a.cooldown_until_ms)}` : `cooldown after ${st.config_public.risk.cooldown_after_losses} losses`, a.cooldown_active ? "warn" : ""),
    kpi("Open positions", `${a.open_positions} / ${st.config_public.risk.max_open_positions}`, (a.open_symbols || []).join(", ") || "none"),
    kpi("Peak equity", fmtUsd(a.peak_equity, 2), `equity ${fmtUsd(a.equity, 2)}`),
  ].join("");
  const limits = st.risk_limits || [];
  $("#risk-limits").innerHTML = table(["Limit", "Value", "Note"], limits.map((l) => [`<strong>${esc(l.name)}</strong>`, esc(l.value), `<span class="muted">${esc(l.note)}</span>`]), "No limits loaded.");
  const log = st.recent_verdicts || [];
  $("#risk-log").innerHTML = table(
    ["Time", "Symbol", "Side", { label: "Conf", num: true }, "Action", { label: "RR net / EV R", num: true }, "Reasons"],
    log.map((v) => [
      timeStr(v.ts_ms), `<strong>${esc(v.symbol)}</strong>`, sideBadge(v.side), `${fmt((v.confidence || 0) * 100, 0)}%`,
      badge(v.action, v.action === "APPROVE" ? "green" : v.action === "NO_TRADE" ? "gray" : "red"),
      `${fmt(v.rr_net, 2)} / ${fmt(v.ev_r, 2)}`,
      `<span class="muted" style="font-size:11px">${esc((v.action === "APPROVE" ? v.council_codes : v.rejects || []).join(", "))}</span>`,
    ]), "No risk verdicts yet."
  );
}

/* ------------------------------------------------------------------ backtest lab */
function btMetric(label, value, cls = "") {
  return kpi(label, value, "", cls);
}

function renderBacktest(r) {
  const out = $("#lab-out");
  if (!r || !r.ok) {
    out.innerHTML = `<div class="banner red"><strong>Backtest could not run.</strong> ${esc((r && r.error) || "Unknown error.")}</div>`;
    return;
  }
  const curve = (r.equity_curve || []).map((p) => ({ ts: p.ts, equity: p.equity }));
  const tr = r.trades || 0;
  const verdictClass = r.total_return_pct > 0 ? "accent" : r.total_return_pct < 0 ? "bad" : "";
  const wfRows = (r.walk_forward || []).map((w) => [
    `Fold ${esc(w.fold)}`, w.ok ? String(w.trades) : "—", w.ok ? fmtPct(w.return_pct) : "—",
    w.win_rate === null || w.win_rate === undefined ? "—" : `${fmt(w.win_rate * 100, 1)}%`,
    w.max_drawdown_pct === null || w.max_drawdown_pct === undefined ? "—" : `${fmt(w.max_drawdown_pct, 2)}%`,
    w.profit_factor === null || w.profit_factor === undefined ? "—" : fmt(w.profit_factor, 2),
    w.ok ? `${dateTimeStr(w.start_ms)} → ${dateTimeStr(w.end_ms)}` : `<span class="muted">${esc(w.error || "skipped")}</span>`,
  ]);
  const mc = r.monte_carlo;
  const tradeRows = (r.trades_list || []).slice(-60).reverse().map((t) => [
    `#${esc(t.n)}`, dateTimeStr(t.entry_ts), sideBadge(t.side), fmtPrice(t.entry), fmtPrice(t.exit),
    fmtPrice(t.stop), fmtPrice(t.target), `<span class="${t.pnl >= 0 ? "pos" : "neg"}">${fmtUsd(t.pnl, 2)}</span>`,
    `<span class="${t.r_multiple >= 0 ? "pos" : "neg"}">${fmt(t.r_multiple, 2)}R</span>`, badge(t.exit_reason), `${fmt((t.confidence || 0) * 100, 0)}%`,
  ]);
  out.innerHTML = `
    <div class="banner"><strong>BACKTEST — NOT LIVE.</strong> ${esc(r.disclaimer || "")}</div>
    <div class="kpi-grid">
      ${btMetric("Total return", fmtPct(r.total_return_pct), verdictClass)}
      ${btMetric("Final equity", fmtUsd(r.final_equity, 2), `from ${fmtUsd(r.starting_equity, 2)}`)}
      ${btMetric("Buy & hold", fmtPct(r.buy_hold_return_pct))}
      ${btMetric("Trades", String(tr), `${r.long_trades} long · ${r.short_trades} short`)}
      ${btMetric("Win rate", r.win_rate === null ? "—" : `${fmt(r.win_rate * 100, 1)}%`, `${r.wins}W / ${r.losses}L`)}
      ${btMetric("Profit factor", r.profit_factor === null ? "—" : (r.profit_factor > 900 ? "∞" : fmt(r.profit_factor, 2)), `avg ${isNum(r.avg_r_multiple) ? fmt(r.avg_r_multiple, 2) + "R" : "—"} per trade`)}
      ${btMetric("Max drawdown", `${fmt(r.max_drawdown_pct, 2)}%`, "on bar-close equity", r.max_drawdown_pct > 10 ? "bad" : "")}
      ${btMetric("Sharpe (annualized)", fmt(r.sharpe, 2), `sortino ${fmt(r.sortino, 2)}`)}
      ${btMetric("Costs paid", fmtUsd(r.total_fees_usd, 2), `${fmt(r.costs.fees_bps_per_side, 1)} bps fee + ${fmt(r.costs.slippage_bps_per_side, 1)} bps slip / side`)}
      ${btMetric("Avg holding", isNum(r.avg_bars_held) ? `${fmt(r.avg_bars_held, 1)} bars` : "—", `${esc(r.symbol)} · ${esc(r.interval)} · ${r.bars} bars`)}
    </div>
    <div class="grid-2">
      <div class="card"><div class="card-h"><h2>Backtest Equity Curve</h2><span class="hint">${dateTimeStr(r.period_start_ms)} → ${dateTimeStr(r.period_end_ms)}</span></div><canvas id="lab-equity" class="chart" height="240"></canvas></div>
      <div class="card"><div class="card-h"><h2>Walk-Forward Folds</h2><span class="hint">sequential segments, no fitted parameters</span></div>
        ${table(["Fold", { label: "Trades", num: true }, { label: "Return", num: true }, { label: "Win rate", num: true }, { label: "Max DD", num: true }, { label: "PF", num: true }, "Period"], wfRows, "Not enough bars for folds.")}
      </div>
    </div>
    <div class="grid-2">
      <div class="card"><div class="card-h"><h2>Bootstrap Monte Carlo (100 trades)</h2><span class="hint">${mc ? esc(mc.method) : "needs at least one trade"}</span></div>
        ${mc ? `<div class="kpi-grid" style="margin-bottom:0">
          ${btMetric("Reach 90,000×", `${fmt(mc.p_reach_target * 100, 3)}%`, `${mc.runs} runs`)}
          ${btMetric("Ruin (<1% equity)", `${fmt(mc.p_ruin * 100, 2)}%`)}
          ${btMetric("Median final", `${fmt(mc.median_final, 2)}×`)}
          ${btMetric("5th–95th pct", `${fmt(mc.p05_final, 2)}× – ${fmt(mc.p95_final, 2)}×`)}
          ${btMetric("Best run", `${fmt(mc.max_final, 2)}×`)}
        </div><div class="hint" style="margin-top:8px">${esc(mc.note)}</div>` : '<div class="empty">No trades in this sample, so there is nothing to resample.</div>'}
      </div>
      <div class="card"><div class="card-h"><h2>Exit Breakdown</h2></div>
        <div class="chips">${Object.entries(r.exit_breakdown || {}).map(([k, v]) => `<span class="chip">${esc(k)}: ${esc(v)}</span>`).join("") || '<span class="muted">No exits.</span>'}</div>
        <div class="hint" style="margin-top:10px">Rules: signal on closed bars → entry at next bar open with slippage → stop/target checked intrabar with STOP first if both are touched → gaps fill at the open. Fees charged on entry and exit.</div>
      </div>
    </div>
    <div class="card"><div class="card-h"><h2>Trades (latest ${Math.min(60, tr)})</h2></div>
      <div class="table-wrap">${table(["#", "Entry time", "Side", { label: "Entry", num: true }, { label: "Exit", num: true }, { label: "Stop", num: true }, { label: "Target", num: true }, { label: "PnL", num: true }, { label: "R", num: true }, "Exit", "Conf"], tradeRows, "No trades were triggered by the council in this sample.")}</div>
    </div>`;
  drawEquity($("#lab-equity"), curve, { height: 240, baseline: r.starting_equity, color: r.total_return_pct >= 0 ? "#16c784" : "#f05252" });
}

async function runBacktest(ev) {
  if (ev) ev.preventDefault();
  if (S.labBusy) return;
  S.labBusy = true;
  const btn = $("#lab-run");
  btn.disabled = true;
  const status = $("#lab-status");
  status.textContent = "running backtest on real historical candles…";
  try {
    const body = {
      symbol: $("#lab-symbol").value,
      interval: $("#lab-interval").value,
      bars: parseInt($("#lab-bars").value, 10),
      fees_bps: parseFloat($("#lab-fees").value) || 0,
      slippage_bps: parseFloat($("#lab-slip").value) || 0,
      risk_pct: parseFloat($("#lab-risk").value) || 1,
      allow_short: $("#lab-short").checked,
    };
    const r = await api("/api/backtest", { method: "POST", body });
    S.backtest = r;
    renderBacktest(r);
    status.textContent = r.ok ? `done in ${fmt((Date.now() - (r.run_at_ms || Date.now())) / 1000, 1)}s · ${r.trades} trades · NOT LIVE` : "failed";
  } catch (e) {
    status.textContent = `error: ${e.message}`;
    $("#lab-out").innerHTML = `<div class="banner red"><strong>Backtest request failed.</strong> ${esc(e.message)}</div>`;
  } finally {
    S.labBusy = false;
    btn.disabled = false;
  }
}

/* ------------------------------------------------------------------ research */
async function loadResearch() {
  const out = $("#res-out");
  const status = $("#res-status");
  if (!out) return;
  const sym = ($("#res-symbol") && $("#res-symbol").value) || "BTCUSDT";
  const iv = ($("#res-interval") && $("#res-interval").value) || "15m";
  status.textContent = "Computing research snapshot…";
  try {
    const [ov, port] = await Promise.all([
      api(`/api/research/overview?symbol=${encodeURIComponent(sym)}&interval=${encodeURIComponent(iv)}`),
      api("/api/research/portfolio").catch(() => null),
    ]);
    if (!ov.ok) {
      out.innerHTML = `<div class="empty">${esc(ov.error || "Research snapshot unavailable.")}</div>`;
      status.textContent = "Error";
      return;
    }
    const modeEl = $("#res-mode-badge");
    if (modeEl) modeEl.innerHTML = badge(ov.data_mode, ov.data_mode === "PAPER" ? "amber" : "blue");
    status.textContent = `${ov.symbol} · ${ov.interval} · ${ov.bars} closed bars · ${ov.mode_label}`;
    const fv = (ov.features && ov.features.features) || {};
    const reg = ov.regime || {};
    const breg = ov.regime_bayesian_candidate || {};
    const mtf = ov.mtf || {};
    const co = ov.council || {};
    const rd = ov.readiness || {};
    const strats = ov.strategies || [];
    const stratRows = strats.map((s) => `<tr>
      <td>${esc(s.strategy_id)}</td>
      <td>${badge(s.signal, s.signal === "LONG" ? "green" : s.signal === "SHORT" ? "red" : "gray")}</td>
      <td>${fmt(s.score, 3)}</td>
      <td>${fmt(s.confidence, 3)}</td>
      <td>${isNum(s.expected_net_bps) ? fmt(s.expected_net_bps, 2) + " bps" : "—"}</td>
      <td class="muted">${esc((s.abstain_reason || (s.reasons || []).join(", ") || "—"))}</td>
    </tr>`).join("");
    const mtfRows = Object.entries(mtf.timeframes || {}).map(([tf, v]) =>
      `<tr><td>${esc(tf)}</td><td>${badge(v.direction || "—")}</td><td>${esc(v.bars ?? "—")}</td><td>${isNum(v.ema_spread_bps) ? fmt(v.ema_spread_bps, 2) + " bps" : "—"}</td></tr>`
    ).join("");
    const rdRows = (rd.checks || []).map((c) =>
      `<tr><td>${esc(c.item)}</td><td>${badge(c.status, String(c.status).startsWith("PASS") ? "green" : c.blocking ? "red" : "amber")}</td><td>${c.blocking ? "YES" : "no"}</td></tr>`
    ).join("");
    out.innerHTML = `
      <div class="kpi-grid">
        <div class="kpi"><div class="k">Regime (rule v1)</div><div class="v">${esc(reg.regime || "—")}</div><div class="s">conf ${fmt(reg.confidence, 2)} · ${esc(reg.transition_reason || "")}</div></div>
        <div class="kpi"><div class="k">Bayesian Candidate</div><div class="v">${esc(breg.regime || "—")}</div><div class="s">conf ${fmt(breg.confidence, 2)} (research only)</div></div>
        <div class="kpi"><div class="k">Council Verdict</div><div class="v">${esc(co.verdict || "—")}</div><div class="s">score ${fmt(co.score, 3)} · conf ${fmt(co.confidence, 2)}</div></div>
        <div class="kpi"><div class="k">Live Readiness</div><div class="v">${rd.ready_for_live ? "READY" : "LOCKED"}</div><div class="s">${esc(rd.open_blockers ?? "?")} blocking items open</div></div>
      </div>
      <div class="grid-2">
        <div class="card">
          <div class="card-h"><h2>Mathematical Features</h2><span class="hint">${esc(ov.features.feature_version || "features_v1")} · L2 only</span></div>
          <div class="kv">
            <div><span>Price</span><strong>${fmtPrice(fv.price)}</strong></div>
            <div><span>Rolling Vol (20)</span><strong>${isNum(fv.rolling_vol_20) ? fmt(fv.rolling_vol_20 * 100, 3) + "%" : "—"}</strong></div>
            <div><span>EWMA Vol</span><strong>${isNum(fv.ewma_vol) ? fmt(fv.ewma_vol * 100, 3) + "%" : "—"}</strong></div>
            <div><span>Parkinson Vol (20)</span><strong>${isNum(fv.parkinson_vol_20) ? fmt(fv.parkinson_vol_20 * 100, 3) + "%" : "—"}</strong></div>
            <div><span>Garman-Klass (20)</span><strong>${isNum(fv.garman_klass_vol_20) ? fmt(fv.garman_klass_vol_20 * 100, 3) + "%" : "—"}</strong></div>
            <div><span>VWAP Dev</span><strong>${isNum(fv.vwap_dev_bps) ? fmt(fv.vwap_dev_bps, 2) + " bps" : "—"}</strong></div>
            <div><span>Hurst (est)</span><strong>${isNum(fv.hurst_est) ? fmt(fv.hurst_est, 3) : "—"}</strong></div>
            <div><span>Variance Ratio (5)</span><strong>${isNum(fv.variance_ratio_5) ? fmt(fv.variance_ratio_5, 3) : "—"}</strong></div>
            <div><span>Entropy</span><strong>${isNum(fv.entropy_rets) ? fmt(fv.entropy_rets, 3) : "—"}</strong></div>
            <div><span>Skew / Kurtosis</span><strong>${fmt(fv.skew_rets, 2)} / ${fmt(fv.kurtosis_rets, 2)}</strong></div>
            <div><span>MAD Robust Vol</span><strong>${isNum(fv.robust_vol_mad) ? fmt(fv.robust_vol_mad * 100, 3) + "%" : "—"}</strong></div>
            <div><span>Max DD (window)</span><strong>${fv.drawdown && isNum(fv.drawdown.max_dd) ? fmt(fv.drawdown.max_dd * 100, 2) + "%" : "—"}</strong></div>
          </div>
        </div>
        <div class="card">
          <div class="card-h"><h2>Multi-Timeframe Alignment</h2><span class="hint">${esc(mtf.alignment || "—")} · strict closed bars</span></div>
          <div class="table-wrap small"><table><thead><tr><th>TF</th><th>Dir</th><th>Closed bars</th><th>EMA spread</th></tr></thead><tbody>${mtfRows}</tbody></table></div>
          ${(mtf.disagreements || []).length ? `<div class="chips" style="margin-top:8px">${chips(mtf.disagreements, "warn")}</div>` : ""}
          <div class="card-h" style="margin-top:16px"><h2>Council Evidence</h2></div>
          <div class="muted">${esc((co.reasons || []).join(", ") || "—")}</div>
          <div class="muted" style="margin-top:6px">Active: ${esc(co.active_strategies)} · Abstained: ${esc(co.abstained_strategies)} · Insufficient: ${esc(co.insufficient_strategies)} · ${esc(co.calibration_note || "")}</div>
        </div>
      </div>
      <div class="card">
        <div class="card-h"><h2>10 Research Strategy Signals</h2><span class="hint">ABSTAIN is normal · not guaranteed profitable</span></div>
        <div class="table-wrap"><table><thead><tr><th>Strategy</th><th>Signal</th><th>Score</th><th>Conf</th><th>Exp Net</th><th>Reason</th></tr></thead><tbody>${stratRows}</tbody></table></div>
      </div>
      <div class="grid-2">
        <div class="card">
          <div class="card-h"><h2>Portfolio Risk Snapshot</h2><span class="hint">PAPER account</span></div>
          ${port && port.ok ? `<div class="kv">
            <div><span>Equity</span><strong>${fmtUsd(port.equity_usd)}</strong></div>
            <div><span>Gross / Net Lev</span><strong>${fmt(port.gross_leverage, 3)}x / ${fmt(port.net_leverage, 3)}x</strong></div>
            <div><span>HHI Concentration</span><strong>${fmt(port.concentration_hhi, 3)}</strong></div>
            <div><span>Concurrent Risk</span><strong>${fmt(port.concurrent_risk_pct, 2)}%</strong></div>
          </div>` : '<div class="muted">No portfolio snapshot available.</div>'}
        </div>
        <div class="card">
          <div class="card-h"><h2>Live Execution Readiness (Locked)</h2><span class="hint">LIVE_AUTHORIZED unreachable in Phase 4</span></div>
          <div class="table-wrap small"><table><thead><tr><th>Check</th><th>Status</th><th>Blocking</th></tr></thead><tbody>${rdRows}</tbody></table></div>
        </div>
      </div>`;
  } catch (e) {
    out.innerHTML = `<div class="empty">Research snapshot failed: ${esc(e.message)}</div>`;
    status.textContent = "Error";
  }
}

/* ------------------------------------------------------------------ arena */
async function loadChallenge() {
  const out = $("#arena-out");
  try {
    const c = await api("/api/challenge");
    S.challenge = c;
    renderArena(c);
  } catch (e) {
    out.innerHTML = `<div class="banner red">Challenge tracker failed: ${esc(e.message)}</div>`;
  }
}

function renderArena(c) {
  const m = c.math, t = c.tracker, mc = c.monte_carlo;
  const winRows = c.required_win_table.map((r) => [`${fmt(r.win_rate * 100, 0)}%`, `${fmt(r.avg_loss_pct, 1)}%`, `<strong>${fmt(r.required_avg_win_pct, 2)}%</strong>`]);
  const growthRows = c.growth_table.map((r) => [
    `<strong>${fmt(r.win_rate * 100, 0)}%</strong>`,
    ...r.cells.map((cell) => cell.trades_needed === null ? '<span class="muted">no growth</span>' : `${fmt(cell.growth_pct, 2)}%/trade<div class="muted" style="font-size:11px">${fmt(cell.trades_needed, 0)} trades</div>`),
  ]);
  const mcCard = (title, d) => `<div class="card"><div class="card-h"><h2>${esc(title)}</h2><span class="hint">${d.runs} runs · ${d.trades} trades · seed ${d.seed}</span></div>
    <div class="kpi-grid" style="margin-bottom:0">
      ${kpi("Reach target", `${fmt(d.p_reach_target * 100, 3)}%`, `≥ ${fmt(m.multiple_required, 0)}×`, d.p_reach_target > 0 ? "warn" : "")}
      ${kpi("Ruin (<1%)", `${fmt(d.p_ruin * 100, 2)}%`)}
      ${kpi("Median final", `${fmt(d.median_final, 2)}×`)}
      ${kpi("5th–95th", `${fmt(d.p05_final, 2)}× – ${fmt(d.p95_final, 2)}×`)}
      ${kpi("Best run", `${fmt(d.max_final, 2)}×`)}
    </div></div>`;
  $("#arena-out").innerHTML = `
    <div class="banner"><strong>Research target, not a promise.</strong> ${esc(c.honesty)}</div>
    <div class="kpi-grid">
      ${kpi("Start", `₹${fmt(m.start_inr, 0)} → ${fmtUsd(m.start_usd, 2)}`, `@ ₹${fmt(m.usd_inr, 1)} / USD`)}
      ${kpi("Goal", fmtUsd(m.goal_usd, 0), `in ${m.target_trades} trades / ${m.target_days} days`)}
      ${kpi("Required multiple", `${fmt(m.multiple_required, 0)}×`, "equity growth", "warn")}
      ${kpi("Required net / trade", `${fmt(m.required_net_growth_per_trade_pct, 4)}%`, "100 times in a row", "bad")}
      ${kpi("Gross @ 10 bps cost", `${fmt(m.gross_at_10bps_pct, 4)}%`, `20 bps: ${fmt(m.gross_at_20bps_pct, 4)}%`)}
      ${kpi("Pace needed", `${fmt(m.trades_per_day_needed, 1)} trades/day`, "continuous compounding")}
    </div>
    <div class="banner cyan"><strong>Your paper tracker.</strong> ${esc(t.note)}</div>
    <div class="card">
      <div class="card-h"><h2>Paper Tracker</h2><span class="hint">${esc(t.mode)}</span></div>
      <div class="kpi-grid" style="margin-bottom:8px">
        ${kpi("Paper equity", fmtUsd(t.paper_equity_usd, 4), `start ${fmtUsd(t.start_usd, 4)}`, "accent")}
        ${kpi("Withdrawable", fmtUsd(t.withdrawable_usd, 2), "paper only — nothing is withdrawable", "bad")}
        ${kpi("Multiple so far", `${fmt(t.multiple_now, 4)}×`, `goal ${fmt(t.multiple_required, 0)}×`)}
        ${kpi("Trades", `${t.trades_done} / ${t.target_trades}`, `${t.trades_remaining} remaining`)}
        ${kpi("Needed per remaining trade", isNum(t.required_growth_per_remaining_trade_pct) ? `${fmt(t.required_growth_per_remaining_trade_pct, 3)}%` : "—", "just to reach the goal on time", "warn")}
        ${kpi("Win rate (paper)", t.win_rate === null ? "—" : `${fmt(t.win_rate * 100, 1)}%`, `realized ${fmtSignUsd(t.paper_pnl_usd, 4)}`)}
      </div>
      <div class="progress"><div style="width:${Math.max(0, Math.min(100, t.goal_progress_pct_log_scale))}%"></div></div>
      <div class="hint">Log-scale progress toward target: ${fmt(t.goal_progress_pct_log_scale, 3)}% (a straight line to $1,000,000 is not linear in equity).</div>
    </div>
    <div class="grid-2">
      <div class="card"><div class="card-h"><h2>Required Net Win per Trade</h2><span class="hint">average loss fixed at 2%</span></div>
        ${table(["Win rate", { label: "Avg loss", num: true }, { label: "Required avg win", num: true }], winRows)}
      </div>
      <div class="card"><div class="card-h"><h2>Growth at 1% Risk per Trade</h2><span class="hint">expected log-growth and trades to reach the goal</span></div>
        ${table(["Win rate", { label: "RR 1:1", num: true }, { label: "RR 1:2", num: true }, { label: "RR 1:3", num: true }, { label: "RR 1:4", num: true }], growthRows)}
      </div>
    </div>
    <div class="grid-2">
      ${mcCard("Illustrative: 75% win rate, +12.09% win, −2% loss", mc.illustrative_75wr)}
      ${mcCard("Conservative: 55% win rate, RR 1.5, 1% risk", mc.conservative_55wr_rr1_5_1pct)}
    </div>
    <div class="hint" style="margin-top:-4px">${esc(mc.note)}</div>`;
}

/* ------------------------------------------------------------------ data */
function renderDataStream() {
  const st = S.state || {};
  const s = st.stream || {};
  const storage = st.storage || {};
  const dq = s.dq || {};
  const modeEl = $("#data-stream-mode");
  if (!modeEl) return;
  const feat = (k, v, sub = "") => `<div class="feat"><div class="k">${esc(k)}</div><div class="v">${v}</div>${sub ? `<div class="s">${esc(sub)}</div>` : ""}</div>`;
  modeEl.innerHTML = `${badge(s.data_mode === "LIVE_PUBLIC_STREAM" ? "LIVE PUBLIC STREAM" : "OFFLINE", s.data_mode === "LIVE_PUBLIC_STREAM" ? "green" : "gray")} ${badge(s.overall_status || "UNKNOWN", badgeKind(s.overall_status))}`;
  const conn = s.connector || {};
  const conns = conn.connections || {};
  const lat = s.latency_ms || {};
  const latStr = (k) => {
    const l = lat[k] || {};
    return l.count ? `p50 ${fmt(l.p50_ms, 1)} / p95 ${fmt(l.p95_ms, 1)} / p99 ${fmt(l.p99_ms, 1)} ms` : "—";
  };
  const latSub = (k) => {
    const l = lat[k] || {};
    return l.count ? `${l.count} samples` : "no samples yet";
  };
  const q = s.queue || {};
  $("#data-stream").innerHTML = `
    ${s.running ? "" : `<div class="banner"><strong>STREAM OFF — REST snapshot fallback.</strong> ${esc(s.note || "Streaming runtime is not running.")}</div>`}
    ${s.running && s.overall_status !== "HEALTHY" ? `<div class="banner red"><strong>Stream status ${esc(s.overall_status || "UNKNOWN")}.</strong> Downstream agents and the Risk Engine block non-HEALTHY symbols (fail-closed).</div>` : ""}
    <div class="feature-grid">
      ${feat("Overall status", badge(s.overall_status || "—", badgeKind(s.overall_status)), s.label || "")}
      ${feat("Connector state", badge(conn.state || "—", badgeKind(conn.state)), s.source === "ws_native" ? "official public endpoints" : "REST snapshot path")}
      ${feat("Venue / market", esc(s.venue || "BINANCE"), esc(s.market_type || "PERP_USDT"))}
      ${feat("Public route", badge((conns.public || {}).state || "—", badgeKind((conns.public || {}).state)), `${(conns.public || {}).stream_count ?? "—"} streams · depth + bookTicker`)}
      ${feat("Market route", badge((conns.market || {}).state || "—", badgeKind((conns.market || {}).state)), `${(conns.market || {}).stream_count ?? "—"} streams · aggTrade + markPrice`)}
      ${feat("Dropped events", String(s.dropped_events ?? 0), `queue ${q.depth ?? 0} / ${q.maxsize ?? 0}`)}
      ${feat("Sequence gaps", String(s.sequence_gap_total ?? 0), `book resyncs ${s.book_resync_total ?? 0}`)}
      ${feat("Feed latency", latStr("feed_exchange_to_receive"), `exchange ts → local receive · ${latSub("feed_exchange_to_receive")}`)}
      ${feat("Processing latency", latStr("processing"), `event → features · ${latSub("processing")}`)}
      ${feat("Exchange ts delay", latStr("exchange_ts_delay"), `now − exchange ts · ${latSub("exchange_ts_delay")}`)}
    </div>
    <div class="hint">${esc(s.note || "")} Aggregated L2 only — not L3 order-by-order data. Public read-only endpoints; no keys, no orders.</div>`;

  const sums = Object.values(s.symbols_summary || {});
  $("#data-feed").innerHTML = table(
    ["Symbol", "Feed", "Book", "Best bid", "Best ask", "Spread bps", "Mid", "OBI(20)", "Last event", { label: "Age ms", num: true }, { label: "Events", num: true }, { label: "Dropped", num: true }, { label: "Gaps", num: true }, "Reasons"],
    sums.map((r) => [
      `<strong>${esc(r.symbol)}</strong>`,
      badge(r.feed_status || "—", badgeKind(r.feed_status)),
      badge(r.book_status || "—", r.book_status === "VALID" ? "green" : "red"),
      fmtPrice(r.best_bid), fmtPrice(r.best_ask), fmt(r.spread_bps, 2), fmtPrice(r.mid),
      isNum(r.obi_20) ? fmt(r.obi_20, 3) : "—",
      timeStr(r.last_event_ts_ms), fmt(r.feed_age_ms, 0), String(r.events ?? 0), String(r.dropped_events ?? 0),
      String(r.sequence_gaps ?? 0), `<span class="muted" style="font-size:11px">${esc((r.reasons || []).join(", ") || "—")}</span>`,
    ]), "No stream symbols configured, or the stream runtime is not running."
  );

  const w = storage.writer || {};
  const sq = storage.queue || {};
  const wl = storage.write_latency_ms || {};
  const stBadge = storage.status === "DISABLED" ? badge("DISABLED", "gray") : badge(storage.status || "—", badgeKind(storage.status));
  $("#data-storage").innerHTML = storage.status === "DISABLED" ? `
    <div class="verdict-head">${stBadge}<span class="muted">${esc(storage.note || "Storage is disabled (stream runtime not running or storage.enabled=false) in this run.")}</span></div>
    <div class="hint">When enabled, normalized events and raw frames are written to partitioned Parquet files (single writer, batched, atomic .tmp rename) and queried through DuckDB without loading the full dataset into RAM.</div>` : `
    <div class="verdict-head">${stBadge}<span class="muted">Parquet dataset + DuckDB read queries · single writer thread</span></div>
    <div class="kv">
      <span class="k">Schema / writer</span><span>${esc(storage.schema_version || "—")} · ${esc(storage.writer_version || "—")}</span>
      <span class="k">Writer thread</span><span>${w.running ? "running" : "stopped"} · single_writer=${String(!!w.single_writer)} · batches ${w.batches ?? 0}</span>
      <span class="k">Events / raw written</span><span>${storage.events_written ?? 0} normalized · ${storage.raw_written ?? 0} raw</span>
      <span class="k">Duplicates / dropped</span><span>${storage.duplicates_ignored ?? 0} duplicates ignored · ${storage.dropped_events ?? 0} dropped · ${storage.rejected_events ?? 0} rejected</span>
      <span class="k">Queue</span><span>${sq.events_pending ?? 0} events pending · ${sq.raw_pending ?? 0} raw pending · max ${sq.maxsize ?? 0} (${sq.depth_pct ?? 0}%)</span>
      <span class="k">Write latency</span><span>${wl.count ? `p50 ${fmt(wl.p50_ms, 2)} / p95 ${fmt(wl.p95_ms, 2)} / p99 ${fmt(wl.p99_ms, 2)} ms (${wl.count} batches)` : "—"}</span>
      <span class="k">Dataset</span><span>${storage.files ?? 0} parquet files · ${fmt((storage.dataset_bytes || 0) / 1048576, 2)} MB · compression ${esc(storage.compression || "—")}</span>
      <span class="k">Disk free</span><span>${fmt((storage.disk || {}).free_mb, 0)} MB free</span>
      <span class="k">Partitioning</span><span>${esc((storage.partitioning || []).join(" / ") || "event_type / venue / symbol / date")}</span>
      <span class="k">Retention</span><span>${(storage.retention || {}).retention_days ?? "—"} days · max ${fmt(((storage.retention || {}).max_bytes || 0) / 1048576, 0)} MB · prune every ${(storage.retention || {}).prune_interval_sec ?? "—"}s</span>
      <span class="k">Recovery</span><span>tmp removed ${(storage.recovery || {}).tmp_removed ?? 0} · corrupt quarantined ${(storage.recovery || {}).corrupt_quarantined ?? 0}</span>
      <span class="k">Last error</span><span class="muted">${esc(w.last_error || "none")}</span>
    </div>
    <div class="hint" style="margin-top:8px">Storage root: ${esc(storage.root || "—")} · historical data is labelled by source (ws_native / replay), never as live orders.</div>`;

  const inc = dq.incidents || [];
  $("#data-dq-incidents").innerHTML = table(["Time", "Kind", "Symbol", "Detail"], inc.map((i) => [
    timeStr(i.ts_ms), `<strong>${esc(i.kind)}</strong>`, esc(i.symbol || "—"),
    `<span class="mono" style="font-size:11px;word-break:break-all">${esc(typeof i.detail === "string" ? i.detail : JSON.stringify(i.detail)).slice(0, 180)}</span>`,
  ]), "No stream data-quality incidents recorded.");
}

function renderData() {
  const st = S.state;
  if (!st) return;
  const src = st.data_sources || [];
  $("#data-sources").innerHTML = table(
    ["Source", "Status", { label: "Latency", num: true }, "Last OK", "OK / Err", "Last error"],
    src.map((s) => [
      `<strong>${esc(s.source.replace(/_/g, " "))}</strong>`, badge(s.ok ? "OK" : "FAIL", s.ok ? "green" : "red"),
      `${fmt(s.latency_ms, 0)} ms`, s.last_ok_ms ? timeStr(s.last_ok_ms) : "—", `${s.ok_count} / ${s.error_count}`,
      `<span class="muted" style="font-size:11px">${esc(s.last_error || "—")}</span>`,
    ]), "No source requests yet. The first scan will populate this table."
  );
  const sf = st.safety || {};
  $("#data-safety").innerHTML = `
    <div class="kv">
      <span class="k">Live trading</span><span><span class="badge red">LOCKED</span> gate: Phase 19 + written human approval</span>
      <span class="k">Exchange keys loaded</span><span>${sf.exchange_keys_loaded ? "YES" : "No"}</span>
      <span class="k">Order placement</span><span>${sf.order_placement_enabled ? "ENABLED" : "Disabled"} (paper fills only)</span>
      <span class="k">Mode</span><span>${badge("PAPER", "cyan")} simulated account</span>
      <span class="k">Data access</span><span>Official Binance USD-M public WebSocket streams (aggregated L2 depth@100ms, aggTrade, markPrice@1s, bookTicker) + public read-only REST snapshots (Binance USD-M, Bybit, Deribit index, Binance spot)</span>
      <span class="k">Server binding</span><span>127.0.0.1 only (local machine)</span>
      <span class="k">LLM in decision path</span><span>No. LLM hook is offline-only and not configured.</span>
      <span class="k">App version</span><span>${esc(st.app.name)} · ${esc(st.app.version)} · uptime ${fmt(st.app.uptime_sec, 0)}s</span>
    </div>
    <div class="hint" style="margin-top:10px">${esc(sf.disclaimer || "")}</div>`;
  const cfg = st.config_public || {};
  const flat = [];
  Object.entries(cfg).forEach(([sec, obj]) => { Object.entries(obj || {}).forEach(([k, v]) => flat.push([`${sec}.${k}`, JSON.stringify(v)])); });
  $("#data-config").innerHTML = flat.map(([k, v]) => `<span class="k">${esc(k)}</span><span class="mono" style="word-break:break-all">${esc(v)}</span>`).join("");
  $("#data-scope").innerHTML = `
    <div class="chips" style="margin-bottom:10px"><span class="chip green">Built in this build</span><span class="chip amber">Partial</span><span class="chip">Planned</span></div>
    <ul class="clean">
      <li><strong>Built (Phase 2):</strong> WebSocket-first public market data over official Binance USD-M Futures routed public streams (public: depth@100ms + bookTicker; market: aggTrade + markPrice@1s), snapshot/diff L2 book reconstruction with official U/u/pu sync, gap invalidation + resync, microstructure features (spread, microprice, OBI, OFI, depth changes, gaps, update rate), trade flow (buy/sell volume, delta, CVD), Parquet + DuckDB storage with single writer/rotation/recovery/retention, deterministic replay (labelled REPLAY - NOT LIVE), explicit Data Quality states (CONNECTING/HEALTHY/DEGRADED/STALE/DISCONNECTED/INVALID) that block the council on non-HEALTHY feeds, data provenance on agent outputs.</li>
      <li><strong>Built (Phase 1):</strong> public REST market snapshots (Binance USD-M, Bybit, Deribit index, Binance spot), 35-agent registry, Signal Council, deterministic Risk Engine, paper broker with stops/targets, SQLite audit + ledger, backtest engine (next-bar-open, costs, stop-first, walk-forward folds, bootstrap Monte Carlo), challenge tracker, local FastAPI server, desktop UI.</li>
      <li><strong>Partial:</strong> footprint (aggTrade buy/sell/delta/CVD; no per-price footprint bins), liquidity/heatmap (walls, OBI, gaps and sweep proxy; no historical heatmap/replenishment), options/GEX (formulas tested, no live option chain), portfolio correlation groups, cross-exchange (REST only, no cross-exchange WebSocket feed).</li>
      <li><strong>Not built yet:</strong> L3 order-by-order data (not offered by these public feeds), liquidations/heatmap feeds, Hyperliquid and vendor data, ML model training/registry, model drift monitoring, exchange order execution, reconciliation, live trading (locked by design), Tauri packaging.</li>
      <li><strong>Labels:</strong> Terminal shows LIVE PUBLIC WS only when the stream is HEALTHY; otherwise it shows a STREAM OFF / REST snapshot fallback warning. Backtest results are historical simulations and replay output is labelled REPLAY - NOT LIVE — neither is live data.</li>
      <li><strong>Not done by design:</strong> no reverse engineering of paid software or private APIs, no paywall/WAF bypass, no unlicensed scraping, no 99.99% accuracy claims, no guaranteed $1M promise, no real orders, no trading API keys.</li>
    </ul>`;
  renderDataStream();
  const audits = st.recent_audits || [];
  $("#data-audit").innerHTML = table(["Time", "Kind", "Data"], audits.map((a) => [
    dateTimeStr(a.ts_ms), `<strong>${esc(a.kind)}</strong>`, `<span class="mono" style="font-size:11px;word-break:break-all">${esc(JSON.stringify(a.data).slice(0, 220))}</span>`,
  ]), "No audit entries yet.");
}

/* ------------------------------------------------------------------ reliability */
function renderReliability(r) {
  r = r || {};
  const sub = r.subsystems || {};
  const feat = (k, v, s = "") => `<div class="feat"><div class="k">${esc(k)}</div><div class="v">${v}</div>${s ? `<div class="s">${esc(s)}</div>` : ""}</div>`;
  const latRow = (label, l) => {
    l = l || {};
    return [label, l.count ? String(l.count) : "0", l.p50_ms != null ? `${fmt(l.p50_ms, 2)} ms` : "—",
      l.p95_ms != null ? `${fmt(l.p95_ms, 2)} ms` : "—", l.p99_ms != null ? `${fmt(l.p99_ms, 2)} ms` : "—"];
  };
  const overall = r.overall || "UNKNOWN";
  $("#rel-overall").innerHTML = `${badge(overall)} <span class="muted">${esc(r.label || "")}</span>`;
  $("#rel-stamp").textContent = r.error ? `report error: ${r.error}` : `evaluated ${timeStr(r.evaluated_at_ms)} · ${r.version || ""}`;
  const noteEl = $("#rel-note");
  if (noteEl) {
    if (r.error) noteEl.innerHTML = `<div class="banner red"><strong>Reliability report failed.</strong> ${esc(r.error)}</div>`;
    else if (overall === "UNHEALTHY") noteEl.innerHTML = `<div class="banner red"><strong>System UNHEALTHY.</strong> Dependent strategies force ABSTAIN / NO_TRADE. Blockers: ${esc((r.blockers || []).join(", ") || "—")}.</div>`;
    else if (overall === "DEGRADED") noteEl.innerHTML = `<div class="banner"><strong>System DEGRADED.</strong> ${esc((r.blockers || []).join(", ") || "a measurement is outside its normal band")}. Strategies may abstain.</div>`;
    else if (overall === "UNKNOWN") noteEl.innerHTML = `<div class="banner"><strong>System UNKNOWN.</strong> Required measurements are missing; this is not a healthy claim. ${esc((r.blockers || []).join(", ") || "")}</div>`;
    else noteEl.innerHTML = `<div class="banner"><strong>All required measurements are inside their thresholds.</strong> Reliability does not imply a trading edge.</div>`;
  }

  const conn = sub.connection || {};
  const dq = sub.data_quality || {};
  const book = sub.orderbook || {};
  const queue = sub.queue || {};
  const storage = sub.storage || {};
  const clock = sub.clock || {};
  const res = sub.resources || {};
  const tp = sub.throughput || {};
  $("#rel-subsystems").innerHTML = [
    feat("Connection", badge(conn.health || "UNKNOWN"), `${conn.state || "—"} · ${conn.reason || ""} · reconnects ${conn.reconnects ?? "—"}`),
    feat("Data quality", badge(dq.health || "UNKNOWN"), `${dq.status || "—"} · malformed ${(dq.totals || {}).malformed_messages ?? "—"}`),
    feat("Order books", badge(book.health || "UNKNOWN"), `${book.valid_symbols ?? 0}/${book.symbols ?? 0} VALID`),
    feat("Queue", badge(queue.health || "UNKNOWN"), `${queue.depth ?? "—"} / ${queue.capacity ?? "—"} (${queue.occupancy_pct ?? 0}%) · ${queue.reason || ""}`),
    feat("Storage", badge(storage.health || "UNKNOWN"), `${storage.status || "—"} · pending ${storage.pending_events ?? "—"} · ${(storage.files ?? "—")} files`),
    feat("Clock sync", badge(clock.health || "UNKNOWN"), `offset ${fmt(clock.offset_ms, 2)} ms ± ${fmt(clock.uncertainty_ms, 2)} ms · age ${fmt(clock.age_ms, 0)} ms`),
    feat("Throughput", `${fmt(tp.events_per_sec, 1)} ev/s`, `${fmt(tp.messages_per_sec, 1)} msg/s · sample ${fmt(tp.sample_interval_ms, 0)} ms`),
    feat("CPU / RAM", `${fmt(res.cpu_pct, 1)}% / ${fmt(res.ram_pct, 1)}%`, `RSS ${fmt(res.rss_mb, 1)} MB · disk free ${fmt(res.disk_free_mb, 0)} MB`),
  ].join("");

  const perBook = book.per_symbol || {};
  $("#rel-books").innerHTML = table(
    ["Symbol", "Book", "Update id", "Gaps", "Resyncs", { label: "Depth age ms", num: true }, "Reason"],
    Object.entries(perBook).map(([sym, b]) => [
      `<strong>${esc(sym)}</strong>`, badge(b.book_status || "—", b.book_status === "VALID" ? "green" : "red"),
      String(b.last_update_id ?? "—"), String(b.sequence_gaps ?? 0), String(b.resyncs ?? 0),
      fmt(b.depth_age_ms, 0), `<span class="muted" style="font-size:11px">${esc(b.reason || "—")}</span>`,
    ]), "No per-symbol book status (stream runtime not running)."
  );

  const acc = r.accounting || {};
  const counts = acc.counts || {};
  const lossReasons = acc.loss_reasons || [];
  $("#rel-ledger").innerHTML = `
    <div class="kv">
      <span class="k">Received</span><span>${counts.received ?? 0}</span>
      <span class="k">Queued</span><span>${counts.queued ?? 0}</span>
      <span class="k">Processed</span><span>${counts.processed ?? 0}</span>
      <span class="k">Persisted (write confirmed)</span><span>${counts.persisted ?? 0}</span>
      <span class="k">Rejected</span><span>${counts.rejected ?? 0}</span>
      <span class="k">Dropped</span><span>${counts.dropped ?? 0}</span>
    </div>
    <div class="hint">${esc(acc.boundary || "Counters since process start; bounded memory.")}</div>`;

  const lat = sub.latency || {};
  $("#rel-latency").innerHTML = table(
    ["Stage", { label: "Samples", num: true }, { label: "p50", num: true }, { label: "p95", num: true }, { label: "p99", num: true }],
    [
      latRow("Queue delay (local)", lat.queue_delay_ms),
      latRow("Processing (local)", lat.processing_ms),
      latRow("Feed (exchange → receive)", lat.feed_ms),
      latRow("Corrected one-way (estimate)", lat.corrected_one_way_ms),
      latRow("Storage write (batch)", lat.storage_write_ms),
      latRow("Event → storage write", lat.event_to_storage_ms),
    ], "No latency samples yet."
  );

  const conns = conn.connections || {};
  const connRows = Object.entries(conns).map(([name, c]) => [
    `<strong>${esc(name)}</strong>`, badge(c.state || "—", badgeKind(c.state)), badge(c.health || "UNKNOWN", badgeKind(c.health)),
    String(c.reconnects ?? 0), `${fmt(c.downtime_ms, 0)} ms`, fmt(c.message_age_ms, 0), `${c.stream_count ?? "—"} streams`,
    `<span class="muted" style="font-size:11px">${esc(c.last_error || "—")}</span>`,
  ]);
  const lifecycle = (conn.lifecycle || []).slice(0, 10).map((e) => [
    timeStr(e.ts_ms), `c${esc(e.connection)}`, `${esc(e.from)} → ${esc(e.to)}`, `<span class="muted" style="font-size:11px">${esc(e.reason || "—")}</span>`,
  ]);
  const jumps = ((r.clock_jumps || {}).events || []).slice(0, 5).map((j) => [
    timeStr(j.ts_ms), `<strong>CLOCK_JUMP</strong>`, `${fmt(j.from_ms, 2)} → ${fmt(j.to_ms, 2)} ms`,
  ]);
  $("#rel-conn").innerHTML = table(
    ["Route", "Socket", "Health", { label: "Reconnects", num: true }, { label: "Downtime", num: true }, { label: "Msg age ms", num: true }, "Streams", "Last error"],
    connRows, "No connection objects (stream runtime not running)."
  ) + `<div class="hint" style="margin:8px 0 4px">Lifecycle (latest)</div>` +
    table(["Time", "Route", "Transition", "Reason"], lifecycle, "No lifecycle transitions recorded.") +
    (jumps.length ? `<div class="hint" style="margin:8px 0 4px">Clock jumps</div>` + table(["Time", "Kind", "Offset change"], jumps, "") : "");

  $("#rel-loss").innerHTML = table(
    ["Stage", "Reason", "Type", "Symbol", { label: "Count", num: true }, "First", "Last"],
    lossReasons.map((x) => [esc(x.stage), `<strong>${esc(x.reason)}</strong>`, esc(x.event_type), esc(x.symbol),
      String(x.count ?? 0), timeStr(x.first_ts_ms), timeStr(x.last_ts_ms)]),
    "No dropped or rejected events recorded."
  );

  const rec = r.recovery || {};
  const incidents = ((S.state || {}).stream && ((S.state.stream.dq || {}).incidents || [])) || [];
  $("#rel-events").innerHTML = `
    <div class="kv">
      <span class="k">Books needing snapshot</span><span>${esc((rec.books_need_snapshot || []).join(", ") || "none")}</span>
      <span class="k">Storage tmp files removed</span><span>${rec.storage_tmp_removed ?? "—"}</span>
      <span class="k">Corrupt files quarantined</span><span>${rec.storage_corrupt_quarantined ?? "—"}</span>
      <span class="k">Clock jumps</span><span>${(r.clock_jumps || {}).jumps ?? 0}</span>
    </div>
    <div class="hint" style="margin-top:6px">${esc(rec.note || "")}</div>` +
    table(["Time", "Kind", "Symbol", "Detail"], incidents.slice(0, 12).map((i) => [
      timeStr(i.ts_ms), `<strong>${esc(i.kind)}</strong>`, esc(i.symbol || "—"),
      `<span class="mono" style="font-size:11px;word-break:break-all">${esc(typeof i.detail === "string" ? i.detail : JSON.stringify(i.detail)).slice(0, 140)}</span>`,
    ]), "No recent incidents.");
}

async function loadReliability() {
  try {
    const r = await api("/api/reliability");
    S.reliability = r;
    updatePhase16Banner(S.governance);
    if (S.view === "reliability") renderReliability(r);
    return r;
  } catch (e) {
    S.reliability = { overall: "UNKNOWN", label: "SYSTEM UNKNOWN", error: e.message, subsystems: {}, blockers: ["API_UNREACHABLE"] };
    if (S.view === "reliability") renderReliability(S.reliability);
    return null;
  }
}

/* ------------------------------------------------------------------ Phase 16 — Governance & Testnet */
async function loadGovernance() {
  try {
    const r = await api("/api/system/governance");
    S.governance = r;
    if (S.view === "governance") renderGovernance(r);
    updatePhase16Banner(r);
    return r;
  } catch (e) {
    S.governance = { live_authorized: "UNREACHABLE", error: e.message };
    if (S.view === "governance") renderGovernance(S.governance);
    return null;
  }
}

async function loadLeaderboards() {
  try {
    const r = await api("/api/research/leaderboards");
    S.leaderboards = r;
    if (S.view === "governance") renderLeaderboards(r);
    updatePhase16Banner(null);
    return r;
  } catch (e) {
    S.leaderboards = null;
    return null;
  }
}

async function loadValidation365d() {
  try {
    const r = await api("/api/research/validation_365d");
    S.validation365d = r;
    return r;
  } catch (e) {
    S.validation365d = null;
    return null;
  }
}

async function loadTestnetStatus() {
  try {
    const r = await api("/api/execution/testnet/status");
    S.testnet = r;
    if (S.view === "governance") renderTestnet(r);
    updatePhase16Banner(r);
    return r;
  } catch (e) {
    S.testnet = { mode: "UNKNOWN", error: e.message };
    return null;
  }
}

function updatePhase16Banner(gov) {
  const modeEl = $("#p16-mode");
  const ksEl = $("#p16-ks");
  if (modeEl) {
    if (gov && gov.testnet_mode) modeEl.textContent = gov.testnet_mode;
    else if (S.testnet && S.testnet.mode) modeEl.textContent = S.testnet.mode;
  }
  if (ksEl) {
    const ks = (gov && typeof gov.kill_switch_active !== "undefined") ? gov.kill_switch_active
      : (S.testnet ? S.testnet.kill_switch_active : null);
    ksEl.textContent = ks === null ? "—" : (ks ? "ACTIVE" : "inactive");
  }
  const wsEl = $("#p16-ws");
  if (wsEl) {
    const rel = S.reliability || null;
    const relLedger = (rel && rel.ledger) || (rel && rel.event_accounting) || null;
    const relRes = (rel && rel.resources) || null;
    const stStream = (S.state && S.state.stream) || S.stream || null;
    if (relLedger && relLedger.received != null) {
      const dr = relLedger.dropped != null ? relLedger.dropped : 0;
      const rss = (relRes && relRes.process_rss_mb != null) ? ` / ${fmt(relRes.process_rss_mb, 0)} MB` : "";
      wsEl.textContent = `${fmtCompact(relLedger.received)} ev / ${dr} drops${rss}`;
    } else if (stStream && (stStream.running || stStream.overall_status)) {
      const label = stStream.overall_status || (stStream.running ? "LIVE" : "OFF");
      const dr = stStream.dropped_events != null ? stStream.dropped_events : 0;
      const ev = stStream.events_received != null ? `${fmtCompact(stStream.events_received)} ev / `
        : ((stStream.counts && stStream.counts.received != null) ? `${fmtCompact(stStream.counts.received)} ev / ` : "");
      wsEl.textContent = `${label} · ${ev}${dr} drops`;
    } else {
      wsEl.textContent = "waiting for live stream…";
    }
  }
}

function renderGovernance(g) {
  const el = $("#gov-status");
  if (!el) return;
  const ks = (g && typeof g.kill_switch_active !== "undefined") ? g.kill_switch_active : (S.testnet ? S.testnet.kill_switch_active : false);
  el.innerHTML =
    '<span class="k">LIVE_AUTHORIZED</span><span class="v" style="color:#f85149;font-weight:700">UNREACHABLE</span>' +
    '<span class="k">PAPER_ELIGIBLE count</span><span>' + esc(String(g && g.paper_eligible_count != null ? g.paper_eligible_count : 0)) + '</span>' +
    '<span class="k">Testnet mode</span><span>' + esc((g && g.testnet_mode) || (S.testnet && S.testnet.mode) || "—") + '</span>' +
    '<span class="k">Kill switch</span><span>' + (ks ? "ACTIVE" : "inactive") + '</span>' +
    '<span class="k">Phase 15 verdict</span><span>' + esc((g && g.phase15_verdict) || "—") + '</span>' +
    '<span class="k">Phase 14.7 verdict</span><span>' + esc((g && g.phase14_7_verdict) || "—") + '</span>';
}

function renderLeaderboards(lb) {
  const el = $("#gov-leaderboard");
  if (!el) return;
  if (!lb) { el.innerHTML = '<div class="empty">No leaderboard data.</div>'; return; }
  let html = "";
  const renderPhase = (key, title) => {
    const p = lb[key];
    if (!p || !Array.isArray(p.leaderboard) || !p.leaderboard.length) return "";
    const rows = p.leaderboard.map((r) => [
      esc(r.strategy || r.name || "—"),
      esc(r.timeframe || r.tf || "—"),
      esc(r.exec_mode || r.mode || "—"),
      isNum(r.wf_profit_factor) ? fmt(r.wf_profit_factor, 3) : (isNum(r.wf_pf) ? fmt(r.wf_pf, 3) : "—"),
      isNum(r.holdout_profit_factor) ? fmt(r.holdout_profit_factor, 3) : (isNum(r.holdout_pf) ? fmt(r.holdout_pf, 3) : "—"),
      isNum(r.net_return_pct) ? fmt(r.net_return_pct, 3) : (isNum(r.net_pct) ? fmt(r.net_pct, 3) : "—"),
      (r.symbols_positive != null ? r.symbols_positive : (r.symbols_pos != null ? r.symbols_pos : "—")) + "/6",
      r.paper_eligible ? '<span class="badge ok">PAPER_ELIGIBLE</span>' : '<span class="badge">—</span>',
    ]);
    return '<div class="card-h"><h3>' + esc(title) + ' · ' + esc(p.verdict || "") + ' · ' + esc(String(p.eligible_count != null ? p.eligible_count : 0)) + '/' + esc(String(p.total_rows != null ? p.total_rows : 0)) + ' eligible</h3></div>' +
      table(["Strategy", "TF", "Exec", "WF PF", "Holdout PF", "Net %", "Sym+/6", "Eligible"], rows, "No rows.");
  };
  html += renderPhase("phase15", "Phase 15 (180d)");
  html += renderPhase("phase14_7", "Phase 14.7 (60d)");
  if (lb.ws_health) {
    const w = lb.ws_health;
    html += '<div class="hint" style="margin-top:8px">Phase 14.7 2m WS baseline: ' + esc(String(w.events_written)) + ' events / ' + esc(String(w.queue_drops)) + ' drops / ' + esc(String(w.process_rss_mb_peak)) + ' MB RSS peak</div>';
  }
  el.innerHTML = html || '<div class="empty">No leaderboard rows.</div>';
}

function renderTestnet(t) {
  const el = $("#gov-testnet");
  if (!el) return;
  const limits = (t && t.limits) || {};
  el.innerHTML =
    '<span class="k">Mode</span><span>' + esc((t && t.mode) || "—") + '</span>' +
    '<span class="k">Base URL</span><span class="mono" style="font-size:11px">' + esc((t && t.base_url) || "—") + '</span>' +
    '<span class="k">LIVE_AUTHORIZED</span><span style="color:#f85149;font-weight:700">UNREACHABLE</span>' +
    '<span class="k">Kill switch</span><span>' + (t && t.kill_switch_active ? "ACTIVE" : "inactive") + '</span>' +
    '<span class="k">Max order notional</span><span>$' + esc(String(limits.max_order_notional_usd != null ? limits.max_order_notional_usd : 100)) + '</span>' +
    '<span class="k">Max open positions</span><span>' + esc(String(limits.max_open_positions != null ? limits.max_open_positions : 5)) + '</span>' +
    '<span class="k">Daily loss breaker</span><span>' + esc(String(limits.max_daily_loss_pct != null ? limits.max_daily_loss_pct : 2)) + '%</span>' +
    '<span class="k">Open positions</span><span>' + esc(JSON.stringify((t && t.open_positions) || {})) + '</span>';
}

/* ------------------------------------------------------------------ Phase 17 — World Data & Harness */
async function loadWorldSnapshot() {
  try {
    const r = await api("/api/world/snapshot");
    S.world = r;
    if (S.view === "world") renderWorld(r);
    return r;
  } catch (e) {
    S.world = { symbols: {}, global: {}, error: e.message };
    if (S.view === "world") renderWorld(S.world);
    return null;
  }
}

function renderWorld(w) {
  const matrixEl = $("#world-matrix");
  if (matrixEl) {
    const syms = Object.keys((w && w.symbols) || {});
    if (!syms.length) { matrixEl.innerHTML = '<div class="empty">No world data.</div>'; }
    else {
      const rows = syms.map((s) => {
        const d = w.symbols[s] || {};
        const exs = ["binance", "bybit", "hyperliquid", "delta_india"].filter((ex) => d[ex]).map((ex) => {
          const ed = d[ex] || {};
          const px = ed.last != null ? fmtPrice(ed.last) : "—";
          const sp = ed.bid_ask_spread_bps != null ? `${fmt(ed.bid_ask_spread_bps, 2)} bps` : "—";
          const fr = ed.funding_rate != null ? `${fmt(Number(ed.funding_rate) * 100, 4)}%` : "—";
          return `<strong>${esc(ex)}</strong>: ${esc(px)} <span class="muted">(${esc(sp)} · f ${esc(fr)})</span>`;
        }).join(" · ");
        const m = d.microstructure || {};
        const micro = m.available
          ? ("skew " + esc(fmt(m.microprice_skew_bps, 3)) + " bps · queue " + esc(fmt(m.queue_imbalance, 3)) +
             " · OFI z " + esc(fmt(m.ofi_zscore, 2)) + " · " + esc(m.source || "l2"))
          : '<span class="muted">L2 unavailable</span>';
        return [esc(s), exs || '<span class="muted">—</span>', `<span class="mono">${esc(fmtBasis(d.basis_bps))}</span>`, micro];
      });
      matrixEl.innerHTML = table(["Symbol", "Per-exchange (price / spread / funding)", "Basis (bps)", "Microprice Skew / Queue Imbalance"], rows, "No data.");
    }
  }
  const g = (w && w.global) || {};
  const fgEl = $("#world-fg");
  if (fgEl) fgEl.textContent = (g.fear_greed_index != null ? g.fear_greed_index : "—") + " " + (g.fear_greed_classification || "");
  const domEl = $("#world-btc-dom");
  if (domEl) domEl.textContent = (g.btc_dominance != null ? g.btc_dominance : "—") + "%";
  const basisEl = $("#world-basis");
  if (basisEl) basisEl.textContent = "see matrix";
  const volEl = $("#world-volume");
  if (volEl) volEl.textContent = (g.market_cap != null ? g.market_cap : "—") + " (market cap)";
}

async function loadHarnessHistory() {
  try {
    const r = await api("/api/harness/history");
    S.harnessHistory = r;
    if (S.view === "harness") renderHarnessHistory(r);
    return r;
  } catch (e) {
    S.harnessHistory = null;
    return null;
  }
}

async function runHarnessEvaluation() {
  const statusEl = $("#harness-status");
  if (statusEl) statusEl.textContent = "Running…";
  try {
    const r = await api("/api/harness/evaluate");
    S.harnessResult = r;
    if (S.view === "harness") renderHarness(r);
    if (statusEl) statusEl.textContent = "Done.";
    return r;
  } catch (e) {
    if (statusEl) statusEl.textContent = "Error: " + e.message;
    return null;
  }
}

function renderHarness(r) {
  const scenEl = $("#harness-scenarios");
  if (scenEl) {
    const scenarios = (r && r.scenarios) || {};
    const rows = Object.keys(scenarios).map((k) => {
      const s = scenarios[k] || {};
      return [esc(k), esc(String(s.score != null ? s.score : "—")), esc(s.rationale || "")];
    });
    scenEl.innerHTML = table(["Scenario", "Score", "Rationale"], rows, "No scenarios.");
  }
  const decEl = $("#harness-decision");
  if (decEl) {
    const d = (r && r.llm_decision) || {};
    decEl.innerHTML =
      '<span class="k">Action</span><span>' + esc(d.action || "—") + '</span>' +
      '<span class="k">Symbol</span><span>' + esc(d.symbol || "—") + '</span>' +
      '<span class="k">Scenario</span><span>' + esc(d.scenario || "—") + '</span>' +
      '<span class="k">Confidence</span><span>' + esc(String(d.confidence != null ? d.confidence : "—")) + '</span>' +
      '<span class="k">Entry type</span><span>' + esc(d.entry_type || "—") + '</span>' +
      '<span class="k">Stop loss bps</span><span>' + esc(String(d.stop_loss_bps != null ? d.stop_loss_bps : "—")) + '</span>' +
      '<span class="k">Take profit bps</span><span>' + esc(String(d.take_profit_bps != null ? d.take_profit_bps : "—")) + '</span>' +
      '<span class="k">Rationale</span><span>' + esc(d.rationale || "") + '</span>' +
      '<span class="k">Microprice skew bps</span><span>' + esc((r && r.microstructure && r.microstructure.available) ? fmt(r.microstructure.microprice_skew_bps, 3) : "—") + '</span>' +
      '<span class="k">Queue imbalance</span><span>' + esc((r && r.microstructure && r.microstructure.available) ? fmt(r.microstructure.queue_imbalance, 3) : "—") + '</span>' +
      '<span class="k">LLM mode</span><span>' + esc((r && r.llm_status && r.llm_status.mode) || "—") + '</span>';
  }
  renderHarnessHistory(S.harnessHistory);
}

function renderHarnessHistory(h) {
  const el = $("#harness-history");
  if (!el) return;
  if (!h || !Array.isArray(h.decisions) || !h.decisions.length) { el.innerHTML = '<div class="empty">No decisions yet.</div>'; return; }
  const rows = h.decisions.slice(-20).reverse().map((d) => {
    const ld = d.llm_decision || {};
    return [esc(fmtEpoch(d.timestamp)), esc(d.symbol || "—"), esc(ld.action || "—"),
            esc(ld.scenario || "—"), esc(isNum(ld.confidence) ? fmt(ld.confidence, 2) : "—"),
            esc(ld.rationale || "")];
  });
  el.innerHTML = table(["Timestamp", "Symbol", "Action", "Scenario", "Confidence", "Rationale"], rows, "No decisions.");
}

/* ------------------------------------------------------------------ Phase 20 — LLM provider settings */
function _llmProviderById(id) {
  const providers = (S.llmSettings && S.llmSettings.providers) || [];
  return providers.find((p) => p.id === id) || providers[0] || null;
}

function updateLLMModels(providerId, selectedModel) {
  const sel = $("#llm-model");
  const baseEl = $("#llm-base-url");
  const p = _llmProviderById(providerId);
  if (!sel || !p) return;
  const presets = p.preset_models || [];
  const live = (S.llmModels && S.llmModels[providerId]) || null;
  const liveModels = (live && Array.isArray(live.models) && live.models.length) ? live.models : null;
  const models = liveModels || presets.map((m) => ({ id: m.id, label: m.label || m.id }));
  const want = selectedModel || "";
  sel.innerHTML = models.map((m) => {
    const id = m.id || m;
    const label = m.label || id;
    const tier = m.tier === "preferred" ? "★ " : "";
    return `<option value="${esc(id)}">${esc(tier + label)}</option>`;
  }).join("");
  if (!models.length) {
    sel.innerHTML = '<option value="">Custom model ID</option>';
  }
  if (want && !models.some((m) => (m.id || m) === want)) {
    sel.innerHTML += `<option value="${esc(want)}">${esc(want)} (custom)</option>`;
  }
  if (want) sel.value = want;
  else if (models.length) sel.value = models[0].id || models[0];
  if (baseEl && !baseEl.value) baseEl.value = p.base_url || "";
  const countEl = $("#llm-models-count");
  if (countEl) {
    if (live) {
      const label = (p.name || providerId).toUpperCase();
      countEl.textContent = `${label}: ${live.count || 0} models ${live.live ? "live" : "preset"}${live.cached ? " (cached)" : ""}`;
    } else {
      countEl.textContent = `${(p.name || providerId).toUpperCase()}: ${presets.length} preset models`;
    }
  }
}

async function refreshLiveModels(providerId, selectedModel) {
  const pid = providerId || (($("#llm-provider") || {}).value) || "nvidia";
  const countEl = $("#llm-models-count");
  if (countEl) countEl.textContent = "loading live models…";
  try {
    const r = await api(`/api/settings/llm/models?provider=${encodeURIComponent(pid)}`);
    S.llmModels = S.llmModels || {};
    S.llmModels[pid] = r;
    const curProv = (($("#llm-provider") || {}).value) || pid;
    if (curProv === pid) updateLLMModels(pid, selectedModel || (($("#llm-model") || {}).value) || "");
    return r;
  } catch (e) {
    if (countEl) countEl.textContent = "model discovery failed: " + e.message;
    return null;
  }
}

async function verifyAllProviders() {
  const statusEl = $("#llm-status");
  if (statusEl) statusEl.textContent = "Verifying saved providers (live)…";
  try {
    const r = await api("/api/settings/llm/verify-all", { method: "POST", body: {} });
    const parts = (r.providers || []).map((p) => {
      if (p.ok) return `${p.provider}: OK (${p.verified_model}, ${p.working_models_count} models, ${p.latency_ms} ms)`;
      return `${p.provider}: FAILED (${p.error || "unknown"})`;
    });
    if (statusEl) statusEl.textContent = parts.join(" · ") + (r.active_default_updated ? ` · active default updated to ${r.active_model}` : "");
    showToast(r.ok ? "Provider verification complete" : "Provider verification found failures", r.ok ? "ok" : "err");
    if (r.active_default_updated) {
      await loadLLMSettings();
    }
    return r;
  } catch (e) {
    if (statusEl) statusEl.textContent = "Verify failed: " + e.message;
    showToast("Verify all failed: " + e.message, "err");
    return null;
  }
}

function renderLLMSettings(cfg) {
  if (!cfg) return;
  const provEl = $("#llm-provider");
  if (!provEl) return;
  const providers = cfg.providers || [];
  provEl.innerHTML = providers.map((p) => `<option value="${esc(p.id)}">${esc(p.label || p.name || p.id)}</option>`).join("");
  provEl.value = cfg.active_provider || (providers[0] && providers[0].id) || "nvidia";
  updateLLMModels(provEl.value, cfg.active_model || "");
  refreshLiveModels(provEl.value, cfg.active_model || "");
  const baseEl = $("#llm-base-url");
  if (baseEl) baseEl.value = cfg.base_url || "";
  const customEl = $("#llm-custom-model");
  if (customEl) customEl.value = "";
  const keyEl = $("#llm-api-key");
  if (keyEl) keyEl.value = "";
  const ks = $("#llm-key-status");
  if (ks) {
    ks.innerHTML = cfg.has_key
      ? `Saved key: <span class="mono">${esc(cfg.key_masked || "****")}</span> · provider <strong>${esc(cfg.active_provider_name || cfg.active_provider)}</strong> · model <span class="mono">${esc(cfg.active_model || "—")}</span> · secret stored only in gitignored config/local_secrets.json`
      : `No API key saved for <strong>${esc(cfg.active_provider_name || cfg.active_provider)}</strong>. The brain uses the deterministic Quant Synthesizer until a key is saved.`;
  }
  updateSystemBadge();
}

async function loadLLMSettings() {
  try {
    const r = await api("/api/settings/llm");
    S.llmSettings = r;
    renderLLMSettings(r);
    return r;
  } catch (e) {
    return null;
  }
}

async function saveLLMSettings() {
  const statusEl = $("#llm-status");
  const provider = ($("#llm-provider") || {}).value || "nvidia";
  const customModel = (($("#llm-custom-model") || {}).value || "").trim();
  const model = customModel || (($("#llm-model") || {}).value || "");
  const baseUrl = (($("#llm-base-url") || {}).value || "").trim();
  const apiKey = (($("#llm-api-key") || {}).value || "").trim();
  if (statusEl) statusEl.textContent = "Saving…";
  try {
    const body = { provider, model, base_url: baseUrl };
    if (apiKey) body.api_key = apiKey;
    const r = await api("/api/settings/llm", { method: "POST", body });
    S.llmSettings = r;
    renderLLMSettings(r);
    if (statusEl) statusEl.textContent = "Saved." + (r.has_key ? " Key saved (" + (r.key_masked || "****") + ")." : " No key set.");
    showToast("LLM settings saved.", "ok");
    return r;
  } catch (e) {
    if (statusEl) statusEl.textContent = "Save failed: " + e.message;
    showToast("LLM save failed: " + e.message, "err");
    return null;
  }
}

async function testLLMSettings() {
  const statusEl = $("#llm-status");
  const provider = ($("#llm-provider") || {}).value || "nvidia";
  const customModel = (($("#llm-custom-model") || {}).value || "").trim();
  const model = customModel || (($("#llm-model") || {}).value || "");
  const baseUrl = (($("#llm-base-url") || {}).value || "").trim();
  const apiKey = (($("#llm-api-key") || {}).value || "").trim();
  if (statusEl) statusEl.textContent = "Testing connection…";
  try {
    const body = { provider, model, base_url: baseUrl };
    if (apiKey) body.api_key = apiKey;
    const r = await api("/api/settings/llm/test", { method: "POST", body });
    if (statusEl) {
      statusEl.textContent = r.ok
        ? `Connected · ${r.latency_ms} ms · ${r.model}${r.reply_preview ? " · reply: " + r.reply_preview : ""}`
        : `Failed: ${r.error || "unknown error"}`;
    }
    showToast(r.ok ? "LLM connection OK" : ("LLM test failed: " + (r.error || "unknown")), r.ok ? "ok" : "err");
    return r;
  } catch (e) {
    if (statusEl) statusEl.textContent = "Test failed: " + e.message;
    showToast("LLM test failed: " + e.message, "err");
    return null;
  }
}

/* ------------------------------------------------------------------ Phase 21 — exchange, risk & mode control */
function updateSystemBadge() {
  const llmBadge = $("#badge-llm");
  if (llmBadge && S.llmSettings) {
    const p = S.llmSettings.active_provider_name || S.llmSettings.active_provider || "—";
    llmBadge.textContent = `LLM: ${p} / ${S.llmSettings.active_model || "—"}`;
  }
  const modeBadge = $("#badge-mode");
  if (modeBadge && S.exchangeSettings) {
    const modeTxt = S.exchangeSettings.active_mode || S.exchangeSettings.mode || "SHADOW_DRY_RUN";
    const venueTxt = S.exchangeSettings.active_exchange || S.exchangeSettings.default_exchange || "delta_india";
    const profTxt = S.exchangeSettings.active_profile || S.exchangeSettings.profile || "BALANCED";
    modeBadge.textContent = `MODE: ${modeTxt} · ${venueTxt} · ${profTxt}`;
    modeBadge.className = "badge " + ((S.exchangeSettings.mode === "LIVE_ARMED") ? "red" : (S.exchangeSettings.mode === "BINANCE_TESTNET" ? "amber" : "green"));
  }
  const playbookBadge = $("#badge-playbook");
  if (playbookBadge) playbookBadge.textContent = "PLAYBOOK: trend_breakout_4h_1d (1d) + Live OFI/Microprice";
}

function toggleLiveConfirm() {
  const modeEl = $("#ex-mode");
  const warn = $("#ex-live-warning");
  if (!modeEl || !warn) return;
  warn.style.display = modeEl.value === "LIVE_ARMED" ? "block" : "none";
}

function renderExchangeSettings(cfg) {
  if (!cfg) return;
  const modeEl = $("#ex-mode");
  if (modeEl) modeEl.value = cfg.active_mode || cfg.mode || "SHADOW_DRY_RUN";
  const venueEl = $("#ex-venue");
  if (venueEl) venueEl.value = cfg.active_exchange || cfg.default_exchange || "delta_india";
  const profEl = $("#risk-profile");
  if (profEl) profEl.value = cfg.active_profile || cfg.profile || "BALANCED";
  toggleLiveConfirm();
  const risk = cfg.risk || cfg.limits || {};
  const set = (sel, v) => { const el = $(sel); if (el && v !== null && v !== undefined) el.value = v; };
  set("#risk-max-notional", risk.max_order_notional_usd);
  set("#risk-max-leverage", risk.max_leverage);
  set("#risk-max-daily-loss", risk.max_daily_loss_pct);
  set("#risk-max-open-positions", risk.max_open_positions);
  ["#ex-testnet-key", "#ex-testnet-secret", "#ex-live-key", "#ex-live-secret", "#ex-bybit-key", "#ex-bybit-secret", "#ex-delta-testnet-key", "#ex-delta-testnet-secret", "#ex-delta-live-key", "#ex-delta-live-secret", "#ex-confirm"].forEach((s) => { const el = $(s); if (el) el.value = ""; });
  const modeStatus = $("#ex-mode-status");
  if (modeStatus) modeStatus.textContent = (cfg.kill_switch_active ? "Kill-switch ACTIVE · " : "") + "Active mode: " + (cfg.active_mode || cfg.mode || "SHADOW_DRY_RUN") + " · Venue: " + (cfg.active_exchange || "delta_india") + " · Profile: " + (cfg.active_profile || "BALANCED");
  const ks = $("#ex-key-status");
  if (ks) {
    const m = cfg.masked_keys || {};
    ks.innerHTML =
      `Delta Testnet keys: <strong>${cfg.has_delta_testnet_keys ? "SAVED" : "NONE"}</strong>` + (m.delta_testnet_api_key_masked ? ` (<span class="mono">${esc(m.delta_testnet_api_key_masked)}</span>)` : "") +
      ` · Delta Live keys: <strong>${cfg.has_delta_live_keys ? "SAVED" : "NONE"}</strong>` + (m.delta_live_api_key_masked ? ` (<span class="mono">${esc(m.delta_live_api_key_masked)}</span>)` : "") +
      ` · Binance Testnet keys: <strong>${cfg.has_testnet_keys ? "SAVED" : "NONE"}</strong>` + (m.binance_testnet_api_key_masked ? ` (<span class="mono">${esc(m.binance_testnet_api_key_masked)}</span>)` : "") +
      ` · Binance Live keys: <strong>${cfg.has_binance_live_keys ? "SAVED" : "NONE"}</strong>` +
      ` · Bybit keys: <strong>${cfg.has_bybit_keys ? "SAVED" : "NONE"}</strong> · stored only in gitignored config/local_secrets.json`;
  }
  updateSystemBadge();
}

async function loadExchangeSettings() {
  try {
    const r = await api("/api/settings/exchange");
    S.exchangeSettings = r;
    renderExchangeSettings(r);
    return r;
  } catch (e) {
    return null;
  }
}

function _exchangeKeyBody() {
  const body = {};
  const map = {
    binance_testnet_api_key: "#ex-testnet-key",
    binance_testnet_api_secret: "#ex-testnet-secret",
    binance_live_api_key: "#ex-live-key",
    binance_live_api_secret: "#ex-live-secret",
    bybit_api_key: "#ex-bybit-key",
    bybit_api_secret: "#ex-bybit-secret",
    delta_testnet_api_key: "#ex-delta-testnet-key",
    delta_testnet_api_secret: "#ex-delta-testnet-secret",
    delta_live_api_key: "#ex-delta-live-key",
    delta_live_api_secret: "#ex-delta-live-secret",
  };
  Object.keys(map).forEach((k) => {
    const v = (($(map[k]) || {}).value || "").trim();
    if (v) body[k] = v;
  });
  return body;
}

async function saveExchangeSettings() {
  const statusEl = $("#ex-status");
  const mode = ($("#ex-mode") || {}).value || "SHADOW_DRY_RUN";
  const body = _exchangeKeyBody();
  body.mode = mode;
  const venue = ($("#ex-venue") || {}).value;
  if (venue) body.active_exchange = venue;
  const prof = ($("#risk-profile") || {}).value;
  if (prof) body.risk_profile = prof;
  if (mode === "LIVE_ARMED") {
    body.confirm_phrase = (($("#ex-confirm") || {}).value || "").trim();
  }
  if (statusEl) statusEl.textContent = "Saving…";
  try {
    const r = await api("/api/settings/exchange", { method: "POST", body });
    S.exchangeSettings = r;
    renderExchangeSettings(r);
    if (statusEl) statusEl.textContent = "Saved. Mode: " + (r.active_mode || r.mode);
    showToast("Exchange settings saved.", "ok");
    return r;
  } catch (e) {
    if (statusEl) statusEl.textContent = "Save failed: " + e.message;
    showToast("Exchange save failed: " + e.message, "err");
    return null;
  }
}

async function saveRiskLimits() {
  const statusEl = $("#ex-status");
  const num = (sel) => { const v = parseFloat(($(sel) || {}).value); return isNum(v) ? v : undefined; };
  const body = {
    max_order_notional_usd: num("#risk-max-notional"),
    max_leverage: num("#risk-max-leverage"),
    max_daily_loss_pct: num("#risk-max-daily-loss"),
    max_open_positions: num("#risk-max-open-positions"),
  };
  const prof = ($("#risk-profile") || {}).value;
  if (prof) body.risk_profile = prof;
  if (statusEl) statusEl.textContent = "Saving risk limits…";
  try {
    const r = await api("/api/settings/exchange", { method: "POST", body });
    S.exchangeSettings = r;
    renderExchangeSettings(r);
    if (statusEl) statusEl.textContent = "Risk limits saved.";
    showToast("Risk limits saved.", "ok");
    return r;
  } catch (e) {
    if (statusEl) statusEl.textContent = "Risk save failed: " + e.message;
    showToast("Risk save failed: " + e.message, "err");
    return null;
  }
}

async function testExchangeConnection() {
  const statusEl = $("#ex-status");
  const mode = ($("#ex-mode") || {}).value || "SHADOW_DRY_RUN";
  if (statusEl) statusEl.textContent = "Testing exchange connection…";
  try {
    const r = await api("/api/settings/exchange/test", { method: "POST", body: { mode } });
    if (statusEl) {
      if (r.ok) {
        const bs = r.balance_summary ? " · " + JSON.stringify(r.balance_summary) : "";
        statusEl.textContent = `Connected · ${r.mode} · ${r.latency_ms} ms${bs}`;
      } else {
        statusEl.textContent = `Failed: ${r.error || "unknown error"}`;
      }
    }
    showToast(r.ok ? "Exchange connection OK" : ("Exchange test failed: " + (r.error || "unknown")), r.ok ? "ok" : "err");
    return r;
  } catch (e) {
    if (statusEl) statusEl.textContent = "Test failed: " + e.message;
    showToast("Exchange test failed: " + e.message, "err");
    return null;
  }
}

/* ------------------------------------------------------------------ autopilot control panel */
async function loadAutopilotStatus() {
  try {
    const r = await api("/api/autopilot/status");
    S.autopilotStatus = r;
    if (S.view === "autopilot") renderAutopilot(r);
    return r;
  } catch (e) {
    S.autopilotStatus = null;
    return null;
  }
}

async function autopilotStart() {
  const statusEl = $("#autopilot-status");
  if (statusEl) statusEl.textContent = "Starting…";
  try {
    const r = await api("/api/autopilot/start", { method: "POST", body: { interval_seconds: 60, min_confidence: 0.65 } });
    if (statusEl) statusEl.textContent = "Running.";
    await loadAutopilotStatus();
    startAutopilotPolling();
  } catch (e) {
    if (statusEl) statusEl.textContent = "Error: " + e.message;
  }
}

async function autopilotStop() {
  const statusEl = $("#autopilot-status");
  if (statusEl) statusEl.textContent = "Stopping…";
  try {
    await api("/api/autopilot/stop", { method: "POST" });
    if (statusEl) statusEl.textContent = "Stopped.";
    stopAutopilotPolling();
    await loadAutopilotStatus();
  } catch (e) {
    if (statusEl) statusEl.textContent = "Error: " + e.message;
  }
}

async function autopilotTick() {
  const statusEl = $("#autopilot-status");
  if (statusEl) statusEl.textContent = "Running cycle…";
  try {
    const r = await api("/api/autopilot/tick", { method: "POST" });
    if (statusEl) statusEl.textContent = "Cycle " + (r && r.cycle ? r.cycle : "") + " done.";
    await loadAutopilotStatus();
  } catch (e) {
    if (statusEl) statusEl.textContent = "Error: " + e.message;
  }
}

function renderAutopilot(r) {
  const d = r || {};
  const startBtn = $("#autopilot-start");
  const stopBtn = $("#autopilot-stop");
  if (startBtn) startBtn.disabled = Boolean(d.running);
  if (stopBtn) stopBtn.disabled = !Boolean(d.running);
  const liveEl = $("#autopilot-live");
  if (liveEl) {
    liveEl.innerHTML =
      '<span class="k">Running</span><span>' + (d.running ? badge("RUNNING", "green") : badge("STOPPED", "gray")) + '</span>' +
      '<span class="k">Mode</span><span>' + esc(d.mode || "—") + '</span>' +
      '<span class="k">Interval (s)</span><span>' + esc(String(d.interval_seconds != null ? d.interval_seconds : "—")) + '</span>' +
      '<span class="k">Cycle count</span><span>' + esc(String(d.cycle_count != null ? d.cycle_count : "—")) + '</span>' +
      '<span class="k">Min confidence</span><span>' + esc(isNum(d.min_confidence) ? fmt(d.min_confidence, 2) : "—") + '</span>' +
      '<span class="k">Realized PnL</span><span>' + esc(isNum(d.realized_pnl) ? fmtSignUsd(d.realized_pnl, 4) : "—") + '</span>' +
      '<span class="k">Unrealized PnL</span><span>' + esc(isNum(d.unrealized_pnl) ? fmtSignUsd(d.unrealized_pnl, 4) : "—") + '</span>' +
      '<span class="k">Open positions</span><span>' + esc(String(Object.keys(d.open_positions || {}).length)) + '</span>' +
      '<span class="k">Last tick</span><span>' + esc(fmtEpoch(d.last_tick_ts)) + '</span>' +
      '<span class="k">Last error</span><span>' + esc(d.last_error || "—") + '</span>';
  }
  const posEl = $("#autopilot-positions");
  const posCount = $("#autopilot-pos-count");
  if (posEl) {
    const positions = (r && r.open_positions) || {};
    const rows = Object.keys(positions).map((k) => {
      const p = positions[k] || {};
      return [esc(k), esc(p.side || "—"), esc(String(p.quantity != null ? p.quantity : "—")),
              esc(isNum(p.entry_price) ? fmtPrice(p.entry_price) : "—"),
              esc(isNum(p.stop_loss) ? fmtPrice(p.stop_loss) : "—"),
              esc(isNum(p.take_profit) ? fmtPrice(p.take_profit) : "—"),
              esc(isNum(p.trailing_stop) ? fmtPrice(p.trailing_stop) : "—")];
    });
    if (posCount) posCount.textContent = Object.keys(positions).length + " open";
    posEl.innerHTML = table(["Symbol", "Side", "Qty", "Entry", "SL", "TP", "Trail"], rows, "No open positions.");
  }
  const feedEl = $("#autopilot-feed");
  if (feedEl) {
    const events = (r && r.recent_events) || [];
    const rows = events.slice(-50).reverse().map((e) => {
      return [esc(fmtEpoch(e.ts_ms || e.timestamp)), esc(e.type || "—"), esc(e.symbol || "—"),
              esc(e.side || e.action || "—"), esc(isNum(e.confidence) ? fmt(e.confidence, 2) : "—"),
              esc(e.reason || e.scenario || (isNum(e.fill_price) ? fmtPrice(e.fill_price) : "—"))];
    });
    feedEl.innerHTML = table(["Time", "Type", "Symbol", "Side/Action", "Conf", "Detail"], rows, "No events yet.");
  }
}

let autopilotPollTimer = null;
function startAutopilotPolling() {
  if (autopilotPollTimer) return;
  autopilotPollTimer = setInterval(async () => {
    if (S.view === "autopilot") await loadAutopilotStatus();
  }, 5000);
}
function stopAutopilotPolling() {
  if (autopilotPollTimer) { clearInterval(autopilotPollTimer); autopilotPollTimer = null; }
}

/* ------------------------------------------------------------------ navigation & polling */
function renderCurrent() {
  switch (S.view) {
    case "dashboard": renderDashboard(); break;
    case "paper": renderPaper(); break;
    case "risk": renderRisk(); break;
    case "data": renderData(); break;
    case "reliability": renderReliability(S.reliability); break;
    case "governance": renderGovernance(S.governance); if (S.leaderboards) renderLeaderboards(S.leaderboards); if (S.testnet) renderTestnet(S.testnet); break;
    case "world": renderWorld(S.world); break;
    case "harness": renderHarness(S.harnessResult); break;
    case "autopilot": renderAutopilot(S.autopilotStatus); break;
    case "swarm": if (S.cached) renderSwarm(); break;
    default: break;
  }
}

function setView(view) {
  if (!VIEWS[view]) view = "dashboard";
  S.view = view;
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
  if (location.hash !== `#${view}`) history.replaceState(null, "", `#${view}`);
  updateChrome();
  if (view === "dashboard" || view === "paper" || view === "risk" || view === "data") renderCurrent();
  if (view === "reliability") { if (S.reliability) renderReliability(S.reliability); loadReliability(); }
  if (view === "governance") { if (S.governance) renderGovernance(S.governance); if (S.leaderboards) renderLeaderboards(S.leaderboards); if (S.testnet) renderTestnet(S.testnet); loadGovernance(); loadLeaderboards(); loadValidation365d(); loadTestnetStatus(); }
  if (view === "world") { if (S.world) renderWorld(S.world); loadWorldSnapshot(); loadWorldTop15(false); loadSignalsV2Catalog(); }
  if (view === "harness") { if (S.harnessResult) renderHarness(S.harnessResult); loadHarnessHistory(); loadLLMSettings(); loadExchangeSettings(); loadHarnessTools(); }
  if (view === "autopilot") { if (S.autopilotStatus) renderAutopilot(S.autopilotStatus); loadAutopilotStatus(); startAutopilotPolling(); }
  if (view === "terminal") { loadMarket(false); loadStream(); }
  if (view === "swarm") loadCached();
  if (view === "research") loadResearch();
  if (view === "arena") loadChallenge();
  $("main").scrollTop = 0;
}

async function refreshState(silent = true) {
  try {
    const st = await api("/api/state");
    const first = !S.state;
    S.state = st;
    if (first) populateSymbols();
    updateChrome();
    renderCurrent();
    if (S.view === "swarm" && S.cached && S.cachedScan !== st.scan.count && $("#swarm-symbol").value === S.cached.symbol) {
      S.cachedScan = st.scan.count;
    }
    return st;
  } catch (e) {
    if (!silent) showToast(`Backend unreachable: ${e.message}`, "err");
    return null;
  }
}

async function onScanNow() {
  const btn = $("#btn-scan");
  btn.disabled = true;
  btn.textContent = "Scanning…";
  try {
    const r = await api("/api/scan", { method: "POST" });
    showToast(`Scan complete in ${fmt(r.duration_ms, 0)} ms${r.errors && r.errors.length ? ` · ${r.errors.length} warning(s)` : ""}`, r.errors && r.errors.length ? "" : "ok");
    await refreshState(true);
    if (S.view === "terminal") loadMarket(false);
    if (S.view === "swarm") loadCached();
  } catch (e) {
    showToast(`Scan failed: ${e.message}`, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Scan now";
  }
}

async function onKill(active) {
  if (active) {
    if (!confirm("Activate the kill switch? All open PAPER positions will be closed immediately and new entries will be blocked until you reset it.")) return;
  }
  try {
    const r = await api("/api/kill-switch", { method: "POST", body: { active } });
    if (r.ok) showToast(active ? `Kill switch active. Closed ${r.closed_trades.length} paper position(s).` : "Kill switch reset.", active ? "" : "ok");
    else showToast(r.error || "Kill switch action failed.", "err");
    await refreshState(true);
  } catch (e) {
    showToast(`Kill switch failed: ${e.message}`, "err");
  }
}

function bindEvents() {
  $("#nav").addEventListener("click", (ev) => {
    const btn = ev.target.closest(".nav-item");
    if (btn && btn.dataset.view) setView(btn.dataset.view);
  });
  $("#btn-scan").addEventListener("click", onScanNow);
  $("#btn-kill").addEventListener("click", () => onKill(!(S.state && S.state.account && S.state.account.kill_switch)));

  // terminal
  $("#term-refresh").addEventListener("click", () => loadMarket(true));
  $("#term-symbol").addEventListener("change", () => { loadMarket(false); loadStream(); });
  $("#term-interval").addEventListener("change", () => loadMarket(false));
  $("#term-bars").addEventListener("change", () => { if (S.analysis) renderTerminal(S.analysis); });
  $("#term-review").addEventListener("click", generateReview);

  // swarm
  $("#swarm-refresh").addEventListener("click", loadCached);
  $("#swarm-symbol").addEventListener("change", loadCached);

  // lab
  $("#lab-form").addEventListener("submit", runBacktest);

  // research
  $("#res-run").addEventListener("click", loadResearch);
  $("#res-symbol").addEventListener("change", loadResearch);
  $("#res-interval").addEventListener("change", loadResearch);

  // paper
  $("#paper-auto").addEventListener("change", async (ev) => {
    const enabled = ev.target.checked;
    try {
      await api("/api/auto-trade", { method: "POST", body: { enabled } });
      showToast(`Paper auto-trade ${enabled ? "enabled" : "disabled"}.`, "ok");
      refreshState(true);
    } catch (e) {
      showToast(`Could not change auto-trade: ${e.message}`, "err");
      ev.target.checked = !enabled;
    }
  });
  $("#paper-reset").addEventListener("click", async () => {
    const val = parseFloat($("#paper-start").value);
    if (!isNum(val) || val <= 0.5) { showToast("Enter a starting equity above $0.50.", "err"); return; }
    if (!confirm(`Reset the paper account to $${val.toFixed(2)}? All paper positions, trades and history in the paper state will be cleared.`)) return;
    try {
      await api("/api/paper/reset", { method: "POST", body: { starting_equity: val } });
      showToast("Paper account reset.", "ok");
      refreshState(true);
    } catch (e) {
      showToast(`Reset failed: ${e.message}`, "err");
    }
  });
  $("#paper-positions").addEventListener("click", async (ev) => {
    const btn = ev.target.closest("button[data-close]");
    if (!btn) return;
    if (!confirm("Close this paper position at the current mark price?")) return;
    try {
      const r = await api("/api/paper/close", { method: "POST", body: { position_id: btn.dataset.close } });
      if (r.ok) showToast(`Paper position closed (${r.trade ? r.trade.exit_reason : "done"}).`, "ok");
      else showToast(r.error || "Close failed.", "err");
      refreshState(true);
    } catch (e) {
      showToast(`Close failed: ${e.message}`, "err");
    }
  });

  // risk
  $("#risk-kill-on").addEventListener("click", () => onKill(true));
  $("#risk-kill-off").addEventListener("click", () => onKill(false));

  // reliability
  $("#rel-refresh").addEventListener("click", () => loadReliability());

  // governance / testnet
  const govKillOn = $("#gov-kill-on");
  if (govKillOn) govKillOn.addEventListener("click", async () => {
    try { await api("/api/execution/testnet/kill-switch", { method: "POST", body: { active: true } }); showToast("Testnet kill switch activated.", ""); loadTestnetStatus(); loadGovernance(); } catch (e) { showToast("Kill switch failed: " + e.message, "err"); }
  });
  const govKillOff = $("#gov-kill-off");
  if (govKillOff) govKillOff.addEventListener("click", async () => {
    try { await api("/api/execution/testnet/kill-switch", { method: "POST", body: { active: false } }); showToast("Testnet kill switch reset.", "ok"); loadTestnetStatus(); loadGovernance(); } catch (e) { showToast("Reset failed: " + e.message, "err"); }
  });
  const govDryRun = $("#gov-dryrun");
  if (govDryRun) govDryRun.addEventListener("click", async () => {
    const resEl = $("#gov-dryrun-result");
    try {
      const r = await api("/api/execution/testnet/dry-run-order", { method: "POST", body: { symbol: "BTCUSDT", side: "BUY", order_type: "MARKET", quantity: 0.001, price: 50000.0 } });
      if (resEl) resEl.textContent = r.ok ? ("Order " + (r.order_id || "") + " " + (r.status || "")) : (r.reason || r.error || "failed");
      showToast(r.ok ? "Dry-run order filled." : (r.reason || "Order rejected"), r.ok ? "ok" : "");
      loadTestnetStatus();
    } catch (e) { if (resEl) resEl.textContent = e.message; showToast("Dry-run failed: " + e.message, "err"); }
  });
  const harnessRun = $("#harness-run");
  if (harnessRun) harnessRun.addEventListener("click", async () => {
    await runHarnessEvaluation();
  });

  const llmProvider = $("#llm-provider");
  if (llmProvider) llmProvider.addEventListener("change", () => {
    updateLLMModels(llmProvider.value, "");
    refreshLiveModels(llmProvider.value, "");
    const ks = $("#llm-key-status");
    if (ks) ks.textContent = "Provider changed. Save to keep this selection; paste a key if needed.";
  });
  const llmRefresh = $("#llm-refresh-models");
  if (llmRefresh) llmRefresh.addEventListener("click", async () => {
    const r = await refreshLiveModels((($("#llm-provider") || {}).value) || "nvidia", (($("#llm-model") || {}).value) || "");
    if (r) showToast(`Live models: ${r.count} from ${r.provider} (${r.source})`, r.ok ? "ok" : "err");
  });
  const llmVerifyAll = $("#llm-verify-all");
  if (llmVerifyAll) llmVerifyAll.addEventListener("click", async () => { await verifyAllProviders(); });
  const llmModel = $("#llm-model");
  if (llmModel) llmModel.addEventListener("change", () => {
    const c = $("#llm-custom-model");
    if (c) c.value = "";
  });
  const llmSave = $("#llm-save");
  if (llmSave) llmSave.addEventListener("click", async () => { await saveLLMSettings(); });
  const llmTest = $("#llm-test");
  if (llmTest) llmTest.addEventListener("click", async () => { await testLLMSettings(); });

  const exMode = $("#ex-mode");
  if (exMode) exMode.addEventListener("change", toggleLiveConfirm);
  const exSave = $("#ex-save");
  if (exSave) exSave.addEventListener("click", async () => { await saveExchangeSettings(); });
  const exRiskSave = $("#ex-risk-save");
  if (exRiskSave) exRiskSave.addEventListener("click", async () => { await saveRiskLimits(); });
  const exTest = $("#ex-test");
  if (exTest) exTest.addEventListener("click", async () => { await testExchangeConnection(); });

  // Auto-Pilot Harness buttons
  const apStart = $("#autopilot-start");
  if (apStart) apStart.addEventListener("click", async () => {
    await autopilotStart();
  });
  const apStop = $("#autopilot-stop");
  if (apStop) apStop.addEventListener("click", async () => {
    await autopilotStop();
  });
  const apTick = $("#autopilot-tick");
  if (apTick) apTick.addEventListener("click", async () => {
    await autopilotTick();
  });

  // Phase 24 — Challenge Math Lab, Top 15 L1/L2 Matrix, Clean-Room Tools
  const chBtn = $("#ch-analyze-btn");
  if (chBtn) chBtn.addEventListener("click", () => analyzeChallengeLab());
  const chP1k = $("#ch-preset-1k");
  if (chP1k) chP1k.addEventListener("click", () => applyChallengePreset("1k_40x"));
  const chP1kOpt = $("#ch-preset-1k-opt");
  if (chP1kOpt) chP1kOpt.addEventListener("click", () => applyChallengePreset("1k_40x_opt"));
  const chP5k = $("#ch-preset-5k");
  if (chP5k) chP5k.addEventListener("click", () => applyChallengePreset("5k_10d"));
  const chP50k = $("#ch-preset-50k");
  if (chP50k) chP50k.addEventListener("click", () => applyChallengePreset("50000pct_5d"));
  const top15Load = $("#world-top15-load");
  if (top15Load) top15Load.addEventListener("click", () => loadWorldTop15(false));
  const top15Probe = $("#world-top15-probe");
  if (top15Probe) top15Probe.addEventListener("click", () => loadWorldTop15(true));
  const htoolSel = $("#htool-select");
  if (htoolSel) htoolSel.addEventListener("change", updateHarnessToolArgsUI);
  const htoolRun = $("#htool-run");
  if (htoolRun) htoolRun.addEventListener("click", () => runHarnessTool());

  const p16Kill = $("#p16-kill");
  if (p16Kill) p16Kill.addEventListener("click", async () => {
    if (!confirm("Activate EMERGENCY KILL-SWITCH? All testnet positions flattened, new entries blocked.")) return;
    try { await api("/api/execution/testnet/kill-switch", { method: "POST", body: { active: true } }); showToast("Emergency kill switch activated.", ""); loadTestnetStatus(); loadGovernance(); } catch (e) { showToast("Kill switch failed: " + e.message, "err"); }
  });

  window.addEventListener("hashchange", () => {
    const v = (location.hash || "#dashboard").slice(1);
    if (VIEWS[v] && v !== S.view) setView(v);
  });
  window.addEventListener("resize", () => {
    if (S.view === "dashboard") renderDashboard();
    if (S.view === "paper") renderPaper();
    if (S.view === "lab" && S.backtest) renderBacktest(S.backtest);
  });
}

function startTimers() {
  setInterval(() => {
    if (document.visibilityState === "hidden") return;
    refreshState(true);
  }, 4000);
  setInterval(() => {
    if (document.visibilityState === "hidden" || S.view !== "terminal") return;
    if ($("#term-auto").checked && !S.terminalBusy) loadMarket(false);
  }, 10000);
  setInterval(() => {
    if (document.visibilityState === "hidden" || S.view !== "terminal") return;
    loadStream();
  }, 2000);
  setInterval(() => {
    if (document.visibilityState === "hidden" || S.view !== "reliability") return;
    loadReliability();
  }, 3000);
}

document.addEventListener("DOMContentLoaded", async () => {
  bindEvents();
  await refreshState(false);
  loadGovernance();
  loadLeaderboards();
  loadTestnetStatus();
  loadWorldSnapshot();
  loadLLMSettings();
  loadExchangeSettings();
  const initial = (location.hash || "#dashboard").slice(1);
  setView(VIEWS[initial] ? initial : "dashboard");
  startTimers();
});

/* ------------------------------------------------------------------ Phase 24/25 — Challenge Math Lab */
const CHALLENGE_PRESETS = {
  "1k_40x": {
    start_inr: 1000, start_usd: "", usd_inr: 90, target_usd: 1000000,
    trades: 100, days: 5, leverage: 40, mmr: 0.0125, wr: 75,
    risk_frac: 100, avg_win_pct: 1.0, avg_loss_pct: 1.5, rr: 0.67,
    taker_bps: 4.5, maker_bps: 1.5, slip_bps: 5.0, funding_bps: 1.0,
    exec_mode: "taker_taker", mc_runs: 5000,
  },
  "1k_40x_opt": {
    start_inr: 1000, start_usd: "", usd_inr: 90, target_usd: 1000000,
    trades: 100, days: 5, leverage: 40, mmr: 0.0125, wr: 75,
    risk_frac: 100, avg_win_pct: 0.45, avg_loss_pct: 0.15, rr: 3.0,
    taker_bps: 4.5, maker_bps: 1.5, slip_bps: 1.0, funding_bps: 1.0,
    exec_mode: "taker_taker", mc_runs: 5000,
  },
  "5k_10d": {
    start_inr: "", start_usd: 5000, usd_inr: 90, target_usd: 10000,
    trades: 20, days: 10, leverage: 5, mmr: 0.05, wr: 55,
    risk_frac: 25, avg_win_pct: 2.0, avg_loss_pct: 1.25, rr: 1.6,
    taker_bps: 4.5, maker_bps: 1.5, slip_bps: 1.5, funding_bps: 1.0,
    exec_mode: "maker_taker", mc_runs: 5000,
  },
  "50000pct_5d": {
    start_inr: "", start_usd: 100, usd_inr: 90, target_usd: 50100,
    trades: 50, days: 5, leverage: 40, mmr: 0.0125, wr: 60,
    risk_frac: 50, avg_win_pct: 1.5, avg_loss_pct: 1.0, rr: 1.5,
    taker_bps: 4.5, maker_bps: 1.5, slip_bps: 3.0, funding_bps: 1.0,
    exec_mode: "taker_taker", mc_runs: 5000,
  },
};

function applyChallengePreset(key) {
  const p = CHALLENGE_PRESETS[key];
  if (!p) return;
  const setVal = (sel, v) => { const el = $(sel); if (el) el.value = v; };
  setVal("#ch-start-inr", p.start_inr);
  setVal("#ch-start-usd", p.start_usd);
  setVal("#ch-usd-inr", p.usd_inr);
  setVal("#ch-target-usd", p.target_usd);
  setVal("#ch-trades", p.trades);
  setVal("#ch-days", p.days);
  setVal("#ch-leverage", p.leverage);
  setVal("#ch-mmr", p.mmr);
  setVal("#ch-wr", p.wr);
  setVal("#ch-risk-frac", p.risk_frac);
  setVal("#ch-avg-win", p.avg_win_pct ?? "");
  setVal("#ch-avg-loss", p.avg_loss_pct ?? "");
  setVal("#ch-rr", p.rr);
  setVal("#ch-taker-bps", p.taker_bps);
  setVal("#ch-maker-bps", p.maker_bps);
  setVal("#ch-slip-bps", p.slip_bps);
  setVal("#ch-funding-bps", p.funding_bps ?? 1.0);
  setVal("#ch-exec-mode", p.exec_mode);
  setVal("#ch-mc-runs", p.mc_runs);
  analyzeChallengeLab();
}

function renderChallengeLab(r) {
  const out = $("#ch-lab-out");
  if (!out) return;
  if (!r || !r.monte_carlo) {
    out.innerHTML = '<div class="banner red">No analysis result returned.</div>';
    return;
  }
  const mc = r.monte_carlo || {};
  const v = String(r.verdict || "UNKNOWN");
  const vKind = v.includes("HOSTILE") || v.includes("IMPOSSIBLE") || v.includes("EXTREME") ? "red"
    : (v.includes("TAIL") ? "amber" : "cyan");
  const flags = Array.isArray(r.risk_flags) && r.risk_flags.length
    ? `<div style="margin-top:8px">${chips(r.risk_flags, "amber")}</div>` : "";
  out.innerHTML = `
    <div class="verdict-head">
      ${badge(v, vKind)}
      <span class="hint">${esc(r.verdict_explanation || "")}</span>
    </div>
    <div class="kpi-grid" style="margin-bottom:8px">
      ${kpi("Target Hit %", `${fmt((mc.p_hit_target || 0) * 100, 2)}%`, `≥ ${fmt(r.equity_multiple, 1)}× (${mc.mc_runs || 0} runs)`, (mc.p_hit_target || 0) > 0.1 ? "warn" : "bad")}
      ${kpi("Ruin / Liq %", `${fmt((mc.p_ruin || 0) * 100, 2)}%`, `any liq event: ${fmt((mc.p_any_liquidation_event || 0) * 100, 1)}%`, (mc.p_ruin || 0) > 0.05 ? "bad" : "")}
      ${kpi("Fee Drag / RT", `${fmt(r.fee_drag_per_round_trip_pct_of_margin, 2)}%`, `total cost: ${fmt(r.total_cost_drag_per_round_trip_pct_of_margin, 2)}% of margin`, "warn")}
      ${kpi("Liq Buffer", `${fmt(r.approx_adverse_move_to_liquidation_pct, 2)}%`, `after costs: ${fmt(r.effective_adverse_move_to_liquidation_after_costs_pct, 2)}%`, r.loss_hits_liquidation ? "bad" : "")}
      ${kpi("Net Expectancy", `${fmt(r.net_expectancy_per_trade_pct_of_margin, 2)}%`, `of margin · BE WR ${fmt((r.break_even_win_rate_after_fees || 0) * 100, 1)}%`, (r.net_expectancy_per_trade_pct_of_margin || 0) >= 0 ? "accent" : "bad")}
      ${kpi("Needed / Trade", `${fmt(r.per_trade_net_compounded_growth_pct, 3)}%`, `daily ${fmt(r.daily_compounded_return_pct, 1)}%`)}
      ${kpi("Kelly / ¼ Kelly", `${fmt((r.kelly_fraction || 0) * 100, 1)}%`, `¼K: ${fmt((r.quarter_kelly_fraction || 0) * 100, 1)}%`)}
      ${kpi("Median Final", fmtUsd(mc.median_final_equity, 2), `P10 ${fmtUsd(mc.p10_final_equity, 0)} · P90 ${fmtUsd(mc.p90_final_equity, 0)}`)}
      ${kpi("Max DD (p95)", `${fmt((mc.max_drawdown_p95 || 0) * 100, 1)}%`, `median ${fmt((mc.max_drawdown_median || 0) * 100, 1)}%`, (mc.max_drawdown_p95 || 0) > 0.5 ? "bad" : "")}
    </div>
    ${flags}
    <div class="hint" style="margin-top:8px">${esc(r.disclaimer || "Simulation only — not financial advice or a profit guarantee.")}</div>`;
}

async function analyzeChallengeLab() {
  const statusEl = $("#ch-lab-status");
  const btn = $("#ch-analyze-btn");
  if (statusEl) statusEl.textContent = "Running Monte Carlo…";
  if (btn) btn.disabled = true;
  try {
    const numOrNull = (sel) => {
      const raw = (($(sel) || {}).value || "").trim();
      if (!raw) return null;
      const v = Number(raw);
      return Number.isFinite(v) ? v : null;
    };
    const startUsd = numOrNull("#ch-start-usd");
    const startInr = numOrNull("#ch-start-inr");
    const avgWin = numOrNull("#ch-avg-win");
    const avgLoss = numOrNull("#ch-avg-loss");
    const body = {
      starting_capital_usd: startUsd !== null && startUsd > 0 ? startUsd : null,
      starting_inr: (startUsd === null || startUsd <= 0) ? (startInr || 1000) : null,
      usd_inr: numOrNull("#ch-usd-inr") || 90,
      target_capital_usd: numOrNull("#ch-target-usd") || 1000000,
      num_trades: Math.max(1, Math.round(numOrNull("#ch-trades") || 100)),
      num_days: numOrNull("#ch-days") || 5,
      leverage: numOrNull("#ch-leverage") || 40,
      maintenance_margin_rate: numOrNull("#ch-mmr") ?? 0.0125,
      win_rate: Math.max(0, Math.min(1, (numOrNull("#ch-wr") ?? 55) / 100)),
      risk_fraction_per_trade: Math.max(0.01, Math.min(1, (numOrNull("#ch-risk-frac") ?? 25) / 100)),
      avg_win_pct: avgWin !== null && avgWin > 0 ? avgWin : null,
      avg_loss_pct: avgLoss !== null && avgLoss > 0 ? avgLoss : null,
      reward_to_risk: (avgWin !== null && avgWin > 0 && avgLoss !== null && avgLoss > 0) ? null : (numOrNull("#ch-rr") || 1.5),
      taker_fee_bps: numOrNull("#ch-taker-bps") ?? 4.5,
      maker_fee_bps: numOrNull("#ch-maker-bps") ?? 1.5,
      slippage_bps: numOrNull("#ch-slip-bps") ?? 0,
      funding_bps_per_8h: numOrNull("#ch-funding-bps") ?? 0,
      execution_mode: (($("#ch-exec-mode") || {}).value) || "taker_taker",
      mc_runs: Math.max(100, Math.min(20000, Math.round(numOrNull("#ch-mc-runs") || 5000))),
      seed: 42,
    };
    const r = await api("/api/challenge/analyze", { method: "POST", body });
    S.challengeLab = r;
    renderChallengeLab(r);
    if (statusEl) statusEl.textContent = `Done · verdict: ${r.verdict || "OK"}`;
  } catch (e) {
    if (statusEl) statusEl.textContent = `Error: ${e.message}`;
    const out = $("#ch-lab-out");
    if (out) out.innerHTML = `<div class="banner red"><strong>Analysis failed:</strong> ${esc(e.message)}</div>`;
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* ------------------------------------------------------------------ Phase 24 — Top 15 L1/L2 Matrix & Signal v2 Catalog */
async function loadWorldTop15(includeLive = false) {
  const statusEl = $("#world-top15-status");
  const tableEl = $("#world-top15-table");
  const venuesEl = $("#world-top15-venues");
  if (!tableEl) return null;
  if (statusEl) statusEl.textContent = includeLive ? "Probing public no-key L1/L2 reference venues…" : "Loading Top 15 universe…";
  try {
    const r = await api(`/api/world/top15?include_live=${includeLive ? "true" : "false"}`);
    S.worldTop15 = r;
    const levels = r.venue_data_levels || {};
    const vOrder = Object.keys(levels);
    if (venuesEl) {
      venuesEl.innerHTML = vOrder.map((vn) => {
        const lvl = levels[vn] || "UNKNOWN";
        const kind = lvl === "L2_AGGREGATED" ? "cyan" : "blue";
        const vMeta = (r.venues && r.venues[vn]) || {};
        const availTxt = (includeLive && vMeta.available_count !== undefined) ? ` (${vMeta.available_count}/${vMeta.total_symbols || r.count || 0})` : "";
        return `<span class="chip ${kind}">${esc(vn)}: <strong>${esc(lvl)}</strong>${esc(availTxt)}</span>`;
      }).join("") + `<span class="chip amber">L3: <strong>NOT AVAILABLE</strong></span>`;
    }
    const pairs = Array.isArray(r.pairs) ? r.pairs : [];
    const liveSyms = r.live_fetched && r.symbols && !Array.isArray(r.symbols) ? r.symbols : {};
    const rows = pairs.map((p) => {
      const sym = p.symbol;
      const live = liveSyms[sym] || {};
      const hints = p.venues || {};
      const venueStatus = vOrder.map((vn) => {
        if (includeLive && live[vn]) {
          const d = live[vn];
          return d.available
            ? `<span class="pos">${esc(vn)}</span>`
            : `<span class="muted">${esc(vn)}:off</span>`;
        }
        return hints[vn] ? `<span class="mono">${esc(vn)}</span>` : `<span class="muted">${esc(vn)}:—</span>`;
      }).join(" · ");
      return [
        `<strong>${esc(sym)}</strong>`,
        p.default_enabled ? badge("ENABLED", "green") : badge("TIER 2", "gray"),
        venueStatus,
        live.microstructure && live.microstructure.available ? esc(live.microstructure.source || "L2") : (includeLive ? "—" : "offline meta"),
      ];
    });
    tableEl.innerHTML = table(["Symbol", "Default", "Venue Coverage (L1 / L2_AGGREGATED only)", "Live Micro"], rows, "No pairs found.");
    if (statusEl) statusEl.textContent = `${r.count || pairs.length} pairs · ${vOrder.length} venues · l3_available=${String(!!r.l3_available)} · ${r.live_fetched ? "live probe complete" : "offline universe"}`;
    return r;
  } catch (e) {
    if (statusEl) statusEl.textContent = `Error: ${e.message}`;
    tableEl.innerHTML = `<div class="banner red">Failed to load Top 15 matrix: ${esc(e.message)}</div>`;
    return null;
  }
}

async function loadSignalsV2Catalog() {
  const tableEl = $("#signals-v2-table");
  const metaEl = $("#signals-v2-meta");
  if (!tableEl) return null;
  try {
    const r = await api("/api/signals/v2/catalog");
    S.signalsV2 = r;
    const fs = r.default_fee_schedule || {};
    if (metaEl) {
      metaEl.textContent = `Engine ${r.engine_version || "v2"} · ${r.execution_rule || "signal t -> fill t+1"} · Default fees (${fs.venue || "Hyperliquid"}): ${fs.taker_fee_bps ?? "?"} bps taker / ${fs.maker_fee_bps ?? "?"} bps maker · live_authorized=${String(r.live_authorized ?? "UNREACHABLE")}`;
    }
    const rows = (r.signals || []).map((s) => [
      `#${esc(s.rank)}`,
      `<strong>${esc(s.name || s.id)}</strong>`,
      badge(s.data_level || "L1", s.data_level === "L2_AGGREGATED" ? "cyan" : "blue"),
      `${esc(s.min_fee_hurdle_bps ?? "—")} / ${esc(s.maker_fee_hurdle_bps ?? "—")} bps`,
      `<span class="mono" style="font-size:11px">${esc(s.formula || "—")}</span>`,
    ]);
    tableEl.innerHTML = table(["Rank", "Signal", "Data Level", "Fee Hurdle (taker/maker)", "Formula"], rows, "No signals in catalog.");
    return r;
  } catch (e) {
    tableEl.innerHTML = `<div class="banner red">Failed to load signal catalog: ${esc(e.message)}</div>`;
    return null;
  }
}

/* ------------------------------------------------------------------ Phase 24 — Clean-Room Agent Tools */
function updateHarnessToolArgsUI() {
  const sel = $("#htool-select");
  if (!sel) return;
  const tool = sel.value;
  const show = (id, on) => { const el = $(id); if (el) el.style.display = on ? "" : "none"; };
  show("#htool-arg-subdir-wrap", tool === "list_repo_files");
  show("#htool-arg-limit-wrap", tool === "list_repo_files");
  show("#htool-arg-path-wrap", tool === "read_repo_file_safe");
  show("#htool-arg-start-wrap", tool === "read_repo_file_safe");
  show("#htool-arg-end-wrap", tool === "read_repo_file_safe");
}

async function loadHarnessTools() {
  const sel = $("#htool-select");
  const statusEl = $("#htool-status");
  if (!sel) return null;
  try {
    const r = await api("/api/harness/tools");
    const tools = (r && r.tools) || [];
    S.harnessTools = tools;
    const prev = sel.value;
    sel.innerHTML = tools.map((t) => `<option value="${esc(t.name)}">${esc(t.name)}${t.approval_required ? " (BLOCKED · approval req)" : " (read-only)"}</option>`).join("");
    if (prev && tools.some((t) => t.name === prev)) sel.value = prev;
    updateHarnessToolArgsUI();
    if (statusEl) statusEl.textContent = `${tools.length} tools · shell=${String(!!r.shell_execution_enabled)}`;
    return r;
  } catch (e) {
    if (statusEl) statusEl.textContent = `Tools load failed: ${e.message}`;
    return null;
  }
}

async function runHarnessTool() {
  const sel = $("#htool-select");
  const outEl = $("#htool-output");
  const statusEl = $("#htool-status");
  if (!sel || !outEl) return;
  const name = sel.value;
  let args = {};
  if (name === "list_repo_files") {
    args = {
      subdir: (($("#htool-subdir") || {}).value || "").trim(),
      limit: parseInt((($("#htool-limit") || {}).value) || "50", 10) || 50,
    };
  } else if (name === "read_repo_file_safe") {
    args = {
      rel_path: (($("#htool-path") || {}).value || "").trim(),
      start_line: parseInt((($("#htool-start") || {}).value) || "1", 10) || 1,
      end_line: parseInt((($("#htool-end") || {}).value) || "80", 10) || 80,
    };
  }
  if (statusEl) statusEl.textContent = `Running ${name}…`;
  try {
    const res = await fetch("/api/harness/tools/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, args }),
    });
    const data = await res.json();
    if (res.status === 403 || data.blocked) {
      if (statusEl) statusEl.textContent = `BLOCKED (HTTP ${res.status})`;
      outEl.textContent = `BLOCKED: ${data.error || "Tool blocked by clean-room sandbox."}`;
      return;
    }
    if (!res.ok) {
      if (statusEl) statusEl.textContent = `Error (HTTP ${res.status})`;
      outEl.textContent = JSON.stringify(data, null, 2);
      return;
    }
    if (statusEl) statusEl.textContent = `OK · read-only`;
    if (name === "read_repo_file_safe" && typeof data.content === "string") {
      outEl.textContent = `# ${data.path} (lines ${data.start_line}-${data.end_line} of ${data.total_lines}, redacted=${data.redacted_count || 0})\n${data.content}`;
    } else {
      outEl.textContent = JSON.stringify(data, null, 2);
    }
  } catch (e) {
    if (statusEl) statusEl.textContent = `Error: ${e.message}`;
    outEl.textContent = `Request error: ${e.message}`;
  }
}
