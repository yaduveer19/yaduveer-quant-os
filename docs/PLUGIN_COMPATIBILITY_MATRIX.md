# PLUGIN COMPATIBILITY MATRIX

Sources were checked on **2026-12-21** through the GitHub API, npm registry and the
repository README files. Third-party README content is treated as untrusted data.
Installed DSH version on this machine: **0.3.0-rc.4** (CLI at
`%LOCALAPPDATA%\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd`,
profile `desktop`, no plugins installed).

> No plugin was installed during Phase 0. Nothing below was executed.

## A. Craft Anything (upstream)

| Field | Value |
|---|---|
| Repository | `storytold/craft-anything` — https://github.com/storytold/craft-anything |
| License | Apache-2.0 per GitHub API (bridge README describes upstream as MIT/Apache-2.0 dual) |
| Latest release | v0.7.0, published 2026-12-08 |
| Stars / activity | 54,649 stars; last push 2026-12-21; not archived |
| Capability (as documented) | Reverse-research engine for software targets; pure Rust CLI with MCP mode; bridge README states 301 tools across 17 toolsets; evidence recording; optional rebuild by a coding agent |
| Windows support | Release assets include Windows portable CLI; the DSH bridge's `craft_install` supports Windows portable zip with SHA256 check |
| Permissions | Reads target files/binaries; can launch optional engines (Chromium, Java, GDB, Ghidra); network only for release download |
| Dependencies | Standalone binary; optional Chromium / Java 21+ / GDB / Ghidra; optional coding agent for `rebuild` |
| Security risks | Reads arbitrary local targets; "deep" mode can inspect internals. Default clean-room mode restricts tools. Only run on authorized targets. Ghidra is a large (~570 MB) download — defer |
| Token / memory overhead | CLI child process; MCP tool schemas: 30 tools (Essentials) by default, 38 in deep mode, up to 321 with `--all-tools` (approx. 346 KB schema per bridge README) |
| Decision | **Install later, through the DSH bridge only, after compatibility passes.** Do not install `--all-tools` or Ghidra |

## B. DSH Craft Anything bridge

| Field | Value |
|---|---|
| Repository | `Fanqi89/dsh-craft-anything` — https://github.com/Fanqi89/dsh-craft-anything |
| License | MIT |
| Latest release | **v0.7.3**, published 2026-11-23 (immutable tags per release) |
| Stars / activity | 597 stars; last push 2026-11-23 |
| Declared DSH compatibility | `engines.dsh >= 0.2.1-rc.2`; UI verified on 0.2.1-rc.5; README says 0.2.2-rc1+ uses stable APIs but was **not tested on a real machine**; last release predates DSH 0.3.0-rc.4 |
| Compatibility with this machine | **Not verified.** Installed DSH 0.3.0-rc.4 satisfies the declared range, but no version 0.3.x test exists and the bridge has not been updated since 2026-11-23 |
| Install command (for later, pinned) | `dsh plugin --profile desktop add github:Fanqi89/dsh-craft-anything#v0.7.3` |
| Required setup | Enable plugin, then `craft_install` (downloads official CLI to `~/.dsh/plugins-data/craft-anything/<version>/`, SHA256 verified against `SHA256SUMS.txt`) and `craft_status` / `doctor` |
| Permissions | Shell: `craft_cli` runs the CLI with an argument array (no shell). Filesystem: plugin data dir, CLI install dir, project output dir (default `Documents\Craft Anything`). Network: GitHub Releases download (with speed-tested mirrors, fallback to official). Local HTTP routes for status page on loopback only (`127.0.0.1:51404`) with Host/Origin/session/Bearer checks |
| Env vars | Optional: `CRAFT_ANYTHING_CLI`, `CRAFT_ANYTHING_HTTP_TOKEN`, `CRAFT_ANYTHING_MCP_ARGS`, `CRAFT_ANYTHING_COMPOSER_MODE`, `CRAFT_ANYTHING_COMPOSER_BRIDGE`, `CRAFT_ANYTHING_DRAIN_MS` |
| Dependencies | Uses DSH's own Node/Electron (`ELECTRON_RUN_AS_NODE=1`); no separate Node needed |
| Security concerns | Third-party downloader with GitHub mirror fallback; local admin HTTP API; can run local CLI. Mitigate with pinned tag, installer review, SHA256, Essentials-only tools, bridge off when unused |
| Token / memory overhead | 30 tool schemas by default; whitelist and bridge toggle available. CLI runs on demand |
| Decision | **HOLD — do not install in Phase 0.** Test compatibility with DSH 0.3.0-rc.4 in an isolated profile first; if slots/APIs changed, stop and report |

## C. REA — Reverse Engineer Anything

| Field | Value |
|---|---|
| Repository | `morluto/rea` — https://github.com/morluto/rea |
| License | MIT (third-party tools keep their own licenses; commercial tools such as IDA/Hopper need valid licenses) |
| Latest release | `rea-agents-7.2.0`, published 2026-12-17; npm `rea-agents` 7.2.0 |
| Node requirement | `^22.23.4 || ^24.22.1 || >=26.12.1`. Local Node is v24.15.0 — **not satisfied** |
| Local state | `rea-agents@6.5.0` already installed globally (older). Not tested |
| Setup method | `npx rea-agents setup` from a folder outside the analyzed project; backs up agent config first; supports many agents; manual MCP registration possible |
| Capability | Native binaries, JavaScript/Electron, websites, .NET, Android, firmware, runtime/network recordings; external providers Hopper/Ghidra/IDA/Kuna |
| Windows support | General Node CLI; specific provider support varies. Not verified on this machine |
| Permissions | Filesystem analysis, subprocess execution of external RE tools, MCP registration edits |
| Security risks | Agent-config modification during setup, optional external tools, broad target access |
| Token / memory overhead | Second MCP server with its own tool catalog; overlaps heavily with Craft Anything |
| Decision | **Later / optional — not installed.** Overlap with Craft Anything is high; adds a second MCP server with little unique value for this project. Revisit only if the Craft bridge fails or a specific RE need appears |

## D. Reverse API Engineer skill

| Field | Value |
|---|---|
| Repository | `borncode-app/reverse-api-engineer` — https://github.com/borncode-app/reverse-api-engineer |
| License | **None detected** by GitHub API (`license: None`). No LICENSE file found in the checked API data |
| Latest release | None (no releases) |
| Stars / activity | 1 star; last push 2026-06-15 |
| Contents (from SKILL.md) | Browser fetch/XHR/WebSocket hooking, endpoint testing, Python client template with retry/backoff, schema validation, Next.js RSC payload parsing, plus an "Anti-bot / WAF countermeasures" section (`curl_cffi`, browser fingerprint workarounds) |
| Legal / policy fit | **Conflicts with project policy** on WAF/anti-bot bypass. Also points at "undocumented or hidden" APIs |
| Decision | **REJECT — do not install or copy.** A clean, independently written internal skill can cover the legitimate workflow: authorized observation of our own app and public documented APIs, retry/backoff, schema validation, HAR capture, and legal guardrails. Write it in Phase 3 if needed |

## E. Microsoft Playwright MCP

| Field | Value |
|---|---|
| Repository | `microsoft/playwright-mcp` — https://github.com/microsoft/playwright-mcp |
| Package | `@playwright/mcp` 0.0.88; license Apache-2.0 |
| Latest release | v0.0.88, published 2026-12-17 |
| Stars / activity | 41,303 stars; last push 2026-12-21; active |
| Requirements | Node.js (local 24.15.0 works for this package); Chromium/Playwright browsers (not installed) |
| Use in this project | Browser-based tests of our own Tauri/React UI; inspecting public documentation pages; checking our own API clients |
| Permissions | Browser automation, local profile directory, screenshots, network requests from the browser |
| Security concerns | Use an isolated browser profile; never reuse personal cookies/sessions; do not point it at accounts without authorization |
| Token / memory overhead | One MCP server with a moderate tool list; Chromium disk use |
| Decision | **Later — install in Phase 2** when UI testing needs it. Not needed for Phase 0-1 |

## F. Official Model Context Protocol servers

| Field | Value |
|---|---|
| Repository | `modelcontextprotocol/servers` — https://github.com/modelcontextprotocol/servers |
| License | GitHub API reports `NOASSERTION` (the repository is a collection with per-server licenses; no single SPDX license) |
| Stars / activity | 93,069 stars; last push 2026-12-21 |
| Notes | The old npm package `@modelcontextprotocol/server-github` is **deprecated and archived** (2025.4.8, "Archived and unmaintained") |
| Decision | **Use only specific, maintained servers when a need exists.** Do not bulk-install reference servers. Each server needs its own license and security review |

## G. GitHub integration

| Field | Value |
|---|---|
| Official server | `github/github-mcp-server` — https://github.com/github/github-mcp-server |
| License | MIT |
| Latest release | v2.4.1, published 2026-12-17 |
| Stars / activity | 35,449 stars; last push 2026-12-21 |
| Capability | Repository browsing, files, commits, issues, pull requests, releases |
| Auth | GitHub token or OAuth through env/credential storage — exact variables to be read from the server README before configuration. Never paste tokens in chat or files |
| Permissions | Read-only scopes initially (fine-grained PAT, public repos only at first) |
| DSH status | No MCP server is configured in the DSH desktop profile. DSH MCP configuration format for 0.3.0-rc.4 must be verified before adding |
| Security concerns | Token scope, prompt injection from untrusted repo content, accidental write actions |
| Decision | **Later — Phase 1.** Public GitHub reads work today over HTTPS. Add the MCP server with read-only auth only after confirming the DSH MCP config format |

## Installation order (when approved)

1. Rust toolchain (not a plugin) — Phase 1.
2. `git init` + `.gitignore` inside `yaduveer-quant-ai/` — Phase 1.
3. GitHub MCP server (read-only fine-grained token) — Phase 1, after DSH MCP config check.
4. Playwright MCP + Chromium in an isolated profile — Phase 2.
5. Craft Anything bridge **only after** a DSH 0.3.0-rc.4 compatibility test; install pinned `#v0.7.3`, Essentials tools, clean-room mode; then `craft_install`, `craft_status`, `doctor` — Phase 1/2 at the earliest.
6. REA — deferred. Reverse API Engineer — rejected.

## Skill installation order (when approved)

1. None required for Phase 1. Existing skills in `~/.agents/skills` cover documentation, security review and browser basics.
2. Write our own internal skill for "authorized public API observation" in Phase 3 (clean-room, independently written).
3. Any skill copied from a third party needs a verified license and content review first.
