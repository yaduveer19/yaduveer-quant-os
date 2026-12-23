# Phase 13.3.1 — Ops Center Backend Integration Report

## 1. Integration Architecture

| Component | Description |
|-----------|-------------|
| Backend (existing) | `python/yq/server.py` — uvicorn on port 8765 |
| Backend URL | `http://127.0.0.1:8765` (configurable) |
| Ops Center (new) | `scripts/phase13_3_1_ops_integration.py` — HTTP on 127.0.0.1:8087 |
| Integration method | HTTP GET to backend read-only API endpoints |
| Duplicate runtime | None — Ops Center reads from backend, doesn't create QuantOS |
| Duplicate trading loops | None — Ops Center is read-only monitoring only |

## 2. Backend Read-Only API Endpoints Used

| Endpoint | Data | Used By |
|----------|------|---------|
| `/api/health` | Health check, version, mode | Connection status |
| `/api/stream/status` | Stream health, connector, DQ, symbols | Feed section |
| `/api/storage/status` | Storage health, writer, disk | Storage section |
| `/api/reliability` | Reliability report, queue, clock | Reliability section |
| `/api/state` | Overall state | System overview |

## 3. Connection States

| State | Condition | Meaning |
|-------|-----------|---------|
| CONNECTED | Backend responds to /api/health | Normal operation |
| DEGRADED | 1-2 consecutive failures | Intermittent connectivity |
| DISCONNECTED | 3+ consecutive failures | Backend unavailable |

## 4. Integration Features

| Feature | Implementation |
|---------|---------------|
| Configurable backend URL | `--backend-url` CLI arg (default: http://127.0.0.1:8765) |
| Timeout handling | 5-second timeout per backend request |
| Malformed response handling | JSON decode errors caught, returns NOT_AVAILABLE |
| HTTP error handling | HTTP errors caught, returns NOT_AVAILABLE |
| Connection error handling | URLError caught, returns NOT_AVAILABLE |
| NOT_AVAILABLE for missing metrics | All missing data shown as NOT_AVAILABLE |
| No fabricated data | Strict pass-through of backend values |
| Source timestamps | Backend timestamps preserved |
| No trading controls | Ops Center is read-only monitoring only |
| Bind address | 127.0.0.1 only |

## 5. Verification

### Static Checks
- Script compiles successfully (`py_compile`)
- Imports resolved (urllib, http.server, json, time)

### Integration Test
- Backend server must be running on port 8765 for full integration test
- If backend is not running, Ops Center shows DISCONNECTED state
- If backend is running, Ops Center shows CONNECTED with actual data

## 6. Honest Assessment

- Integration layer created: `scripts/phase13_3_1_ops_integration.py`
- Uses HTTP to read from existing backend (no duplicate runtime)
- Handles all failure modes (timeout, malformed, connection refused)
- Shows NOT_AVAILABLE for missing data
- Connection indicator: CONNECTED / DEGRADED / DISCONNECTED
- Full end-to-end verification requires running the existing backend server
- Backend server (`python/yq/server.py`) binds to 127.0.0.1:8765 by default

## 7. Safety Invariants

- Ops Center binds to 127.0.0.1 only
- No public exposure
- No trading controls
- No live trading endpoints
- Read-only monitoring only
- LIVE_AUTHORIZED = UNREACHABLE
- No duplicate runtime instances
- No duplicate trading loops
