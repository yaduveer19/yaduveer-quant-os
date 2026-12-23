# Phase 13.3 — Desktop Integration Gaps

## Date: 2026-12-22

## 1. Additive-Only Constraint

The existing desktop frontend must remain untouched. This phase is additive-only.
All new monitoring code is in `desktop/ops_center/` and `scripts/phase13_3_ops_center.py`.

## 2. Integration Points

### 2.1 Backend APIs Available

The existing `QuantOS` service (`python/yq/service.py`) provides:

| Method | Description | Used by Ops Center |
|--------|-------------|-------------------|
| `stream_status()` | Runtime status + connector + DQ + storage + queue + latency | ✅ Yes |
| `stream_symbol(symbol)` | Per-symbol snapshot | ✅ Yes (first symbol) |
| `storage_status()` | Storage health | ✅ Yes |
| `reliability_status()` | Reliability report | ✅ Yes (via status) |

### 2.2 Missing Integration Points

| # | Missing Endpoint | Impact | Proposed Fix (NOT applied) |
|---|-----------------|--------|---------------------------|
| 1 | No HTTP REST API for stream status | Ops Center uses `QuantOS` directly (in-process) | Add FastAPI/Flask endpoints to server.py (requires existing file edit) |
| 2 | No WebSocket push for live updates | Ops Center polls every 5s | Add WebSocket endpoint (requires existing file edit) |
| 3 | No health check endpoint | Ops Center provides `/api/health` itself | Add `/health` to server.py (requires existing file edit) |
| 4 | No C2 wire integration | Ops Center is standalone, not C2-wired | Add wire declarations (requires existing file edit) |
| 5 | No authentication for monitoring API | Ops Center is localhost-only (safe) | Add basic auth if exposed (not needed for localhost) |

### 2.3 Ops Center Implementation

The new Ops Center (`scripts/phase13_3_ops_center.py`) is a standalone HTTP server:

- Binds to `127.0.0.1:8087` by default
- Serves an HTML dashboard at `/`
- Provides `/api/status` (JSON status from QuantOS)
- Provides `/api/health` (health check)
- Auto-refreshes every 5 seconds
- Displays NOT_AVAILABLE for missing metrics
- No live trading controls

### 2.4 Verified Startup

The Ops Center was tested and confirmed:
- HTTP server starts on 127.0.0.1:8087
- `/api/health` returns `{"ok": true, "timestamp_ms": ...}`
- `/api/status` returns backend status (QuantOS stream_status)
- Dashboard HTML renders with all sections

### 2.5 Proposed Patch (NOT applied)

If the user wants HTTP API endpoints in the existing server, the following changes would be needed in `python/yq/server.py`:

```python
# Proposed (NOT applied — additive-only constraint):
# Add to server.py:
from fastapi import FastAPI
app = FastAPI()

@app.get("/api/stream/status")
def get_stream_status():
    return svc.stream_status()

@app.get("/api/health")
def health_check():
    return {"ok": True, "timestamp_ms": now_ms()}
```

This patch is NOT applied. The Ops Center works without it by instantiating QuantOS in-process.
