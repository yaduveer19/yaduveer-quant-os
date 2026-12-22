# Phase 13.1 — Desktop Integration Report

## Status: NOT_IMPLEMENTED (backend APIs exist, frontend not wired)

## Required Screens (15)
1. Exchange connection dashboard — NOT_IMPLEMENTED
2. Production public market-data status — NOT_IMPLEMENTED
3. WebSocket connection monitor — NOT_IMPLEMENTED
4. Live order-book display — NOT_IMPLEMENTED
5. Recent trades — NOT_IMPLEMENTED
6. Market microstructure metrics — NOT_IMPLEMENTED
7. Testnet connection status — NOT_IMPLEMENTED
8. Testnet account balance — NOT_IMPLEMENTED
9. Testnet positions — NOT_IMPLEMENTED
10. Testnet open orders — NOT_IMPLEMENTED
11. Testnet order placement panel — NOT_IMPLEMENTED
12. Testnet order history — NOT_IMPLEMENTED
13. Execution-quality dashboard — NOT_IMPLEMENTED
14. Risk and reconciliation status — NOT_IMPLEMENTED
15. Event and error log — NOT_IMPLEMENTED

## Backend APIs Available
- BinanceFuturesAdapter: get_orderbook, get_ticker, get_mark_price, get_funding_rate, get_open_interest, server_time, get_instrument_metadata, get_account_balance, get_positions, get_open_orders
- MarketDataRuntime: symbol_snapshot, status
- OrderManager: full lifecycle
- RiskEngine: pre/post-trade checks
- AccountManager: sync, reconcile, summary

## Required Labels
- PRODUCTION PUBLIC DATA
- TESTNET
- PAPER
- SIMULATION

## Blocker
- Desktop frontend is HTML/JS (desktop/index.html)
- Backend API endpoints not yet exposed as HTTP/WS for frontend consumption
- No JavaScript fetch calls to backend
