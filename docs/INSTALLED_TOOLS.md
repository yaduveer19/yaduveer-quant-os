# INSTALLED TOOLS

Verified on 2026-12-21 on this machine. "Found" means the command or directory was
observed in this audit. It does not mean the tool was tested for this project.

## 1. System tools

| Tool | Version | Found | Project use |
|---|---|---|---|
| Windows 11 Pro | 10.0.26300 x64 | Yes | Target OS |
| PowerShell | Windows PowerShell (`powershell.exe`) | Yes | System inspection |
| Git | 2.56.0.windows.2 | Yes | Source control (project folder not yet a git repo) |
| Git Bash (MINGW64) | 3.6.10 | Yes | Terminal |
| VS Code | 1.151.1 | Yes | Editor |
| Docker | - | No | Not needed in Phase 0-1 |
| Rust / Cargo / rustup | - | No | Required for data plane and Tauri (see `MISSING_DEPENDENCIES.md`) |

## 2. Language runtimes

| Runtime | Version | Notes |
|---|---|---|
| Python (`python`) | 3.14.5 | default; pip 26.2.1 |
| Python (`python3`) | 3.13.14 | second install on PATH |
| Node.js | v24.15.0 | npm 11.12.1, npx 11.12.1 |
| DSH bundled Node | 24.22.3 | inside DeepSeek Harness runtime |
| Bun | bundled with Freebuff | not on PATH |

Node 24.15.0 is older than the `Node ^24.22.1` requirement of `rea-agents@7.2.0`.

## 3. Python packages found

| Package | Version | Phase it helps |
|---|---|---|
| numpy | 2.4.6 | Quant math, research |
| pandas | 2.3.3 | Research data frames |
| scipy | 1.17.1 | Statistics, optimization, distributions |
| scikit-learn | 1.9.0 | ML baselines, calibration |
| duckdb | 1.5.4 | Analytical queries over Parquet |
| pyarrow | 24.0.0 | Parquet I/O |
| ccxt | 4.5.65 | Exchange REST/WS abstraction (secondary to native adapters) |
| fastapi / uvicorn | 0.139.0 / 0.48.0 | Local research APIs if needed |
| websockets | 15.0.1 | Python-side feed tooling |
| httpx / requests | 0.28.1 / 2.34.2 | REST calls |
| pydantic | 2.13.4 | Typed schemas |
| pytest | 9.1.1 | Unit tests |
| matplotlib / plotly | 3.10.9 / 6.7.0 | Research charts |
| certifi | 2026.6.17 | TLS CA bundle |

## 4. Node global packages

| Package | Version | Notes |
|---|---|---|
| agent-browser | 0.39.0 | Browser automation CLI; available |
| @google/gemini-cli | 0.51.0 | Unrelated to this project |
| gemini-cli-proxy | 0.1.0 | Unrelated to this project |
| rea-agents | 6.5.0 | Pre-existing global install; not part of Phase 0 |

## 5. DeepSeek Harness

| Item | Value |
|---|---|
| Desktop app | `%LOCALAPPDATA%\Programs\DeepSeek Harness\DeepSeek Harness.exe` |
| CLI | `%LOCALAPPDATA%\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd` (not on PATH) |
| Version | 0.3.0-rc.4 |
| Profile | `desktop` at `~/.dsh/profiles/desktop` |
| Plugins | None |
| Default model | provider `nvidia` / `moonshotai/kimi-k3.1-pro` |

## 6. MCP servers and skills

| Item | Status |
|---|---|
| MCP server `jetro` in `~/.mcp.json` | Present (env values not inspected) |
| DSH MCP servers | None configured |
| Skills in `~/.agents/skills` | Many, including `agent-browser`, `mcp-builder`, `find-skills`, `documentation-writer`, `security-review`, `web-design-guidelines` |
| `~/.claude/plugins` | Cache/store present; no project plugin installed |

## 7. This project's Phase 0 tools

| Tool | Path |
|---|---|
| Formula check script | `scripts/phase0_formula_check.py` (Python stdlib only; ran successfully) |
