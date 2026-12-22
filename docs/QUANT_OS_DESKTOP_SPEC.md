# YADUVEER QUANT OS Desktop Specification

## Version
- **Spec Version**: 0.7.0-phase7
- **Desktop Version**: desktop_v1

## Overview
The YADUVEER QUANT OS Desktop is a local-only web application serving HTML frames on
127.0.0.1:8000. It provides the command center for the entire operating system, with
navigation between all major sections and live agent control.

**Safety**: Real-money order placement remains PROHIBITED; LIVE_AUTHORIZED remains unreachable.
No live-order route is enabled at any point.

## Technology Stack

| Layer | Technology | Purpose |
|-------|-----------|---------|
| Server | FastAPI (Python 3.14.5) | JSON APIs, frame serving |
| Bindings | 127.0.0.1 only | No external connectivity |
| Frames | Jinja2 + Plotly | HTML frame rendering, charts |
| Data | DuckDB + SQLite | Local queryable storage, agent registry |
| UI | HTML + CSS + JS | Canvas frame rendering |
| Deployment | Local dev only | No Docker required for development |

### Server Configuration
```bash
cd yaduveer-quant-ai
PYTHONPATH=python .venv/Scripts/python.exe -m uvicorn python.yq.api:app \
    --host 127.0.0.1 --port 8000
```

### Frame Rendering
- HTML files located at `.jetro/frames/{name}.html` (NOT data/, NOT stocks/)
- Rendered via: `jet_render({type: "frame", data: {title: "...", file: ".jetro/frames/name.html"}})`
- Complete documents: `<!DOCTYPE html><html><head>...</head><body>...</body></html>`
- Chart libraries (Plotly, D3) pre-bundled locally; CDN `<script src>` auto-shimmed to local copies
- Never paste/inline library source code
- Use `type='chart'` with Plotly traces for simple charts
- `type='frame'` only for rich HTML dashboards

### Refresh Bindings

#### Script Refresh (default)
```python
refreshBinding: {
    scriptPath: ".jetro/scripts/foo.py",
    intervalMs: 5000
}
```
- Python script runs on timer
- Outputs JSON to stdout → merged into element.data → posted to frame via `jet:refresh`

#### Prompt Refresh
```python
refreshBinding: {
    bindingType: "prompt",
    refreshPrompt: "...",
    intervalMs: 300000
}
```
- AI agent re-runs natural-language prompt on timer (min 5 min interval)
- MUST tell agent to use `jet_render` with `id='{elementId}'` to UPDATE existing element
- Without the `id` param, a new element is created instead

### Main Navigation (16 Pages/Views)

1. **Command Center** — Overall system health, active/idle agents, failed agents, connected
   exchanges, market data status, strategy candidates, risk status, current portfolio,
   paper positions, recent decisions, alerts.

2. **Agent Control** — View agent registry, start/stop eligible agents, inspect tasks,
   view logs, view dependencies, view performance, configure schedules, pause/resume agent
   groups.

3. **Coding Studio** — Repository overview, coding agent status, task history, proposed
   changes, test results, human approval for code modifications.

4. **Market Terminal** — Real-time market data display, exchange connectivity status, data
   feed health, symbol watchlist, raw parquet navigation.

5. **Quant Research** — Historical data browser, quality reports, experiment dashboard,
   strategy family sweeps, alpha discovery results, dataset manifests.

6. **Strategy Lab** — Strategy editor, backtest configuration, parameter sweep, optimization
   results, Prometheus metric overlays.

7. **Backtest Lab** — Historical backtest configuration, results, statistics, risk metrics,
   comparison vs benchmark, equity curve.

8. **Paper Trading** — Paper order entry, position monitoring, fill reconciliation, audit
   trail, trade journal, performance stats.

9. **Portfolio** — Holdings, NAV, allocation pie chart, performance attribution, risk
   metrics, benchmark comparison, rebalance suggestions.

10. **Risk Center** — Open risk positions, drawdown monitoring, correlation analysis, risk
    decision audit, kill switch status, resource budget overview.

11. **Execution Monitor** — Order state, fill reconciliation, execution quality metrics,
    slippage analysis, exchange connectivity status, order history.

12. **Data Center** — Data pipeline status, quality scores, dataset manifests, ingestion
    history, raw parquet navigation, symbol coverage.

13. **Reliability Center** — System health metrics, reliability scores, failure logs, soak
    test results, recovery status, agent uptime.

14. **System Settings** — Configuration (default.json + local.json), API keys (optional,
    provider-abstraction), agent schedules, resource budgets, permission scopes, system
    modes (HISTORICAL/REPLAY/PAPER/READ_ONLY_LIVE), mode toggle.

15. **Agent Swarm** — View all agent roles, statuses, task assignments, communication
    channels, resource usage, swarm topology.

16. **Coding Agent** — Coding supervisor status, task history, proposed changes diff,
    test results, approval queue, documentation viewer.

## Desktop Features

### Command Center

Displays:
- **Overall system health**: Green/yellow/red status indicator
- **Active and idle agents**: Count per role, running vs idle
- **Failed agents**: List with error summaries, recovery status
- **Connected exchanges**: Binance (connected), Bybit/OKX (CONTRACT_ONLY), others (NOT_CONNECTED)
- **Market data status**: Feed health (HEALTHY/DEGRADED/INVALID), latency, age
- **Strategy candidates**: Promoted strategies with scores, confidence
- **Current portfolio**: NAV, total value, daily change, allocation pie
- **Paper positions**: Open paper positions, PnL, unrealized PnL
- **Recent decisions**: Last N strategy signals with scores and rationales
- **Alerts**: System alerts (resource bounds, agent failures, data quality issues)

### Agent Control

Allows:
- **View agent registry**: All 35 role types, status, agent IDs
- **Start and stop eligible agents**: Only agents with STOPPED→REGISTERED transition allowed
- **Inspect tasks**: Current task, progress, result, duration, telemetry
- **View logs**: Agent audit trail, error messages, health events
- **View dependencies**: Task dependency graph, required inputs
- **View performance**: Success rate, failure rate, avg execution time, token usage
- **Configure schedules**: EVENT_DRIVEN, SCHEDULED, ON_DEMAND, CONTINUOUS modes
- **Pause or resume agent groups**: Temporarily halt; resume when ready

### Coding Studio

Provides:
- **Repository overview**: Project structure, key files, dependencies
- **Coding agent status**: Running/idle/failed, current task, last heartbeat
- **Task history**: All proposed changes with status (pending/approved/rejected)
- **Proposed changes**: Diff view, test results, code quality score
- **Test results**: Pytest run output, coverage, pass/fail per test
- **Human approval for code modifications**: Required before any integration; approval
  stored in config/approvals.json; SupervisorAgent.enforce_constraint() checked

### Market Terminal

Displays:
- **Exchange connectivity**: Binance WS status, latency, reconnection count
- **Symbol watchlist**: BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT, XRPUSDT with last prices
- **Data feed health**: Per-symbol quality scores, coverage percentages
- **Raw data navigation**: Browse parquet files in data/market/raw/ and norm/
- **Quality reports**: Per-instrument, per-event-type data quality scores

### Quant Research

Provides:
- **Historical data browser**: Select symbol, event type, date range; view event counts
- **Quality reports**: Data quality scores, gap analysis, duplicate detection
- **Experiment dashboard**: Active experiments, walk-forward results, OOS metrics
- **Strategy family sweeps**: 16 families across available data; per-family results
- **Dataset manifests**: Downloadable JSON with checksums and quality details
- **Reproducibility verification**: Same seed + same data = identical experiment record

### Strategy Lab

Provides:
- **Strategy editor**: Code editor with syntax highlighting ( Pine Script-like)
- **Backtest configuration**: Symbol, interval, bars, fees, slippage, risk
- **Parameter sweep**: Grid search over key parameters
- **Optimization results**: Best parameters, Sharpe, max drawdown, confidence
- **Comparative analysis**: Selected strategy vs benchmark (buy-and-hold)

### Paper Trading

Provides:
- **Order entry**: Side (BUY/SELL), quantity, order type (market/limit), price
- **Position monitoring**: Open positions, average entry price, unrealized PnL
- **Fill reconciliation**: Auto-reconciled in paper mode; audit trail maintained
- **Trade journal**: Each trade logged with timestamp, PnL, rationale, fees, slippage
- **Performance stats**: Total returns, win rate, profit factor, max drawdown, expectancy

### Portfolio

Provides:
- **NAV computation**: Proper unitisation logic (NAV per unit isolates true performance)
- **Holdings table**: Symbol, shares, avg cost, current value, daily change
- **Allocation pie chart**: Visual portfolio distribution
- **NAV line chart**: With benchmark overlay (e.g., BTCUSDT buy-and-hold)
- **Performance attribution**: Return vs benchmark, allocation vs selection effect
- **Rebalance suggestions**: Drift from target weights, required trades

### Risk Center

Provides:
- **Open risk positions**: Current exposure per symbol, per strategy
- **Drawdown monitoring**: Running drawdown, recovery patterns, risk of ruin
- **Correlation analysis**: Pairwise symbol correlation matrix, concentration risk
- **Risk decision audit**: Every risk gate decision logged with rationale
- **Kill switch status**: Active/inactive; who engaged; why
- **Resource budget overview**: CPU, memory, token usage vs limits

### Execution Monitor

Provides:
- **Order state**: Submitted → filled/cancelled/expired lifecycle
- **Fill reconciliation**: Paper mode: auto-reconciled; audit trail
- **Execution quality**: Slippage comparison (expected vs actual price)
- **Latency tracking**: Order-to-fill time, feature-to-signal latency
- **Error rates**: Connection errors, reconciliation failures, kill switch triggers
- **Order history**: Complete history with PnL, fees, slippage per order

### Data Center

Provides:
- **Pipeline status**: Raw → norm → features → strategies → execution flow status
- **Quality scores**: Per-instrument, per-event-type data quality scores
- **Dataset manifests**: Downloadable; SHA-256 checksums, event counts, quality details
- **Raw parquet navigation**: Browse data/market/raw/venue=BINANCE/date=2026-12-21/
- **Symbol coverage**: Which instruments/event types have data; gaps noted

### Reliability Center

Provides:
- **System health metrics**: Overall reliability score, component health
- **Failure logs**: Recent agent failures, recovery events, error summaries
- **Soak test results**: If available (45s smoke test; no 24-hour claim)
- **Agent uptime**: Per-agent uptime, last restart, crash count
- **Recovery status**: Which agents are recovering, which exhausted
- **Resource usage**: CPU, memory vs budgets; alerts on overage

### System Settings

Provides:
- **Configuration toggle**: default.json vs local.json overrides
- **Mode selection**: HISTORICAL (replay from parquet), REPLAY (deterministic replay),
  PAPER (paper-trading mode), READ_ONLY_LIVE_MARKET_DATA (live data, no orders)
- **Agent schedules**: Configure per-agent EVENT_DRIVEN/SCHEDULED/ON_DEMAND/CONTINUOUS
- **Resource budgets**: Set global CPU/memory limits; per-agent limits
- **Permission scopes**: View/modify agent permission scopes (admin only)
- **API key management** (optional): Provider abstraction config, no keys stored in git
- **System restart**: Graceful shutdown + restart; state preserved in SQLite

## System Modes

### HISTORICAL
- Replay from normalized parquet data
- Deterministic: same seed = same output
- No live connectivity
- All agent types functional
- **Use case**: Strategy research, backtesting, parameter optimization

### REPLAY
- Deterministic replay from stored event state
- Same conditions = same results
- Useful for regression testing
- **Use case**: Regression testing, deterministic validation

### PAPER
- Paper-trading mode; idempotent order IDs
- No live orders possible; LIVE_AUTHORIZED unreachable
- All features functional (strategies, risk, portfolio, execution monitoring)
- **Use case**: Simulated trading, strategy validation without real money

### READ_ONLY_LIVE_MARKET_DATA
- Live market data display only
- No order placement possible
- Read-only: observe, analyze, configure
- **Use case**: Market monitoring, research observation, configuration

**Mode toggle**: System Settings → select mode; restart required.

## API Integration (Versioned, 127.0.0.1 only)

| Method | Endpoint | Description | Permission |
|--------|----------|-------------|------------|
| GET | /api/health | System health (200) | MARKET_DATA_READ |
| GET | /api/reliability | Subsystem health (7897 bytes) | SYSTEM_MONITOR |
| GET | /api/venues/contract | 5 available venues | MARKET_DATA_READ |
| GET | /api/agents/registry | Agent registry summary | SYSTEM_MONITOR |
| GET | /api/agents/health/{id} | Single agent health | SYSTEM_MONITOR |
| GET | /api/agents/tasks/{id} | Agent tasks | SYSTEM_MONITOR |
| POST | /api/agents/task | Submit task (varies by type) | Varies |
| GET | /api/agents/permissions/{id} | Agent permissions | SYSTEM_MONITOR |
| GET | /api/resources/usage | CPU/memory/token usage | SYSTEM_MONITOR |
| GET | /api/system/overview | Full system state | SYSTEM_MONITOR |

All endpoints on 127.0.0.1 only. No external access. No authentication required (local
socket), but permission checks enforced on each endpoint.

## Desktop Launch

```bash
# Start the desktop application
cd yaduveer-quant-ai
PYTHONPATH=python .venv/Scripts/python.exe -m uvicorn python.yq.api:app --host 127.0.0.1 --port 8000

# Then open in browser
open http://127.0.0.1:8000

# Or use the launcher script
python desktop/launcher.py
```

## Known Limitations

1. **UI not visually browser-inspected**: Functional via FastAPI static serving; HTML frames
   render correctly in theory; browser preview not verified across all screens
2. **One day of market data**: 13 seconds BTCUSDT only; multi-day needed for strategy validation
3. **No real-exchange connectivity**: Paper-trading only; LIVE_AUTHORIZED unreachable
4. **Python GIL limits throughput**: No microsecond HFT claims
5. **Single-threaded data processing**: No Kafka/Kubernetes/RDP clusters
6. **Desktop mode toggle**: Functional; mode state preserved in SQLite; visual transition not
   animated (simple page reload on mode change)

## Revision History

| Date | Version | Changes |
|------|---------|---------|
| 2026-12-22 | 0.7.0-phase7 | Initial desktop spec release |