# ENVIRONMENT AUDIT (PHASE 0)

Audit date: 2026-12-21. Machine: user's Windows desktop. Method: read-only commands
through Git Bash and PowerShell; GitHub/npm registries queried over HTTPS; no secrets
were printed or copied into this repository.

## 1. Operating system and hardware

| Item | Value | Source |
|---|---|---|
| OS | Microsoft Windows 11 Pro, version 10.0.26300, 64-bit | `Win32_OperatingSystem` |
| Shell environment | Git Bash MINGW64_NT-10.0-26300 x86_64 | `uname -s -r -m` |
| Architecture | AMD64 / x86_64 | `PROCESSOR_ARCHITECTURE` |
| CPU | AMD Ryzen 3 7320U with Radeon Graphics | `Win32_Processor` |
| Cores / logical CPUs | 4 / 8 | `Win32_Processor` |
| RAM usable by OS | 5.83 GB | `Win32_ComputerSystem.TotalPhysicalMemory` |
| Disk C: | 157.7 GB used, 318.1 GB free | `Get-PSDrive` |

Note: The machine is an 8 GB class laptop, but Windows reports 5.83 GB usable.
Memory budgets in `SYSTEM_REQUIREMENTS.md` are set from this number.

## 2. Runtimes and tools

| Tool | Version | Path / notes |
|---|---|---|
| Python (`python`) | 3.14.5 | default on PATH |
| Python (`python3`) | 3.13.14 | second install on PATH |
| pip | 26.2.1 (Python 3.14) | user site-packages in `%APPDATA%\Python\Python314` |
| Node.js | v24.15.0 | on PATH |
| npm / npx | 11.12.1 | on PATH |
| Git | 2.56.0.windows.2 | on PATH |
| VS Code (`code`) | 1.151.1 | on PATH |
| Rust (`rustc`, `cargo`, `rustup`) | **not found** | required for the core data plane and Tauri |
| Docker | **not found** | not needed for Phase 0/1 |
| `dsh` CLI | **not on PATH** | exists at `%LOCALAPPDATA%\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd` |
| Bun | not on PATH | Freebuff bundled: `%LOCALAPPDATA%\Programs\@codebufffreebuff-desktop\resources\bun\bun.exe` |

## 3. DeepSeek Harness (DSH)

| Item | Value |
|---|---|
| Install dir | `%LOCALAPPDATA%\Programs\DeepSeek Harness` (desktop app present) |
| Version | **0.3.0-rc.4** (`dsh --version` via full path) |
| Electron | 44.11.5 |
| Runtime bundle | Node 24.22.3, pnpm 11.28.5 (`resources/runtime/versions.json`) |
| Profile directory | `~/.dsh/profiles/desktop` |
| Active profile plugins | **none** (`dependencies: {}` in profile `package.json`) |
| Profile bundles | `@deepseek-ai/dsh-base`, `@deepseek-ai/dsh-web-app`, `@deepseek-ai/dsh-desktop-host` |
| Default model in profile | provider `nvidia`, model `moonshotai/kimi-k3.1-pro` (from `cordis.patch.yml`, values only) |
| Credentials file | `~/.dsh/.credentials.yaml` exists; **not read** |
| DSH app data | `%APPDATA%\@deepseek-ai\dsh-desktop` exists |

`dsh plugin` forwards arguments to pnpm inside the profile directory
(`dsh plugin --profile <name> add <pkg>`), confirmed by `dsh plugin --help`.

The current editing session runs in Freebuff Desktop 0.0.212 (`FREEBUFF_APP_VERSION`),
not in DSH. Freebuff is the agent harness that executed this audit.

## 4. MCP servers

| Scope | Finding |
|---|---|
| `~/.mcp.json` | One server configured: `jetro` (contains an `env` block; values not printed, file not modified) |
| DSH profile | No MCP plugin or MCP server configuration found in the desktop profile |
| Open protocol note | No MCP tool from the audit is available to this session; none were invoked |

## 5. Skills and plugins on disk

| Location | Finding |
|---|---|
| `~/.agents/skills` | Many skills present (e.g. `agent-browser`, `mcp-builder`, `find-skills`, `documentation-writer`, `security-review`, `web-design-guidelines`, and others) |
| `~/.claude/plugins` | `plugin-directory-cache-v2.json` and `store` present; no Phase 0 plugin installed |
| Global npm packages | `agent-browser@0.39.0`, `@google/gemini-cli@0.51.0`, `gemini-cli-proxy@0.1.0`, **`rea-agents@6.5.0`** |
| Playwright browsers | None in `%LOCALAPPDATA%\ms-playwright` |
| `craft-anything` CLI | Not found on PATH; no `~/.dsh/plugins-data/craft-anything` checked/created |
| `craft-anything` DSH plugin | Not installed |

## 6. Python packages (verified with `python -m pip list`)

Present: `numpy 2.4.6`, `pandas 2.3.3`, `scipy 1.17.1`, `scikit-learn 1.9.0`,
`duckdb 1.5.4`, `pyarrow 24.0.0`, `ccxt 4.5.65`, `matplotlib 3.10.9`, `plotly 6.7.0`,
`fastapi 0.139.0`, `uvicorn 0.48.0`, `websockets 15.0.1`, `httpx 0.28.1`,
`requests 2.34.2`, `pydantic 2.13.4`, `pytest 9.1.1`, `certifi 2026.6.17`.

Not found: `polars`, `statsmodels`, `torch`, `nautilus_trader`, `hftbacktest`.
(Only key packages were queried; the full pip list was not exported.)

## 7. Workspace

| Item | Value |
|---|---|
| Session workspace | `C:\Users\nishant yadav` (the user's home directory) |
| Git repository | **No** (`git rev-parse` fails: not a git repository) |
| Existing content | Unrelated projects and scripts: `delta-ai-bot`, `delta_backtester`, `QuantDinger`, `TIGER_APEX`, `projects/{delta-swarm,grok-bot-trader,team10}`, `tradingview-mcp`, `yaduveer-portfolio`, many `*.py` and `*.md` files, `.jetro/`, `.claude/`, `.codex/`, `.gemini/`, etc. |
| New project folder | `yaduveer-quant-ai/` (created for Phase 0; no existing files changed) |

The workspace root is a personal home directory. The new project is isolated in
`yaduveer-quant-ai/`. Do not run `git init` in the home directory.

## 8. Session capabilities

Available to this agent session: terminal (Git Bash), filesystem read/write/edit,
web search and URL reader, a `researcher-web` subagent, image generation. No
`jet_*` canvas/MCP tools were present in the tool list of this session, so the
Jetro canvas features described in the workspace `AGENTS.md` were not used. All
outputs are files in the repository.

## 9. Network checks (2026-12-21)

| Endpoint | Result |
|---|---|
| `api.github.com` | Reachable; repo, license and latest-release metadata fetched |
| `registry.npmjs.org` | Reachable; `@playwright/mcp 0.0.88`, `rea-agents 7.2.0` metadata fetched |
| Binance developer docs (Spot, USD-M, COIN-M) | HTTP 202 (served behind a bot-protection layer) |
| Bybit V5 docs | HTTP 200 |
| Deribit docs | HTTP 200 |
| CoinGlass docs | HTTP 200 |
| OKX V5 docs | Direct `curl` returned 000; page loaded through the URL reader tool |
| Hyperliquid docs | Direct `curl` returned 000; page loaded through the URL reader tool |

No attempt was made to bypass bot protection.

## 10. Items that could not be verified

- Actual DeepSeek Harness plugin compatibility with Craft Anything (no installation attempted).
- DSH MCP client configuration format for version 0.3.0-rc.4 (no MCP plugin in profile).
- Functional state of the pre-installed `rea-agents@6.5.0` (not run).
- Contents of `.dsh/.credentials.yaml`, `.mcp.json` values and other credential stores (intentionally unread).
- Exchange rate limits and data licensing terms (URLs reachable; exact limits not verified in Phase 0).
- GPU capability (not required; Ryzen 3 7320U has integrated Radeon graphics).
