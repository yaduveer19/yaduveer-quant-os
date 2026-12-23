# Phase 14.1 — Test Report

Checked: 2026-12-23
Environment: Python 3.14.5, Windows 11, Git Bash
Commands: `PYTHONPATH=python python -m pytest ...`

## New Phase 14.1 unit tests (`tests/test_phase14_1_orderflow_mcp.py`)

Result: **29 passed, 0 failed** (56 s runtime, deterministic mocks: `FakeTransport`, `FakeProvider`, real `MarketDataStore` in temp dir).

| Requirement area | Tests |
|---|---|
| 1. MCP initialization | `test_initialize_and_capability_discovery`, `test_initialization_missing_fields_is_protocol_error` |
| 2. Capability discovery | `test_initialize_and_capability_discovery` |
| 3. Tool discovery | `test_tool_discovery_from_server` |
| 4. Tool invocation | `test_tool_invocation_and_parsing`, `test_request_response_id_correlation` |
| 5. Response normalization | `test_response_normalization_snapshot_and_provenance`, `test_trades_and_scan_normalization`, `test_microstructure_is_labelled_inferred_not_confirmed`, `test_sse_and_http_status_classification` |
| 6. Malformed responses | `test_malformed_responses`, `test_initialization_missing_fields_is_protocol_error` |
| 7. Provider disconnect | `test_provider_disconnect_and_reconnection_backoff`, `test_runtime_provider_disconnect_marks_stale_not_crashed` |
| 8. Reconnection | `test_provider_disconnect_and_reconnection_backoff`, `test_reconnect_after_connected_counts_reconnect` |
| 9. Timeout | `test_timeout_is_classified_and_retried_then_succeeds`, `test_timeout_exhausted_raises_timeout` |
| 10. Rate limiting | `test_rate_limit_retry_after_is_handled` |
| 11. Duplicate events | `test_duplicate_events_are_detected` |
| 12. Out-of-order events | `test_out_of_order_event_is_flagged` |
| 13. Stale events | `test_stale_and_future_timestamps` |
| 14. Multi-symbol isolation | `test_universe_15_pairs_config_and_discovery`, `test_runtime_multi_symbol_isolation` |
| 15. Binance fallback independence | `test_runtime_binance_fallback_independence_and_conflicts` |
| 16. Storage and replay | `test_storage_roundtrip_and_replay_determinism` |
| 17. Shutdown and resource cleanup | `test_runtime_storage_shared_and_shutdown_cleanup` |
| 18. Safety invariants | `test_safety_invariants_and_no_secret_leak` |
| Extra | `test_provider_interface_allows_alternate_provider`, `test_runtime_status_exposes_monitor_fields`, `test_missing_data_and_provider_error_handling`, `test_source_conflict_preserves_both_observations` |

Fixed during this phase: missing `import json` in `client.py`; double error counting on connect failure; reconnect counter reset on `reconnect()`; runtime test fixture timestamps changed to live-like current time for stale detection; disconnect-state race in the disconnect test.

## Full project test suite

Command: `PYTHONPATH=python python -m pytest tests/ -q`
Collected: **749** (720 existing + 29 new).

| Result | Count |
|---|---|
| Passed | **741** |
| Failed | **7** |
| Skipped | **1** |
| Exit code | 1 (due to the 7 failures) |

### The 7 failures (pre-existing, environment/data dependent, unrelated to Phase 14.1)

All in `tests/test_phase6_research.py`:

- `test_read_norm_events_bbo`
- `test_read_norm_events_trade`
- `test_check_duplicate_records`
- `test_load_trade_candles_1m`
- `test_load_trade_candles_1m_has_volume`
- `test_load_midpoint_series`
- `test_load_candles_1m_deprecated`

Cause: these tests read normalized Parquet data for the hard-coded date `2026-12-21` from `data/market/norm/event_type=.../venue=BINANCE/symbol=BTCUSDT/date=2026-12-21`. The workspace currently contains normalized data only for `date=2026-12-23`, so `read_norm_events(...)` returns `[]` and those assertions fail (`0 > 0`, `None is not None`). The test file, `python/yq/research/data_ingestion.py` and `data/` were not modified in Phase 14.1 (the test file is unchanged in `git status`). These failures are reported, not hidden or skipped. All other 741 tests pass, including `test_phase13_3_rest_safety.py` (17) and the 29 new Phase 14.1 tests.

Warnings: 10 (existing deprecation warnings from FastAPI/Starlette and library code).

## Live tests (real public data, not mocks)

### Bounded connectivity smoke (`scripts/phase14_1_mcp_smoke.py --symbols BTC,ETH --timeout 20`)

Result: **VERIFIED** — `live_connectivity=VERIFIED`, 22 tools discovered, `list_markets` 219 markets, BTC mid 47266.4 (10/10 venues live, latency 33.7 ms), ETH mid 1521.22 (10/10 venues live, latency 17.3 ms), 15-pair discovery: 11 supported / 4 unsupported, health probe ok, duration 1040 ms. Evidence: `reports/phase14_1/LIVE_SMOKE.json`.

### Bounded runtime benchmark (`scripts/phase14_1_benchmark.py --seconds 30 --symbols BTC,ETH,SOL`)

Result: **VERIFIED** — 63 events, 63 stored, 0 errors, 0 invalid, 0 duplicates, 0 dropped, 3/3 symbols HEALTHY, CPU mean 3.03 %, RAM max 79.4 MB, latency p50 12.79 ms / p95 33.19 ms. Evidence: `reports/phase14_1/BENCHMARK.json`.

### Not executed

- Hosted endpoint live test — **BLOCKED** (404 at `https://mcp.order-flow.zadescoxp.com/mcp`).
- Full 15-pair live run and long-duration soak — not executed (3-minute tool-call limit; only 3 symbols live-verified).
- Full QuantOS service + Ops Center live run with MCP attached — not executed.

Status: **PARTIAL** — 29/29 new tests pass; live smoke + benchmark VERIFIED; full suite 741 passed / 7 pre-existing environment failures / 1 skipped.
