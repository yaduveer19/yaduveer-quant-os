"""Clean-Room Read-Only Agent Harness Tool Registry (Phase 24).

Strictly original clean-room implementation inspired by modern coding-agent
harnesses. Provides sandboxed, read-only repository inspection tools for the
Desktop OS Agent Harness drawer.

Security invariants:
- Strictly sandboxed inside REPO_ROOT (blocks ``..``, absolute paths, symlinks escaping root).
- Blocks ``.git``, ``config/local_secrets.json``, ``.env``, private keys, and credential files.
- Redacts secret/token-like literals from file contents before returning.
- No shell command execution.
- No arbitrary file writes (any mutating proposal carries ``approval_required=True`` and is blocked).
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..core import PROJECT_ROOT

REPO_ROOT: Path = PROJECT_ROOT.resolve()

_MAX_READ_BYTES = 2 * 1024 * 1024  # 2 MiB safety cap
_MAX_READ_LINES = 400
_MAX_LIST_LIMIT = 500

_SKIP_DIR_NAMES = frozenset({
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".pytest_cache",
    ".mypy_cache",
})

_BLOCKED_SEGMENTS = frozenset({
    ".git",
    ".hg",
    ".svn",
    ".env",
    "local_secrets.json",
    "secrets.json",
    "credentials.json",
    ".npmrc",
    ".pypirc",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
})

_BLOCKED_SUFFIXES = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".kdbx",
)

_BLOCKED_REL_PATHS = frozenset({
    "config/local_secrets.json",
    "config/local.json",
})

# Patterns for redacting embedded secrets/tokens in returned source text
_SECRET_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bgsk_[A-Za-z0-9_\-]{16,}\b"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"), "[REDACTED_HF_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{16,}\b"), "[REDACTED_SLACK_TOKEN]"),
    # Embedded credentials in URLs: scheme://user:pass@host
    (re.compile(r"(https?://)([^/\s:@]+:[^/\s@]+)@"), r"\1[REDACTED]@"),
    # Bearer tokens in headers/literals
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]{16,}"), r"\1[REDACTED]"),
    # Quoted secret assignments: api_key = "long_secret_value"
    (
        re.compile(
            r'(?i)(["\']?(?:api_?key|api_?secret|secret_?key|access_?token|auth_?token|private_?key|password|client_?secret)["\']?\s*[:=]\s*["\'])'
            r'([A-Za-z0-9+/=._\-]{12,})'
            r'(["\'])'
        ),
        r"\1[REDACTED]\3",
    ),
)


def _is_blocked_rel_path(rel_posix: str) -> Optional[str]:
    norm = rel_posix.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/").lower()
    if norm in _BLOCKED_REL_PATHS:
        return f"Access denied: {rel_posix} is a protected secret file."
    parts = [p for p in norm.split("/") if p]
    for p in parts:
        if p in _BLOCKED_SEGMENTS:
            return f"Access denied: path segment '{p}' is blocked."
        if p.startswith(".env.") or p == ".env":
            return f"Access denied: environment file '{p}' is blocked."
        if p.startswith(("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa")):
            return f"Access denied: key file '{p}' is blocked."
        if "local_secrets" in p:
            return f"Access denied: secret file '{p}' is blocked."
        if p.endswith(_BLOCKED_SUFFIXES):
            return f"Access denied: key/certificate file '{p}' is blocked."
    return None


def _resolve_sandboxed_path(
    rel_path: str,
    *,
    allow_root: bool = False,
) -> Tuple[Optional[Path], Optional[str], Optional[str]]:
    """Validate and resolve a repo-relative path inside ``REPO_ROOT``.

    Returns ``(resolved_path, normalized_rel_posix, error_message)``.
    """
    if rel_path is None:
        rel_path = ""
    raw = str(rel_path)
    if "\x00" in raw:
        return None, None, "Access denied: null byte in path."

    cleaned = raw.strip().replace("\\", "/")
    if cleaned in ("", "."):
        if allow_root:
            return REPO_ROOT, "", None
        return None, None, "Access denied: empty file path."

    # Block absolute paths, drive letters, and UNC paths before resolving.
    if cleaned.startswith("/") or os.path.isabs(raw) or (len(cleaned) >= 2 and cleaned[1] == ":"):
        return None, None, "Access denied: absolute paths are not allowed."

    raw_parts = [p for p in cleaned.split("/") if p not in ("", ".")]
    if any(p == ".." for p in raw_parts):
        return None, None, "Access denied: path traversal ('..') is blocked."

    norm_rel = "/".join(raw_parts)
    blocked = _is_blocked_rel_path(norm_rel)
    if blocked:
        return None, None, blocked

    candidate = (REPO_ROOT / norm_rel).resolve()
    if candidate != REPO_ROOT and REPO_ROOT not in candidate.parents:
        return None, None, "Access denied: resolved path escapes repository root."

    # Re-check resolved relative path (catches symlinks pointing to blocked files).
    if candidate != REPO_ROOT:
        resolved_rel = candidate.relative_to(REPO_ROOT).as_posix()
        blocked_after = _is_blocked_rel_path(resolved_rel)
        if blocked_after:
            return None, None, blocked_after
        return candidate, resolved_rel, None

    if allow_root:
        return REPO_ROOT, "", None
    return None, None, "Access denied: path resolves to repository root."


def redact_secrets(text: str) -> Tuple[str, int]:
    """Redact common API key / token patterns from text."""
    redacted = text
    total = 0
    for pattern, replacement in _SECRET_PATTERNS:
        redacted, count = pattern.subn(replacement, redacted)
        total += count
    return redacted, total


def list_repo_files(subdir: str = "", limit: int = 200) -> Dict[str, Any]:
    """List repository files inside a sandboxed subdirectory (read-only)."""
    target, norm_rel, err = _resolve_sandboxed_path(subdir, allow_root=True)
    if err or target is None:
        return {"ok": False, "blocked": True, "error": err or "Invalid path."}

    if not target.exists():
        return {"ok": False, "blocked": False, "error": f"Directory not found: {norm_rel or '.'}"}
    if not target.is_dir():
        return {"ok": False, "blocked": False, "error": f"Not a directory: {norm_rel}"}

    try:
        cap = max(1, min(_MAX_LIST_LIMIT, int(limit)))
    except (TypeError, ValueError):
        cap = 200

    files: List[str] = []
    truncated = False
    for root_str, dirnames, filenames in os.walk(target):
        # Prune skipped/blocked directories in-place.
        dirnames[:] = sorted(
            d for d in dirnames
            if d.lower() not in _SKIP_DIR_NAMES and d.lower() not in _BLOCKED_SEGMENTS
        )
        root_p = Path(root_str).resolve()
        if root_p != REPO_ROOT and REPO_ROOT not in root_p.parents:
            continue
        for fname in sorted(filenames):
            fp = root_p / fname
            try:
                rel = fp.relative_to(REPO_ROOT).as_posix()
            except ValueError:
                continue
            if _is_blocked_rel_path(rel):
                continue
            files.append(rel)
            if len(files) >= cap:
                truncated = True
                break
        if truncated:
            break

    return {
        "ok": True,
        "subdir": norm_rel,
        "files": files,
        "count": len(files),
        "truncated": truncated,
        "sandbox_root_name": REPO_ROOT.name,
        "read_only": True,
    }


def read_repo_file_safe(
    rel_path: str,
    start_line: int = 1,
    end_line: int = 200,
) -> Dict[str, Any]:
    """Read a line range from a sandboxed repository file with secret redaction."""
    target, norm_rel, err = _resolve_sandboxed_path(rel_path, allow_root=False)
    if err or target is None or norm_rel is None:
        return {"ok": False, "blocked": True, "error": err or "Invalid path."}

    if not target.exists():
        return {"ok": False, "blocked": False, "error": f"File not found: {norm_rel}"}
    if not target.is_file():
        return {"ok": False, "blocked": False, "error": f"Not a regular file: {norm_rel}"}

    try:
        size = target.stat().st_size
    except OSError as exc:
        return {"ok": False, "blocked": False, "error": str(exc)}
    if size > _MAX_READ_BYTES:
        return {"ok": False, "blocked": True, "error": f"File exceeds read limit ({_MAX_READ_BYTES} bytes)."}

    try:
        raw_bytes = target.read_bytes()
    except OSError as exc:
        return {"ok": False, "blocked": False, "error": str(exc)}
    if b"\x00" in raw_bytes[:4096]:
        return {"ok": False, "blocked": True, "error": "Binary files cannot be read as text."}

    text = raw_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()
    total_lines = len(lines)

    try:
        s = max(1, int(start_line))
    except (TypeError, ValueError):
        s = 1
    try:
        e = int(end_line)
    except (TypeError, ValueError):
        e = s + 199
    if e < s:
        e = s
    if (e - s + 1) > _MAX_READ_LINES:
        e = s + _MAX_READ_LINES - 1

    slice_lines = lines[s - 1 : e]
    joined = "\n".join(slice_lines)
    redacted, redacted_count = redact_secrets(joined)

    return {
        "ok": True,
        "path": norm_rel,
        "start_line": s,
        "end_line": min(e, total_lines) if total_lines else 0,
        "total_lines": total_lines,
        "content": redacted,
        "redacted_count": redacted_count,
        "read_only": True,
    }


def _safe_git(args: List[str]) -> Optional[str]:
    """Run a fixed read-only git inspection command without shell or remote URLs."""
    allowed_cmds = {
        ("rev-parse", "--short", "HEAD"),
        ("branch", "--show-current"),
        ("status", "--short"),
    }
    if tuple(args) not in allowed_cmds:
        return None
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=5,
            shell=False,
        )
        if proc.returncode != 0:
            return None
        return proc.stdout.strip()
    except Exception:
        return None


def _count_files(rel_dir: str, suffix: str) -> int:
    target = (REPO_ROOT / rel_dir).resolve()
    if not target.exists() or not target.is_dir():
        return 0
    count = 0
    for root_str, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIR_NAMES]
        for fname in filenames:
            if fname.endswith(suffix):
                count += 1
    return count


def repo_health_summary() -> Dict[str, Any]:
    """Return read-only repository health summary without exposing any secrets or remote URLs."""
    head = _safe_git(["rev-parse", "--short", "HEAD"])
    branch = _safe_git(["branch", "--show-current"])
    status_raw = _safe_git(["status", "--short"]) or ""
    status_lines = [ln for ln in status_raw.splitlines() if ln.strip()]

    governance_mode = "SHADOW_DRY_RUN"
    risk_profile = "BALANCED"
    active_exchange = "delta_india"
    try:
        from ..execution import exchange_settings as _es
        cfg = _es.load_exchange_config()
        governance_mode = str(cfg.get("mode") or "SHADOW_DRY_RUN").upper()
        risk_profile = str(cfg.get("profile") or "BALANCED").upper()
        active_exchange = str(cfg.get("active_exchange") or "delta_india").lower()
    except Exception:
        pass

    return {
        "ok": True,
        "repo": REPO_ROOT.name,
        "git": {
            "branch": branch,
            "head": head,
            "dirty_count": len(status_lines),
            "status_short": status_lines[:100],
        },
        "counts": {
            "python_modules": _count_files("python/yq", ".py"),
            "tests": _count_files("tests", ".py"),
            "desktop_files": _count_files("desktop", ".py") + _count_files("desktop", ".js") + _count_files("desktop", ".html"),
        },
        "governance": {
            "mode": governance_mode,
            "risk_profile": risk_profile,
            "active_exchange": active_exchange,
            "read_only_tools": True,
            "shell_execution_enabled": False,
        },
        "read_only": True,
    }


def _propose_file_patch_stub(**_kwargs: Any) -> Dict[str, Any]:
    return {
        "ok": False,
        "blocked": True,
        "approval_required": True,
        "error": "Mutating tool proposals require explicit human approval and cannot execute inside the read-only harness.",
    }


_TOOL_REGISTRY: Dict[str, Dict[str, Any]] = {
    "list_repo_files": {
        "name": "list_repo_files",
        "description": "List repository files inside a sandboxed subdirectory (blocks secrets, .env, .git, and traversal).",
        "read_only": True,
        "approval_required": False,
        "parameters": {
            "subdir": {"type": "string", "default": "", "description": "Repo-relative subdirectory"},
            "limit": {"type": "integer", "default": 200, "maximum": _MAX_LIST_LIMIT},
        },
        "allowed_args": frozenset({"subdir", "limit"}),
        "handler": list_repo_files,
    },
    "read_repo_file_safe": {
        "name": "read_repo_file_safe",
        "description": "Read a line range from a sandboxed text file with automatic secret/token redaction.",
        "read_only": True,
        "approval_required": False,
        "parameters": {
            "rel_path": {"type": "string", "required": True, "description": "Repo-relative file path"},
            "start_line": {"type": "integer", "default": 1},
            "end_line": {"type": "integer", "default": 200},
        },
        "allowed_args": frozenset({"rel_path", "start_line", "end_line"}),
        "handler": read_repo_file_safe,
    },
    "repo_health_summary": {
        "name": "repo_health_summary",
        "description": "Return git HEAD/branch/status (no remote URLs or credentials), module counts, and governance mode.",
        "read_only": True,
        "approval_required": False,
        "parameters": {},
        "allowed_args": frozenset(),
        "handler": repo_health_summary,
    },
    "propose_file_patch": {
        "name": "propose_file_patch",
        "description": "Placeholder for mutating patch proposals — always requires explicit human approval and never executes automatically.",
        "read_only": False,
        "approval_required": True,
        "parameters": {
            "rel_path": {"type": "string", "required": True},
            "summary": {"type": "string", "required": True},
        },
        "allowed_args": frozenset({"rel_path", "summary"}),
        "handler": _propose_file_patch_stub,
    },
}


def list_available_tools() -> List[Dict[str, Any]]:
    """Return metadata for all registered clean-room harness tools."""
    out: List[Dict[str, Any]] = []
    for spec in _TOOL_REGISTRY.values():
        out.append({
            "name": spec["name"],
            "description": spec["description"],
            "read_only": bool(spec["read_only"]),
            "approval_required": bool(spec["approval_required"]),
            "parameters": spec["parameters"],
        })
    return out


def run_tool(name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Dispatch an allowlisted clean-room harness tool safely."""
    tool_name = str(name or "").strip()
    spec = _TOOL_REGISTRY.get(tool_name)
    if spec is None:
        return {
            "ok": False,
            "blocked": True,
            "error": f"TOOL_NOT_ALLOWED: {tool_name!r}",
            "allowed_tools": list(_TOOL_REGISTRY.keys()),
        }

    if spec["approval_required"]:
        return {
            "ok": False,
            "blocked": True,
            "approval_required": True,
            "tool": tool_name,
            "error": "APPROVAL_REQUIRED: Mutating actions are blocked in the clean-room read-only harness.",
        }

    if args is None:
        call_args: Dict[str, Any] = {}
    elif isinstance(args, dict):
        call_args = args
    else:
        return {"ok": False, "blocked": True, "tool": tool_name, "error": "args must be a JSON object."}

    unexpected = sorted(set(call_args.keys()) - set(spec["allowed_args"]))
    if unexpected:
        return {
            "ok": False,
            "blocked": True,
            "tool": tool_name,
            "error": f"Unexpected arguments: {', '.join(unexpected)}",
        }

    handler: Callable[..., Dict[str, Any]] = spec["handler"]
    try:
        res = handler(**call_args)
    except TypeError as exc:
        return {"ok": False, "blocked": False, "tool": tool_name, "error": f"Invalid arguments: {exc}"}
    except Exception as exc:
        return {"ok": False, "blocked": False, "tool": tool_name, "error": f"Tool execution error: {exc}"}

    return {"tool": tool_name, "approval_required": False, "read_only": True, **res}
