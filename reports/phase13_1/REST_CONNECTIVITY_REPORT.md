# Phase 13.1 — REST Connectivity Report

## Status: VERIFIED (production public endpoints tested 2026-12-22)

## Actual Endpoints Verified

All endpoints tested against production Binance USD-M Futures (fapi.binance.com) on 2026-12-22.

| Endpoint | Method | Status | Latency (ms) | Evidence |
|---|---|---|---|---|
| /fapi/v1/time | GET | OK | ~500 | serverTime returned |
| /fapi/v1/exchangeInfo | GET | OK | ~500 | Symbol filters returned |
| /fapi/v1/depth | GET | OK | ~200 | Bid/ask levels returned |
| /fapi/v1/ticker/24hr | GET | OK | ~200 | Price, volume returned |
| /fapi/v1/premiumIndex | GET | OK | ~200 | Mark price, funding rate returned |
| /fapi/v1/fundingRate | GET | OK | ~200 | Funding rate history returned |
| /fapi/v1/openInterest | GET | OK | ~200 | Open interest returned |

## Implementation Details
- File: `python/yq/live_execution/binance_rest.py` — `BinanceRestClient`
- Adapter: `python/yq/live_execution/exchange_adapters/__init__.py` — `BinanceFuturesAdapter`
- Uses httpx with explicit timeout (10s), retry (3 attempts), exponential backoff with jitter
- Rate limit tracking (2400 weight/min)
- Structured error handling with RestResponse dataclass
- Exchange timestamp and local receive timestamp captured
- Decimal-safe price/quantity handling via safe_float
- No silent fallback to fabricated data

## Testnet Endpoints
- Base URL: https://testnet.binancefuture.com
- Authentication: API key + secret from environment variables
- Status: BLOCKED_CREDENTIALS_NOT_CONFIGURED (no credentials set during development)
- Account balance, positions, open orders: require Testnet credentials
- Order placement: Testnet only, environment-guarded

## Production Authenticated Endpoints
- Status: BLOCKED (by design)
- No production API keys used
- No production order submission possible

## Error Handling
- Timeout: retry with backoff
- HTTP 418/429/500/502/503/504: retry with backoff
- Non-JSON response: recorded as error
- API error (code < 0): returned with error message
- Connection error: retry with backoff
- Max retries exceeded: returns error response

## Verification Evidence
- Server time: 1797966234737 ms (verified 2026-12-22)
- BTCUSDT ticker: last_price=45239.1, change_pct=1.108
- Order book: 5 levels bid/ask returned
- All responses include latency_ms, verified_at_ms, environment, source fields
