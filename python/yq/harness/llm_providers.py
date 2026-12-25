"""LLM provider registry and secure local settings for the trading harness.

Provider order is intentional: NVIDIA NIM is rank #1 and the default.
Secrets are stored only in gitignored ``config/local_secrets.json``.
GET responses expose only masked key status, never the raw key.
"""
from __future__ import annotations

import json
import os
import stat
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

DEFAULT_SECRETS_PATH = Path(__file__).resolve().parents[3] / "config" / "local_secrets.json"

# Ordered catalog. NVIDIA must remain index 0.
PROVIDER_CATALOG: List[Dict[str, Any]] = [
    {
        "id": "nvidia",
        "name": "NVIDIA NIM",
        "label": "NVIDIA (NIM) - Default",
        "rank": 1,
        "base_url": "https://integrate.api.nvidia.com/v1",
        "preset_models": [
            {"id": "minimaxai/minimax-m2", "label": "MiniMax M2"},
            {"id": "moonshotai/kimi-k2-instruct", "label": "Kimi K2 Instruct"},
            {"id": "z-ai/glm4.7", "label": "GLM 4.7"},
            {"id": "deepseek-ai/deepseek-r1", "label": "DeepSeek R1"},
            {"id": "meta/llama-3.3-70b-instruct", "label": "Llama 3.3 70B"},
        ],
        "allow_custom_model": True,
        "requires_key": True,
        "openai_compatible": True,
    },
    {
        "id": "google",
        "name": "Google Gemini",
        "label": "Google Gemini",
        "rank": 2,
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "preset_models": [
            {"id": "gemini-2.5-flash", "label": "Gemini 2.5 Flash"},
            {"id": "gemini-2.5-pro", "label": "Gemini 2.5 Pro"},
        ],
        "allow_custom_model": True,
        "requires_key": True,
        "openai_compatible": True,
    },
    {
        "id": "opencode",
        "name": "OpenCode",
        "label": "OpenCode",
        "rank": 3,
        "base_url": "",
        "preset_models": [],
        "allow_custom_model": True,
        "requires_key": True,
        "openai_compatible": True,
        "configurable_base_url": True,
    },
    {
        "id": "agni",
        "name": "Agni",
        "label": "Agni",
        "rank": 4,
        "base_url": "",
        "preset_models": [],
        "allow_custom_model": True,
        "requires_key": True,
        "openai_compatible": True,
        "configurable_base_url": True,
    },
    {
        "id": "ollama",
        "name": "Local Ollama",
        "label": "Local Ollama",
        "rank": 5,
        "base_url": "http://localhost:11434/v1",
        "preset_models": [
            {"id": "qwen2.5:7b", "label": "Qwen 2.5 7B"},
            {"id": "llama3.2:3b", "label": "Llama 3.2 3B"},
        ],
        "allow_custom_model": True,
        "requires_key": False,
        "openai_compatible": True,
    },
]

_PROVIDER_BY_ID = {p["id"]: p for p in PROVIDER_CATALOG}
DEFAULT_PROVIDER_ID = "nvidia"


def get_providers() -> List[Dict[str, Any]]:
    """Return a deep-ish copy of the ordered provider catalog (NVIDIA first)."""
    return [dict(p, preset_models=[dict(m) for m in p.get("preset_models", [])]) for p in PROVIDER_CATALOG]


def get_provider(provider_id: str) -> Optional[Dict[str, Any]]:
    return _PROVIDER_BY_ID.get((provider_id or "").strip().lower())


def default_model_for(provider_id: str) -> str:
    p = get_provider(provider_id) or _PROVIDER_BY_ID[DEFAULT_PROVIDER_ID]
    presets = p.get("preset_models") or []
    return presets[0]["id"] if presets else ""


def mask_api_key(key: Optional[str]) -> str:
    """Mask a key for display. Never returns the raw key."""
    if not key:
        return ""
    key = str(key)
    if key.startswith("nvapi-"):
        return "nvapi-****" + key[-4:] if len(key) > 4 else "nvapi-****"
    if len(key) <= 4:
        return "****"
    if len(key) <= 8:
        return "****" + key[-2:]
    return key[:4] + "****" + key[-4:]


def _read_secrets_file(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_llm_config(path: Optional[Path | str] = None) -> Dict[str, Any]:
    """Load active LLM settings from local secrets plus YQ_LLM_* env overrides."""
    file_path = Path(path) if path is not None else DEFAULT_SECRETS_PATH
    raw = _read_secrets_file(file_path)
    stored = raw.get("llm") if isinstance(raw.get("llm"), dict) else raw

    provider_id = str(stored.get("provider") or DEFAULT_PROVIDER_ID).strip().lower()
    if provider_id not in _PROVIDER_BY_ID:
        provider_id = DEFAULT_PROVIDER_ID
    provider = _PROVIDER_BY_ID[provider_id]

    base_url = str(stored.get("base_url") or provider.get("base_url") or "").strip()
    model = str(stored.get("model") or default_model_for(provider_id)).strip()
    api_key = str(stored.get("api_key") or "").strip()

    # Environment overrides take precedence.
    env_provider = os.environ.get("YQ_LLM_PROVIDER", "").strip().lower()
    if env_provider:
        provider_id = env_provider if env_provider in _PROVIDER_BY_ID else provider_id
        provider = _PROVIDER_BY_ID[provider_id]
    env_base = os.environ.get("YQ_LLM_API_BASE") or os.environ.get("YQ_LLM_BASE_URL")
    if env_base:
        base_url = env_base.strip()
    env_model = os.environ.get("YQ_LLM_MODEL", "").strip()
    if env_model:
        model = env_model
    env_key = os.environ.get("YQ_LLM_API_KEY")
    if env_key:
        api_key = env_key.strip()

    if not base_url:
        base_url = str(provider.get("base_url") or "").strip()
    if not model:
        model = default_model_for(provider_id)

    return {
        "provider": provider_id,
        "provider_name": provider.get("name", provider_id),
        "model": model,
        "base_url": base_url,
        "api_key": api_key,
        "requires_key": bool(provider.get("requires_key", True)),
        "has_key": bool(api_key),
        "key_masked": mask_api_key(api_key),
    }


def save_llm_config(
    provider: str,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    api_key: Optional[str] = None,
    path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """Atomically save LLM settings to gitignored local_secrets.json.

    A blank/None api_key preserves an existing key for the same provider.
    """
    file_path = Path(path) if path is not None else DEFAULT_SECRETS_PATH
    provider_id = (provider or DEFAULT_PROVIDER_ID).strip().lower()
    p = get_provider(provider_id)
    if p is None:
        raise ValueError(f"Unknown LLM provider: {provider}")

    raw = _read_secrets_file(file_path)
    existing = raw.get("llm") if isinstance(raw.get("llm"), dict) else {}
    existing_provider = str(existing.get("provider") or "").strip().lower()
    existing_key = str(existing.get("api_key") or "").strip()

    resolved_base = (base_url or "").strip() or str(p.get("base_url") or "").strip() or str(existing.get("base_url") or "").strip()
    resolved_model = (model or "").strip() or default_model_for(provider_id)
    if api_key is not None and str(api_key).strip():
        resolved_key = str(api_key).strip()
    elif existing_provider == provider_id:
        resolved_key = existing_key
    else:
        resolved_key = ""

    payload = dict(raw)
    payload["llm"] = {
        "provider": provider_id,
        "model": resolved_model,
        "base_url": resolved_base,
        "api_key": resolved_key,
    }
    file_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=file_path.name + ".", suffix=".tmp", dir=str(file_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, sort_keys=True)
        try:
            os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        os.replace(tmp, file_path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return load_llm_config(file_path)


def public_llm_payload(path: Optional[Path | str] = None, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build the safe GET payload: ordered providers + masked active key status."""
    cfg = config or load_llm_config(path)
    providers = get_providers()
    for p in providers:
        p["is_active"] = p["id"] == cfg["provider"]
        p["default_model"] = default_model_for(p["id"])
    return {
        "providers": providers,
        "active_provider": cfg["provider"],
        "active_provider_name": cfg.get("provider_name"),
        "active_model": cfg["model"],
        "base_url": cfg["base_url"],
        "has_key": bool(cfg.get("api_key")),
        "key_masked": mask_api_key(cfg.get("api_key")),
        "requires_key": cfg.get("requires_key", True),
        "live_trading_locked": True,
    }


def test_llm_connection(
    config: Optional[Dict[str, Any]] = None,
    path: Optional[Path | str] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Send a tiny prompt to the configured provider. Never returns the key."""
    cfg = config or load_llm_config(path)
    base = str(cfg.get("base_url") or "").rstrip("/")
    model = str(cfg.get("model") or "")
    key = str(cfg.get("api_key") or "")
    started = time.perf_counter()

    if not base:
        return {"ok": False, "latency_ms": 0, "model": model, "error": "Base URL is not configured."}
    if not model:
        return {"ok": False, "latency_ms": 0, "model": model, "error": "Model is not configured."}
    if cfg.get("requires_key", True) and not key:
        return {"ok": False, "latency_ms": 0, "model": model, "error": "API key is not configured."}

    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with OK."}],
        "temperature": 0,
        "max_tokens": 8,
    }
    try:
        r = httpx.post(base + "/chat/completions", headers=headers, json=payload, timeout=timeout)
        latency_ms = int((time.perf_counter() - started) * 1000)
        if r.status_code != 200:
            body = (r.text or "")[:160].replace("\n", " ")
            return {"ok": False, "latency_ms": latency_ms, "model": model, "error": f"HTTP {r.status_code}: {body}"}
        data = r.json()
        reply = ""
        try:
            reply = data.get("choices", [{}])[0].get("message", {}).get("content", "") or ""
        except Exception:
            reply = ""
        return {
            "ok": True,
            "latency_ms": latency_ms,
            "model": model,
            "provider": cfg.get("provider"),
            "reply_preview": str(reply)[:120],
        }
    except Exception as exc:
        latency_ms = int((time.perf_counter() - started) * 1000)
        return {"ok": False, "latency_ms": latency_ms, "model": model, "error": f"{type(exc).__name__}: {exc}"[:240]}
