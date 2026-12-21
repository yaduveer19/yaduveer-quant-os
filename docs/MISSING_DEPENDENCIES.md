# MISSING DEPENDENCIES

State on 2026-12-21. Nothing in this list was installed during Phase 0.

## 1. Required before Phase 1 (repository foundation)

| Item | Why | Install method (when approved) | Notes |
|---|---|---|---|
| Rust toolchain (`rustup`, `rustc`, `cargo`) | Rust workspace, data plane, Tauri shell | `winget install Rustlang.Rustup` or rustup-init from rustup.rs | Not installed. MSVC build tools may be needed; check `rustup default stable-x86_64-pc-windows-msvc` |
| `dsh` on PATH (optional) | Plugin and MCP management | Add `%LOCALAPPDATA%\Programs\DeepSeek Harness\resources\runtime\cli\bin` to user PATH, or call `dsh.cmd` by full path | Not changed in Phase 0 |
| Git repo for `yaduveer-quant-ai/` | Version control | `git init` inside the project folder and add `.gitignore` (build outputs, `data/`, `.env`, keys) | Workspace root must not be initialized |

## 2. Required before Phase 3-6 (data plane and analytics)

| Item | Why | Suggested command | Notes |
|---|---|---|---|
| polars | Faster columnar research and feature pipelines | `python -m pip install polars` | Use a project venv first |
| statsmodels | Stationarity tests, ARIMA, regression diagnostics | `python -m pip install statsmodels` | |
| Python venv in project | Reproducible environment, pinned versions | `python -m venv .venv` + `requirements.txt` with hashes | Avoid changing global site-packages |
| Rust crates (via cargo) | tokio, serde, tungstenite/tokio-tungstenite, rustls, parquet, arrow, crossbeam, etc. | `cargo add ...` in Phase 1 | Versions pinned in `Cargo.lock` |

## 3. Candidate backtest and execution engines (evaluate before adopting)

| Project | License (checked 2026-12-21) | Status | Notes |
|---|---|---|---|
| NautilusTrader (`nautechsystems/nautilus_trader`) | LGPL-3.0 | Not installed | Rust-native event-driven engine; LGPL obligations must be reviewed before linking or distribution |
| HftBacktest (`nkaz001/hftbacktest`) | MIT | Not installed | Tick/L2/L3 replay, latency and queue position; last repo push 2025-12-23 per GitHub API |
| QuantConnect LEAN | Apache-2.0 | Not installed | Heavy C#/.NET engine; lower priority for an 8 GB machine |
| Freqtrade / FreqAI | GPL-3.0 | Not installed | GPL obligations; research reference only |
| Jesse | MIT | Not installed | Strategy lab reference |
| Qlib | MIT | Not installed | Research/ML reference |
| vectorbt | NOASSERTION | Not installed | License must be read manually before use |
| QuestDB | Apache-2.0 | Not installed | Only if DuckDB/Parquet benchmarks justify it |

## 4. Optional tools evaluated in Phase 0 (see PLUGIN_COMPATIBILITY_MATRIX.md)

| Item | Status | Reason |
|---|---|---|
| DSH Craft Anything bridge (`Fanqi89/dsh-craft-anything` v0.7.3) | **Held** | Installed DSH is 0.3.0-rc.4; bridge is tested up to 0.2.x. Must verify compatibility first |
| Craft Anything CLI (via bridge `craft_install` or `install-cli.ps1`) | Not installed | Comes after the bridge passes compatibility |
| Playwright MCP (`@playwright/mcp` 0.0.88) + Chromium | Not installed | Needed in Phase 2 for UI testing; no Playwright browsers on disk |
| GitHub MCP (`github/github-mcp-server` v2.4.1) | Not installed | Public reads work over HTTPS in Phase 1; configure with a read-only fine-grained token stored outside the repo |
| `rea-agents` 7.2.0 | Held | Local Node 24.15.0 < required 24.22.1; overlaps with Craft Anything; v6.5.0 already installed globally but unused |
| `reverse-api-engineer` skill | **Rejected** | No verifiable license; contains WAF/anti-bot bypass guidance |

## 5. Optional engine dependencies for Craft Anything (only if adopted)

Chromium, Java 21+, GDB, Ghidra (~570 MB download; deferred on this RAM/disk budget).
Clean-room mode works without Ghidra. Do not install Ghidra unless a specific target
needs native decompilation.

## 6. GPU and PyTorch

PyTorch is not installed and is not required. Adopt it only when measured data volume
and model benchmarks justify it. This machine has integrated Radeon graphics and
5.83 GB usable RAM, so CPU-only training with small tabular models is the default plan.
