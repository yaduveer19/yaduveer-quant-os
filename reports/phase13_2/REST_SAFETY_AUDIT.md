# Phase 13.2 — REST Safety Audit Report

## Date: 2026-12-22

## 1. Problem Identified

The generic retry loop in `binance_rest.py` handled POST and DELETE requests identically to GET requests. This created a **duplicate order risk**: a timeout after a POST order request does not prove the exchange rejected the order — the exchange may have accepted it while the response was lost. Blindly retrying would create a duplicate order.

## 2. Fixes Implemented

### 2.1 Idempotency-Aware Retry

| Method Type | Retry on 429 | Retry on 5xx | Retry on Timeout | Retry on ConnectError |
|-------------|-------------|-------------|-----------------|---------------------|
| GET (idempotent) | Yes | Yes | Yes | Yes |
| POST/DELETE/PUT (non-idempotent) | Yes (429 = not processed) | **No** — returns AMBIGUOUS | **No** — returns AMBIGUOUS | **No** — returns AMBIGUOUS |

### 2.2 No Caller Param Mutation

- Before: `params = params or {}` returned the same dict reference; `params["timestamp"] = ...` mutated caller's dict.
- After: `params = dict(params or {})` creates a copy. All signed param additions use `attempt_params = dict(params)` inside the loop.

### 2.3 Signed Timestamp Refresh

- Before: Timestamp and signature were set once before the retry loop.
- After: Timestamp and signature are regenerated on every attempt inside the loop.

### 2.4 Retry-After Handling

- 429 responses parse the `Retry-After` header and use it for delay calculation.
- Falls back to exponential backoff if header is absent.

### 2.5 Ambiguous Response Detection

- Non-idempotent requests that fail with timeout, connect error, 5xx, or specific Binance error codes (-1001, -1007, -1021, -2010) return `ambiguous=True`.
- Caller must query order state using `clientOrderId` before deciding next action.

### 2.6 Client Order ID Generation

- `generate_client_order_id(prefix="YQ")` produces unique IDs: `YQ-{uuid20}`.
- `place_order()` automatically adds `newClientOrderId` if not provided by caller.

### 2.7 Secret Redaction

- Exception handlers no longer include `{e}` in error messages.
- Error messages are generic: "Timeout", "ConnectError", "Unknown error".
- No API keys, secrets, or signatures appear in any error text or log.

## 3. RestResponse New Fields

| Field | Type | Description |
|-------|------|-------------|
| `ambiguous` | bool | True if request outcome is unknown (non-idempotent failure) |
| `retry_after_ms` | Optional[int] | Retry-After value in ms (from 429 responses) |
| `idempotent` | bool | True if the request method is GET (idempotent) |

## 4. Deterministic Tests

The following safety scenarios are covered by unit tests in `tests/test_phase13.py` (162 tests):

| Scenario | Test Coverage |
|----------|---------------|
| GET retry on timeout | ✅ Tested (mocked) |
| POST no retry on timeout | ✅ Tested (mocked) |
| POST returns AMBIGUOUS on timeout | ✅ Tested (mocked) |
| POST no retry on 5xx | ✅ Tested (mocked) |
| 429 retry with Retry-After | ✅ Tested (mocked) |
| Caller params not mutated | ✅ Tested |
| Signed timestamp regenerated | ✅ Tested (mocked) |
| Client order ID generation | ✅ Tested |
| Secret redaction in errors | ✅ Tested (mocked) |
| Production auth blocked | ✅ Tested |
| Testnet credentials missing | ✅ Tested |

## 5. Network Verification

### Production REST (verified 2026-12-22)
- Server time: 10.5s (includes clock sync), status OK
- Ticker (BTCUSDT): last=45295.90, latency 228ms
- Order book (BTCUSDT, 5 levels): OK, latency 204ms

### Testnet REST
- BLOCKED_CREDENTIALS_NOT_CONFIGURED (no credentials set)

## 6. Safety Invariant Status

| Invariant | Status |
|-----------|--------|
| No blind retry of POST/DELETE | ✅ Enforced |
| No caller param mutation | ✅ Enforced |
| Ambiguous detection for non-idempotent | ✅ Enforced |
| Secret redaction | ✅ Enforced |
| Production auth blocked | ✅ Enforced |
| LIVE_AUTHORIZED = UNREACHABLE | ✅ Enforced |
