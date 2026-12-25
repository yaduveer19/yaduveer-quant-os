"""LLM provider registry and secure local settings for the trading harness.

Provider order is intentional: NVIDIA NIM is rank #1 and the default.
Secrets are stored only in gitignored ``config/local_secrets.json``.
Each provider keeps its own saved key under ``llm.provider_keys[provider_id]``
so switching providers in the UI never overwrites another provider's key.
GET responses expose only masked key status, never the raw key.
"""
from __future__ import annotations

import json
import os
import stat
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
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

# Models discovery cache: (provider_id, base_url) -> {"ts": float, "data": dict}
MODEL_DISCOVERY_TTL = 600.0
_models_cache: Dict[Any, Dict[str, Any]] = {}

# Preferred chat families ranked at the top of live NVIDIA lists.
_PREFERRED_FAMILIES = (
    "minimax",
    "kimi",
    "moonshot",
    "glm",
    "z-ai",
    "deepseek",
    "qwen",
    "llama",
    "mistral",
    "mixtral",
)
# Non-chat model name fragments filtered out of discovery (embeddings/audio/etc.).
_NON_CHAT_FRAGMENTS = (
    "embed",
    "rerank",
    "reward",
    "bge-",
    "whisper",
    "tts",
    "audio",
    "diffusion",
    "sdxl",
    "stable-diffusion",
    "deplot",
    "kosmos",
    "fuyu",
    "ocr",
    "parse-",
    "riva",
    "parakeet",
    "canary",
)

MAX_DISCOVERED_MODELS = 60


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


def _write_secrets_file(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, sort_keys=True)
        try:
            os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _stored_llm(file_path: Path) -> Dict[str, Any]:
    raw = _read_secrets_file(file_path)
    llm = raw.get("llm")
    return llm if isinstance(llm, dict) else {}


def _provider_keys_map(llm: Dict[str, Any]) -> Dict[str, str]:
    src = llm.get("provider_keys") if isinstance(llm.get("provider_keys"), dict) else {}
    out: Dict[str, str] = {}
    for k, v in src.items():
        if isinstance(k, str) and isinstance(v, str) and v.strip():
            out[k.strip().lower()] = v.strip()
    return out


def _saved_key_for(provider_id: str, llm: Dict[str, Any]) -> str:
    """Resolve a provider's saved key from provider_keys (or legacy api_key)."""
    pid = (provider_id or "").strip().lower()
    keys = _provider_keys_map(llm)
    if keys.get(pid):
        return keys[pid]
    active = str(llm.get("provider") or "").strip().lower()
    if (not active or active == pid) and llm.get("api_key"):
        return str(llm.get("api_key") or "").strip()
    return ""


def get_saved_provider_key(provider_id: str, path: Optional[Path | str] = None) -> str:
    """Return the saved raw key for a provider (never log or return in API output)."""
    file_path = Path(path) if path is not None else DEFAULT_SECRETS_PATH
    return _saved_key_for(provider_id, _stored_llm(file_path))


def load_llm_config(path: Optional[Path | str] = None) -> Dict[str, Any]:
    """Load active LLM settings from local secrets plus YQ_LLM_* env overrides."""
    file_path = Path(path) if path is not None else DEFAULT_SECRETS_PATH
    stored = _stored_llm(file_path)

    provider_id = str(stored.get("provider") or DEFAULT_PROVIDER_ID).strip().lower()
    if provider_id not in _PROVIDER_BY_ID:
        provider_id = DEFAULT_PROVIDER_ID
    provider = _PROVIDER_BY_ID[provider_id]

    base_url = str(stored.get("base_url") or provider.get("base_url") or "").strip()
    model = str(stored.get("model") or default_model_for(provider_id)).strip()
    api_key = _saved_key_for(provider_id, stored)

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

    Each provider's key is preserved in ``llm.provider_keys[provider_id]``.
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
    existing_key = _saved_key_for(provider_id, existing)
    provider_keys = _provider_keys_map(existing)

    resolved_base = (base_url or "").strip() or str(p.get("base_url") or "").strip()
    if not resolved_base and existing_provider == provider_id:
        resolved_base = str(existing.get("base_url") or "").strip()
    resolved_model = (model or "").strip() or default_model_for(provider_id)

    if api_key is not None and str(api_key).strip():
        resolved_key = str(api_key).strip()
    else:
        resolved_key = existing_key

    if resolved_key:
        provider_keys[provider_id] = resolved_key

    payload = dict(raw)
    payload["llm"] = {
        "provider": provider_id,
        "model": resolved_model,
        "base_url": resolved_base,
        "api_key": resolved_key,
        "provider_keys": provider_keys,
    }
    _write_secrets_file(file_path, payload)
    return load_llm_config(file_path)


def public_llm_payload(path: Optional[Path | str] = None, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build the safe GET payload: ordered providers + masked active key status."""
    file_path = Path(path) if path is not None else DEFAULT_SECRETS_PATH
    cfg = config or load_llm_config(file_path)
    llm = _stored_llm(file_path)
    providers = get_providers()
    key_status: Dict[str, Any] = {}
    for p in providers:
        p["is_active"] = p["id"] == cfg["provider"]
        p["default_model"] = default_model_for(p["id"])
        saved = _saved_key_for(p["id"], llm) if not (p["id"] == cfg["provider"] and cfg.get("api_key")) else str(cfg.get("api_key") or "")
        p["has_key"] = bool(saved)
        p["key_masked"] = mask_api_key(saved)
        key_status[p["id"]] = {"has_key": bool(saved), "key_masked": mask_api_key(saved)}
    return {
        "providers": providers,
        "provider_key_status": key_status,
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


# ---------------------------------------------------------------------------
# Phase 22 — Live multi-provider model discovery
# ---------------------------------------------------------------------------


def _discovery_base_and_key(provider_id: str, file_path: Path) -> Dict[str, Any]:
    p = get_provider(provider_id)
    if p is None:
        raise ValueError(f"Unknown LLM provider: {provider_id}")
    llm = _stored_llm(file_path)
    active = str(llm.get("provider") or "").strip().lower()
    base_url = str(p.get("base_url") or "").strip()
    if p.get("configurable_base_url") and active == provider_id:
        base_url = str(llm.get("base_url") or "").strip() or base_url
    key = _saved_key_for(provider_id, llm)
    env_key = os.environ.get("YQ_LLM_API_KEY")
    if env_key and active == provider_id:
        key = env_key.strip()
    return {"provider": p, "base_url": base_url, "api_key": key}


def _is_chat_capable(model_id: str) -> bool:
    low = (model_id or "").lower()
    if not low:
        return False
    return not any(frag in low for frag in _NON_CHAT_FRAGMENTS)


def _model_priority(model_id: str) -> int:
    """Lower number = ranked higher. Preferred families come first."""
    low = (model_id or "").lower()
    for idx, fam in enumerate(_PREFERRED_FAMILIES):
        if fam in low:
            return idx
    return len(_PREFERRED_FAMILIES) + 5


def _short_label(model_id: str) -> str:
    return model_id.split("/")[-1] if "/" in model_id else model_id


def _rank_models(model_ids: List[str]) -> List[Dict[str, Any]]:
    seen = set()
    unique = []
    for mid in model_ids:
        mid = str(mid or "").strip()
        if not mid or mid in seen:
            continue
        if not _is_chat_capable(mid):
            continue
        seen.add(mid)
        unique.append(mid)
    unique.sort(key=lambda m: (_model_priority(m), m.lower()))
    out = []
    for mid in unique[:MAX_DISCOVERED_MODELS]:
        prio = _model_priority(mid)
        out.append({
            "id": mid,
            "label": _short_label(mid),
            "priority": prio,
            "tier": "preferred" if prio < len(_PREFERRED_FAMILIES) else "other",
        })
    return out


def _preset_models_payload(provider_id: str) -> List[Dict[str, Any]]:
    p = get_provider(provider_id) or {}
    out = []
    for idx, m in enumerate(p.get("preset_models") or []):
        out.append({
            "id": m.get("id"),
            "label": m.get("label") or m.get("id"),
            "priority": idx,
            "tier": "preferred",
        })
    return out


def discover_provider_models(
    provider_id: str,
    timeout: float = 10.0,
    path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """Live-fetch chat model ids from ``<base_url>/models`` (cached 10 minutes).

    Ranks MiniMax, Kimi, GLM, DeepSeek, Qwen, Llama and Mistral at the top for
    NVIDIA. Falls back gracefully to preset models when offline or unauthorized.
    """
    pid = (provider_id or DEFAULT_PROVIDER_ID).strip().lower()
    file_path = Path(path) if path is not None else DEFAULT_SECRETS_PATH
    try:
        info = _discovery_base_and_key(pid, file_path)
    except ValueError as exc:
        return {
            "ok": False, "provider": pid, "models": [], "count": 0,
            "source": "preset", "live": False, "cached": False,
            "has_key": False, "key_masked": "", "error": str(exc),
        }
    p = info["provider"]
    base_url = info["base_url"]
    api_key = info["api_key"]

    cache_key = (pid, base_url)
    now = time.time()
    cached = _models_cache.get(cache_key)
    if cached is not None and (now - cached["ts"]) < MODEL_DISCOVERY_TTL:
        out = dict(cached["data"])
        out["cached"] = True
        out["has_key"] = bool(api_key)
        out["key_masked"] = mask_api_key(api_key)
        return out

    error = None
    models: List[Dict[str, Any]] = []
    live = False
    if base_url:
        headers = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = "Bearer " + api_key
        try:
            r = httpx.get(base_url.rstrip("/") + "/models", headers=headers, timeout=timeout)
            if r.status_code == 200:
                payload = r.json()
                items = []
                if isinstance(payload, dict):
                    items = payload.get("data") or payload.get("models") or []
                elif isinstance(payload, list):
                    items = payload
                ids = []
                for it in items:
                    if isinstance(it, dict):
                        mid = it.get("id") or it.get("name") or ""
                    else:
                        mid = str(it)
                    if mid:
                        ids.append(mid)
                models = _rank_models(ids)
                if models:
                    live = True
                else:
                    error = "Provider returned no chat-capable models."
            else:
                error = f"HTTP {r.status_code}: {(r.text or '')[:140]}"
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"[:200]
    else:
        error = "Base URL is not configured."

    if not live:
        models = _preset_models_payload(pid)

    out = {
        "ok": bool(models),
        "provider": pid,
        "provider_name": p.get("name", pid),
        "base_url": base_url,
        "models": models,
        "count": len(models),
        "source": "live" if live else "preset",
        "live": live,
        "cached": False,
        "has_key": bool(api_key),
        "key_masked": mask_api_key(api_key),
        "fetched_at": int(now),
    }
    if error:
        out["error"] = error
    if live:
        _models_cache[cache_key] = {"ts": now, "data": dict(out)}
    return out


def clear_model_discovery_cache() -> None:
    _models_cache.clear()


def _verify_candidate_order(discovered_ids: List[str], current_model: Optional[str], max_candidates: int) -> List[str]:
    """Order candidates: current model, preferred families, instruct-style, then rest."""
    out: List[str] = []
    if current_model:
        out.append(current_model)
    preferred = [m for m in discovered_ids if _model_priority(m) < len(_PREFERRED_FAMILIES)]
    instruct_like = [
        m for m in discovered_ids
        if m not in preferred and any(k in m.lower() for k in ("instruct", "chat", "nemotron", "gemma"))
    ]
    rest = [m for m in discovered_ids if m not in preferred and m not in instruct_like]
    for m in preferred + instruct_like + rest:
        if m not in out:
            out.append(m)
        if len(out) >= max_candidates:
            break
    return out[:max_candidates]


def verify_all_configured_providers(
    path: Optional[Path | str] = None,
    timeout: float = 8.0,
    max_candidates: int = 12,
) -> Dict[str, Any]:
    """Verify every provider that has a saved key.

    Discovers live models, tests candidates in parallel, and if the active
    model fails it switches the active default to the fastest verified working
    NVIDIA chat model. Never returns raw keys.
    """
    file_path = Path(path) if path is not None else DEFAULT_SECRETS_PATH
    current = load_llm_config(file_path)
    active_provider = current["provider"]
    active_model = current["model"]
    results: List[Dict[str, Any]] = []
    nvidia_verified_model = None
    active_verified = False
    any_ok = False

    for p in PROVIDER_CATALOG:
        pid = p["id"]
        llm = _stored_llm(file_path)
        saved_key = _saved_key_for(pid, llm)
        # Test only providers with a saved key (or the active provider, e.g. local Ollama).
        if not saved_key and active_provider != pid:
            continue
        # Discover models for this provider.
        disc = discover_provider_models(pid, timeout=timeout, path=file_path)
        base_url = disc.get("base_url") or str(p.get("base_url") or "").strip()
        discovered = disc.get("models") or []
        discovered_ids = [m["id"] for m in discovered if m.get("id")]

        candidates = _verify_candidate_order(
            discovered_ids, active_model if active_provider == pid else None, max_candidates
        )
        if not candidates:
            dm = default_model_for(pid)
            if dm:
                candidates.append(dm)

        # Test candidates in parallel; pick the fastest working one.
        successes: List[Dict[str, Any]] = []
        last_error = disc.get("error") or "No model candidates."
        if candidates:
            def _probe(model_id: str) -> Dict[str, Any]:
                cfg = {
                    "provider": pid,
                    "provider_name": p.get("name", pid),
                    "model": model_id,
                    "base_url": base_url,
                    "api_key": saved_key,
                    "requires_key": bool(p.get("requires_key", True)),
                }
                res = test_llm_connection(cfg, timeout=timeout)
                res = dict(res or {})
                res["_model"] = model_id
                return res

            try:
                with ThreadPoolExecutor(max_workers=min(6, len(candidates))) as pool:
                    futs = [pool.submit(_probe, m) for m in candidates]
                    for fut in as_completed(futs):
                        try:
                            res = fut.result(timeout=timeout + 5.0)
                        except Exception as exc:
                            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                        if res.get("ok"):
                            successes.append(res)
                        else:
                            last_error = res.get("error") or "test failed"
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"[:200]

        verified_model = None
        verified_latency = 0
        if successes:
            # Keep the current model when it works, else pick the fastest working model.
            current_success = next((s for s in successes if s.get("_model") == (active_model if active_provider == pid else None)), None)
            best = current_success or min(successes, key=lambda s: int(s.get("latency_ms") or 10**9))
            verified_model = str(best.get("_model"))
            verified_latency = int(best.get("latency_ms") or 0)
            last_error = None

        ok = bool(verified_model)
        any_ok = any_ok or ok
        entry = {
            "provider": pid,
            "provider_name": p.get("name", pid),
            "ok": ok,
            "has_key": bool(saved_key),
            "key_masked": mask_api_key(saved_key),
            "working_models_count": int(disc.get("count") or 0) if ok else 0,
            "discovered_models_count": int(disc.get("count") or 0),
            "models_source": disc.get("source", "preset"),
            "verified_model": verified_model,
            "latency_ms": verified_latency,
            "error": None if ok else last_error,
        }
        results.append(entry)
        if pid == "nvidia" and ok:
            nvidia_verified_model = verified_model
            if active_provider == "nvidia" and verified_model == active_model:
                active_verified = True
        if pid == active_provider and ok:
            active_verified = True

    active_default_updated = False
    new_provider = active_provider
    new_model = active_model
    if not active_verified and nvidia_verified_model:
        # Switch to the verified NVIDIA chat model as active default.
        nv_key = _saved_key_for("nvidia", _stored_llm(file_path))
        nv_provider = get_provider("nvidia") or {}
        save_llm_config(
            "nvidia",
            model=nvidia_verified_model,
            base_url=str(nv_provider.get("base_url") or ""),
            api_key=nv_key,
            path=file_path,
        )
        new_provider = "nvidia"
        new_model = nvidia_verified_model
        active_default_updated = True
    elif active_provider == "nvidia" and nvidia_verified_model and nvidia_verified_model != active_model:
        # Active NVIDIA model failed but another NVIDIA model verified.
        nv_key = _saved_key_for("nvidia", _stored_llm(file_path))
        nv_provider = get_provider("nvidia") or {}
        save_llm_config(
            "nvidia",
            model=nvidia_verified_model,
            base_url=str(nv_provider.get("base_url") or ""),
            api_key=nv_key,
            path=file_path,
        )
        new_provider = "nvidia"
        new_model = nvidia_verified_model
        active_default_updated = True

    after = load_llm_config(file_path)
    return {
        "ok": any_ok,
        "providers": results,
        "active_provider": after["provider"],
        "active_model": after["model"],
        "active_default_updated": active_default_updated,
        "previous_active_provider": active_provider,
        "previous_active_model": active_model,
        "tested_at": int(time.time()),
    }
