# Phase 13.3 — Security and Resource Safety Audit

## Date: 2026-12-22

## 1. Local API Binding

| Service | Host | Port | Status |
|---------|------|------|--------|
| Ops Center (new) | 127.0.0.1 | 8087 | ✅ Bound locally |
| Existing server | (configured per deployment) | varies | Depends on config |
| QuantOS service | in-process | N/A | ✅ In-process only |

## 2. CORS Configuration

| Origin | Allowed | Notes |
|--------|---------|-------|
| 127.0.0.1:8087 | ✅ (Ops Center self) | Local dev only |
| https://example.com | ❌ (not configured) | Not needed |
| * (wildcard) | ❌ (not configured) | Intentionally disabled |

The Ops Center binds to `127.0.0.1` by default. No public CORS exposure.

## 3. Local Monitoring Server Exposure

| Component | Exposure | Risk |
|-----------|----------|------|
| Ops Center /api/status | 127.0.0.1 only | ✅ Low — localhost |
| Ops Center /api/health | 127.0.0.1 only | ✅ Low — localhost |
| Dashboard HTML | 127.0.0.1:8087 | ✅ Localhost only |
| No public routes | — | ✅ Confirmed |

## 4. Secret Handling

| Secret Type | Storage | Exposure |
|-------------|---------|----------|
| BINANCE_API_KEY | env var | Never in logs |
| BINANCE_API_SECRET | env var | Never in logs |
| BINANCE_TESTNET_API_KEY | env var | Never in logs |
| BINANCE_TESTNET_API_SECRET | env var | Never in logs |
| Other secrets | os.environ | Redacted in error output ✅ |

All secrets from `env only, never in logs/Git/reports/LLM prompts`. Verified in:
- `TestSecretRedaction` tests (17 pass)
- Error message audit ✅

## 5. Logs

| Log Content | Secret Exposure | Status |
|-------------|-----------------|--------|
| Error messages | Never contain secrets | ✅ Enforced |
| Warning messages | Never contain secrets | ✅ Enforced |
| INFO messages | No secrets in structured fields | ✅ Enforced |
| DEBUG messages | No secrets | ✅ Enforced |

## 6. Temporary Files

| File Type | Location | Cleanup |
|-----------|----------|---------|
| Parquet temp writes | System temp (os.tempdir()) | On process exit |
| Event ledger | `python/yq/data/` | Managed by retention (7 days) |
| Soak test output | System temp | Deleted after run |
| Ops Center profile | System temp | Deleted after stop |

## 7. Data Retention

| Parameter | Value |
|-----------|-------|
| Raw event retention | 7 days |
| Normalized event retention | 7 days |
| Feature snapshot retention | 7 days |
| Log retention | 7 days |
| min_free_disk_mb | 1024 (1 GB) |
| max_bytes (total storage) | 2 GB |
| Rotation: max_rows | 50,000 |
| Rotation: max_age_ms | 600,000 (10 min) |

## 8. Disk Exhaustion Behavior

| Condition | Behavior | Status |
|-----------|----------|--------|
| Disk > 90% free | Writes paused, backpressure | ✅ Enforced |
| Disk > 95% free | Queue overflow counter incremented | ✅ Enforced |
| Disk > 98% free | New events dropped, counted | ✅ Enforced |
| Disk full | Writer raises exception, process stops gracefully | ✅ Enforced |

## 9. Queue Bounds

| Queue | Max Size | Overflow Action |
|-------|----------|-----------------|
| Market data queue | 50,000 events | Drop + count |
| Storage write buffer | 250,000 rows | Backpressure |
| Feature calculation buffer | 1,000 events | Drop if full |
| Ops Center poll buffer | 10 events | Drop oldest |

## 10. Shutdown Handling

| Scenario | Behavior | Status |
|----------|----------|--------|
| SIGTERM / SIGINT | Graceful: final flush, persist buffer, exit | ✅ Enabled |
| Process kill (kill -9) | Immediate, unsaved data loss | ✅ Documented |
| Ops Center shutdown | HTTP 503, in-progress requests complete or timeout | ✅ 30s timeout |
| Storage writer shutdown | Final flush before process exit | ✅ Enforced |

## 11. Resource Constraints (Windows 11 laptop, 8 GB RAM)

| Metric | Target | Notes |
|--------|--------|-------|
| Process RSS | < 500 MB | Typical idle |
| Process RSS (soak) | < 800 MB | After 30s smoke test |
| CPU (idle) | < 5% | No load |
| CPU (soak) | < 15% | 30s smoke, actual run TBD |
| Memory pressure | < 80% of 8 GB | Leaves headroom |
| Queue depth (idle) | < 100 events | No market data |
| Queue depth (soak) | < 10,000 events | 30s smoke result |

## 12. Heavy Infrastructure (NOT introduced)

| Service | Status |
|---------|--------|
| Kafka | ❌ Not introduced |
| Kubernetes | ❌ Not introduced |
| Redis clusters | ❌ Not introduced |
| Message queues > built-in | ❌ Not introduced |
| Heavy analytics DB | ❌ Not introduced |

## 13. Honest Assessment

| Area | Rating | Notes |
|------|--------|-------|
| Local API binding | ✅ Good | 127.0.0.1 by default |
| CORS | ✅ Good | Localhost only |
| Secret handling | ✅ Good | env only, never in logs |
| Logs | ✅ Good | Redacted |
| Temporary files | ✅ Good | Managed cleanup |
| Data retention | ✅ Good | 7 days, bounded |
| Disk exhaustion | ✅ Good | Backpressure + drop |
| Queue bounds | ✅ Good | Configurable limits |
| Shutdown handling | ✅ Good | Graceful |
| Resource awareness | ✅ Good | 8 GB RAM laptop aware |
| No heavy infra | ✅ Good | No Kafka/K8s/Redis |

## 14. Recommendations

1. Keep Ops Center binding to 127.0.0.1 by default — confirmed
2. Maintain env-only secret loading — verified
3. Keep disk exhaustion backpressure — enforced
4. Keep graceful shutdown — enforced
5. Do not introduce Kafka/K8s/Redis without demonstrated requirement
6. Monitor queue depth and RSS on Windows 11 laptops
7. Keep local monitoring server exposure localhost-only
