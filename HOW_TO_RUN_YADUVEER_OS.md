# How to Run YADUVEER QUANT OS (v1.0)

This guide is for Windows. The app runs locally on `127.0.0.1` only.
No API key is needed to start. The default execution mode is `SHADOW_DRY_RUN` (simulated orders only).

## 1. Start the Desktop OS

1. Double-click **YADUVEER QUANT OS** on your Desktop or in the Start Menu (installed by
   `scripts/install_windows_shortcut.ps1`). You can also double-click `LAUNCH_YADUVEER_OS.bat`
   in the `yaduveer-quant-ai` folder.
2. The backend starts on `http://127.0.0.1:8765` with Auto-Pilot auto-started in safe
   `SHADOW_DRY_RUN` mode (`launcher.py --autopilot`), and the Desktop UI opens.
   - If the browser does not open, go to `http://127.0.0.1:8765` yourself.
3. To stop the app, close the "YQ Backend" window (or run `taskkill /F /IM python.exe`).

If `python` is not found, install Python 3.11+ and run `pip install -r requirements.txt` once.
The launcher uses `.venv\Scripts\python.exe` when that folder exists.

## 2. Configure your LLM provider (optional)

1. In the left sidebar, click **LLM Trading Brain**.
2. Find the **LLM Brain & Provider Settings** card.
3. Keep **NVIDIA (NIM) - Default**, or choose Google Gemini, OpenCode, Agni, or Local Ollama.
   - Each provider keeps its own saved key, so switching providers does not erase another key.
   - Click **Refresh Live Models** to load live models from the provider. NVIDIA usually returns
     25+ chat models, ranked with MiniMax, Kimi, GLM, DeepSeek, Qwen, Llama and Mistral first.
   - Click **Verify All Providers** to test every saved key and pick a working NVIDIA model if
     the active model fails.
   - For OpenCode or Agni, enter the Base URL and a custom model ID.
4. Paste your API key. The field is password-masked.
5. Click **Save**. Then click **Test Connection**.
6. A saved key shows only as a masked value, for example `nvapi-****1234`.

Keys are stored only in `config/local_secrets.json`. This file is in `.gitignore`. Never commit it.
With no key, the brain uses the deterministic Quant Synthesizer fallback.

## 3. Configure Exchange Keys, Risk Limits and Mode

In the same **LLM Trading Brain** view, find **Exchange, Risk & Mode Control**.

### Primary exchange and API keys
1. Keep **Primary Exchange** on **Delta Exchange India (Primary #1)**. Binance and Bybit are also selectable.
2. Paste your Delta Exchange India Demo (testnet) key and secret, and/or Delta Live key and secret.
   - Tip: whitelist your IPv4/IPv6 address in the Delta Exchange India API key settings.
   - Binance Testnet/Live and Bybit keys are optional and still supported.
3. Click **Save Exchange & Mode**. Blank fields keep the saved key.
4. Click **Test Exchange Connection** to check the selected mode.
   - `SHADOW_DRY_RUN` pings public Binance, Hyperliquid and Delta Exchange India.
   - `BINANCE_TESTNET` reads your demo/testnet account balance (no order).
   - `LIVE_ARMED` reads your live account balance (no order).

### Risk Profiles
- `CONSERVATIVE`: max leverage 3x, min R:R 2.0, min confidence 0.72.
- `BALANCED` (default): max leverage 5x, min R:R 2.0, min confidence 0.65.
- `CHALLENGE_AGGRESSIVE`: max leverage 15x, min R:R 2.5, ATR trailing stop, mandatory exchange-native SL/TP.
- Pick a profile and click **Save Risk Limits**.

### Exchange-native safety
- Every live/testnet entry order attaches an exchange-native `stop_market_order` (reduce-only)
  and an optional `take_profit_market` (reduce-only).
- If the protective stop fails, the engine immediately sends a reduce-only market close (rollback).
- The Kill-Switch cancels all orders, flattens all positions, and verifies flat.

### Dual-Pass Brain
- Pass 1 (Proposer) suggests a trade. Pass 2 (Skeptic / Risk-Officer Critic) checks spread,
  venue divergence, funding traps, R:R and confidence. If the Critic vetoes, the decision becomes `FLAT`.

### Risk limits
1. Edit **Max Order Notional $**, **Max Leverage**, **Max Daily Loss %**, **Max Open Positions**.
2. Click **Save Risk Limits**.
3. Safe bounds apply. Max leverage has a hard cap of 20.

### Execution mode
- `SHADOW_DRY_RUN` is the default. It simulates fills and places no real order.
- `BINANCE_TESTNET` uses Binance Futures Testnet with your testnet keys.
- `LIVE_ARMED` uses real money. To select it you must:
  1. Save Delta Exchange India Live API key and secret (or Binance Live keys).
  2. Keep the Kill-Switch off.
  3. Type `ARM LIVE TRADING` in the confirmation box.
  4. Click **Save Exchange & Mode**.

If any of these steps is missing, the server rejects the request with HTTP 400.

### Emergency Kill-Switch
- Click **Kill switch** in the top bar (or the Risk Center button).
- It closes positions, blocks new orders, and immediately sends the mode back to `SHADOW_DRY_RUN`.

## 4. Check the system badge

At the top of **LLM Trading Brain** the **Live System Indicator** shows:
- Active LLM provider and model
- Active execution mode
- Active strategy playbook: `trend_breakout_4h_1d (1d) + Live OFI/Microprice`

## 5. Safety notes

- Default mode is always `SHADOW_DRY_RUN`.
- Secrets stay in `config/local_secrets.json` and are masked in every API response.
- The server binds to `127.0.0.1` only.
- Live trading is blocked unless the 2-step confirmation is completed and the kill-switch is off.
