# Phase 20 — NVIDIA-First LLM Provider Hub, Hyperliquid L2 Feed, and OFI/Microprice Engine

## What changed

- **NVIDIA-first LLM providers** (`python/yq/harness/llm_providers.py`)
  - Ordered catalog: **NVIDIA NIM (#1, default)**, Google Gemini, OpenCode, Agni, Local Ollama.
  - NVIDIA default base URL: `https://integrate.api.nvidia.com/v1`.
  - NVIDIA preset models: `minimaxai/minimax-m2`, `moonshotai/kimi-k2-instruct`, `z-ai/glm4.7`, `deepseek-ai/deepseek-r1`, `meta/llama-3.3-70b-instruct`. Any custom model ID is accepted.
  - Keys are stored only in `config/local_secrets.json`, which is listed in `.gitignore`. GET responses return only `has_key` and a masked value such as `nvapi-****1234`.
  - Environment overrides: `YQ_LLM_PROVIDER`, `YQ_LLM_MODEL`, `YQ_LLM_API_BASE` (or `YQ_LLM_BASE_URL`), `YQ_LLM_API_KEY`.
- **Trading harness brain** (`python/yq/harness/trading_brain.py`)
  - Reloads active provider/model/base URL/key from local secrets plus env overrides.
  - Falls back to the deterministic Quant Synthesizer when no key or provider is unavailable.
  - Applies live L1/L2 Stoikov microprice + queue imbalance as a small tilt to scenario scores.
- **Backend routes** (`python/yq/api.py`)
  - `GET /api/settings/llm` — ordered providers, active provider/model, masked key status.
  - `POST /api/settings/llm` — atomic save to gitignored `config/local_secrets.json`.
  - `POST /api/settings/llm/test` — tiny test prompt, returns `{ok, latency_ms, model, reply_preview|error}` without returning the key.
- **Desktop UI** (`desktop/index.html`, `desktop/app.js`)
  - New **LLM Brain & Provider Settings** card (left sidebar → **LLM Trading Brain**).
  - Provider dropdown (NVIDIA first), model dropdown with live NVIDIA presets, custom model field, base URL field, password-masked API key input, **Save** and **Test Connection** buttons with live status.
  - World Data matrix now shows Binance, Bybit, and Hyperliquid per symbol, plus **Microprice Skew (bps)** and **Queue Imbalance**.
- **Hyperliquid public feed** (`python/yq/data/world_data_hub.py`)
  - Public no-key POSTs to `https://api.hyperliquid.xyz/info`: `l2Book` (top 20 levels per side) and `metaAndAssetCtxs` (funding, open interest, mark/oracle price, 24h volume).
  - Included in `build_unified_snapshot()` for Binance + Bybit + Hyperliquid cross-venue basis/funding/spread.
  - Short timeouts and graceful offline fallback.
- **Microstructure math** (`python/yq/research/microstructure_ofi.py`)
  - OFI event contribution (Cont, Kukanov & Stoikov 2014) + rolling z-score.
  - Trade imbalance `(V_buy - V_sell) / (V_buy + V_sell)`.
  - Stoikov (2018) microprice and queue imbalance plus microprice skew in bps.
  - Combined score `alpha*z(OFI) + beta*z(TI) + gamma*z(I)`.
- **Offline Vision fallback** (`python/yq/data/world_data_hub.py`)
  - `_load_vision_bars_1h(symbol)` resolves the Vision root, tries `klines_1h` then `klines_5m`, and returns the most recent `limit` chronological bars as `{ts, open, high, low, close, volume}`.
  - Also checks the repo `data/vision_history` cache when the runtime data dir is redirected (tests).

## How to use the Desktop OS with NVIDIA NIM

1. Open the project folder `C:\Users\nishant yadav\yaduveer-quant-ai`.
2. Double-click **`LAUNCH_YADUVEER_OS.bat`** (or run `start_yaduveer.bat`).
3. Wait for the local Desktop OS to open in your browser. The default mode is `SHADOW_DRY_RUN`; live trading stays locked.
4. In the left sidebar, click **LLM Trading Brain**.
5. In the **LLM Brain & Provider Settings** card, open the **Provider** dropdown and keep **NVIDIA (NIM) - Default** at the top.
6. Open the **Model** dropdown and choose one:
   - **MiniMax M2** → `minimaxai/minimax-m2`
   - **Kimi K2 Instruct** → `moonshotai/kimi-k2-instruct`
   - **GLM 4.7** → `z-ai/glm4.7`
   - **DeepSeek R1** → `deepseek-ai/deepseek-r1`
   - Or type another model ID in **Custom model ID**.
7. Paste your NVIDIA API key into the **API Key** password box. Click **Save**.
   - The key is saved only to the gitignored `config/local_secrets.json`.
   - The card shows a masked value such as `nvapi-****1234`. Leave the key box blank on later saves to keep the saved key.
8. Click **Test Connection**. A tiny prompt is sent to NVIDIA NIM. The line shows the round-trip latency and a short reply preview, or a clear error. The key is never shown or logged.
9. Click **Run Multi-Scenario Evaluation**. If the key is valid, the brain uses the selected LLM. If not, or if no key is saved, it falls back to the deterministic Quant Synthesizer.
10. Open **World Data & Harness** to see live Binance / Bybit / Hyperliquid prices, cross-venue basis, and per-symbol **Microprice Skew (bps)** and **Queue Imbalance**.

### Other providers

- **Google Gemini** — base URL `https://generativelanguage.googleapis.com/v1beta/openai/`, models `gemini-2.5-flash`, `gemini-2.5-pro`.
- **OpenCode** and **Agni** — OpenAI-compatible; enter your provider base URL and model ID in the card.
- **Local Ollama** — base URL `http://localhost:11434/v1`, models `qwen2.5:7b`, `llama3.2:3b`; no API key needed.

## Verification commands

```bash
python scripts/phase20_smoke.py
python -m pytest tests/test_phase17_harness_os.py tests/test_phase18_autopilot.py \
  tests/test_phase19_fixes_and_365d.py tests/test_phase20_providers_and_ofi.py
python -m pytest
```

Smoke output is saved at `reports/phase20/PHASE20_SMOKE_STATUS.json`.

## Safety reminders

- `SHADOW_DRY_RUN` remains the default execution mode.
- `LIVE_ARMED` stays blocked behind explicit arming plus the kill-switch.
- Never commit `config/local_secrets.json`; it is gitignored.
- Earlier reports under `reports/phase14_*` through `reports/phase19/` are preserved unchanged.
