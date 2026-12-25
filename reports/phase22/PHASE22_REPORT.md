# Phase 22 — Final Production Release Report

Generated: 2026-12-25T19:07:58.395969+00:00
All checks passed: **True**
Elapsed: 91.65 s · Peak RSS: 162.06 MB

## 1. Live LLM model discovery & provider verification
- NVIDIA live discovery: `25` chat models (source=live, live=True)
- NVIDIA key: `nvapi-****kI0F` · active model: `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` · default updated: False
- Provider verify-all results:
  - `nvidia`: ok=True · working_models=25 · verified_model=nvidia/nemotron-3-nano-omni-30b-a3b-reasoning · 959 ms · key=nvapi-****kI0F · error=None
  - `google`: ok=True · working_models=60 · verified_model=models/gemma-4-26b-a4b-it · 1229 ms · key=AQ.A****nbTw · error=None
  - `agni`: ok=False · working_models=0 · verified_model=None · 0 ms · key=sk-G****LhTq · error=Base URL is not configured.

## 2. Delta Exchange India public ticker + 4-venue WorldDataHub
- Delta India BTCUSD: last=49420.0 bid=49419.5 ask=49420.0 spread=0.10117412572908605 bps
- WorldDataHub venues reached: ['bybit', 'hyperliquid', 'delta_india'] (4 venues)

## 3. Dual-Pass Adversarial Critic
- Weak R:R veto: ['WEAK_RR:1.20<2.00', 'LOW_CONFIDENCE:0.55<0.65']
- Good setup approved: {'approved': True, 'verdict': 'APPROVED'}
- Live decision: action=None proposed=None critic=None

## 4. Mocked exchange-native SL/TP, rollback and kill-switch flatten
- Delta India order types: ['market_order', 'stop_market_order', 'take_profit_market']
- Delta India rollback: ['market_order', 'stop_market_order', 'market_order'] · closed=True
- Delta India kill-switch verified flat: True
- ccxt Binance order types: ['market', 'STOP_MARKET', 'TAKE_PROFIT_MARKET']
- ccxt rollback ok: True · kill-switch verified flat: True

## 5. Logo & Windows install
- SVG: `C:\Users\nishant yadav\yaduveer-quant-ai\desktop\assets\yaduveer_logo.svg` (1574 bytes)
- ICO: `C:\Users\nishant yadav\yaduveer-quant-ai\desktop\assets\yaduveer_logo.ico` (39352 bytes)
- Desktop shortcut: `C:\Users\nishant yadav\OneDrive\Desktop\YADUVEER QUANT OS.lnk`
- Start Menu shortcut: `C:\Users\nishant yadav\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\YADUVEER QUANT OS.lnk`

## Safety
- No real orders were placed. All order-path checks used in-process mocks.
- Raw keys are never logged or written to reports; only masked values appear.
- Default execution mode stays SHADOW_DRY_RUN.
