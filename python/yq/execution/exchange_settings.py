"""Exchange API, Risk Limits & Execution Mode settings (Phase 21).

All user-entered secrets live only in gitignored ``config/local_secrets.json``
under the ``"exchange"`` and ``"risk"`` keys. The existing ``"llm"`` block is
preserved on every write. GET payloads expose only masked key presence.

Safety rules:
- Default mode is SHADOW_DRY_RUN.
- LIVE_ARMED requires confirm_phrase == "ARM LIVE TRADING", saved live keys,
  and an inactive kill-switch.
- A triggered kill-switch immediately reverts mode to SHADOW_DRY_RUN.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import stat
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Optional

import httpx

DEFAULT_SECRETS_PATH = Path(__file__).resolve().parents[3] / "config" / "local_secrets.json"

MODE_SHADOW_DRY_RUN = "SHADOW_DRY_RUN"
MODE_BINANCE_TESTNET = "BINANCE_TESTNET"
MODE_LIVE_ARMED = "LIVE_ARMED"
VALID_MODES = (MODE_SHADOW_DRY_RUN, MODE_BINANCE_TESTNET, MODE_LIVE_ARMED)
ARM_CONFIRM_PHRASE = "ARM LIVE TRADING"

EXCHANGE_KEY_FIELDS = (
    "binance_testnet_api_key",
    "binance_testnet_api_secret",
    "binance_live_api_key",
    "binance_live_api_secret",
    "bybit_api_key",
    "bybit_api_secret",
    "delta_testnet_api_key",
    "delta_testnet_api_secret",
    "delta_live_api_key",
    "delta_live_api_secret",
)

EXCHANGE_VENUES = ("delta_india", "binance", "bybit")
DEFAULT_EXCHANGE = "delta_india"

DEFAULT_RISK: Dict[str, Any] = {
    "max_order_notional_usd": 100.0,
    "max_leverage": 5.0,
    "max_daily_loss_pct": 2.0,
    "max_open_positions": 3,
}

# Phase 22 — selectable Risk Profiles.
RISK_PROFILES: Dict[str, Dict[str, Any]] = {
    "CONSERVATIVE": {
        "max_leverage": 3.0,
        "min_rr": 2.0,
        "min_confidence": 0.72,
        "atr_trailing_stop": False,
        "mandatory_exchange_sl_tp": True,
        "description": "Low leverage, high conviction, strict R:R.",
    },
    "BALANCED": {
        "max_leverage": 5.0,
        "min_rr": 2.0,
        "min_confidence": 0.65,
        "atr_trailing_stop": False,
        "mandatory_exchange_sl_tp": True,
        "description": "Default profile: moderate leverage and R:R.",
    },
    "CHALLENGE_AGGRESSIVE": {
        "max_leverage": 15.0,
        "min_rr": 2.5,
        "min_confidence": 0.60,
        "atr_trailing_stop": True,
        "mandatory_exchange_sl_tp": True,
        "description": "Higher leverage, ATR trailing stop, mandatory exchange-native SL/TP.",
    },
}
DEFAULT_PROFILE = "BALANCED"

RISK_BOUNDS = {
    "max_order_notional_usd": (1.0, 100_000.0),
    "max_leverage": (1.0, 20.0),
    "max_daily_loss_pct": (0.1, 50.0),
    "max_open_positions": (1, 50),
}

RISK_ENV_OVERRIDES = {
    "max_order_notional_usd": "YQ_MAX_ORDER_NOTIONAL_USD",
    "max_leverage": "YQ_MAX_LEVERAGE",
    "max_daily_loss_pct": "YQ_MAX_DAILY_LOSS_PCT",
    "max_open_positions": "YQ_MAX_OPEN_POSITIONS",
}

TESTNET_BASE_URL = "https://testnet.binancefuture.com"
LIVE_BASE_URL = "https://fapi.binance.com"


def mask_key(key: Optional[str]) -> str:
    """Mask a secret for display (abcd****wxyz). Never returns the raw key."""
    if not key:
        return ""
    s = str(key)
    if len(s) <= 4:
        return "****"
    if len(s) <= 8:
        return "****" + s[-2:]
    return s[:4] + "****" + s[-4:]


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


def _clamp(value: Any, lo: float, hi: float) -> float:
    v = float(value)
    if v < lo:
        return lo
    if v > hi:
        return hi
    return v


def _parse_risk(raw: Any) -> Dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    out: Dict[str, Any] = {}
    for k, default in DEFAULT_RISK.items():
        lo, hi = RISK_BOUNDS[k]
        try:
            v = float(src.get(k, default))
            if v != v:  # NaN
                v = float(default)
        except Exception:
            v = float(default)
        v = _clamp(v, lo, hi)
        out[k] = int(v) if k == "max_open_positions" else round(v, 6)
    return out


def load_exchange_config(path: Optional[Path | str] = None) -> Dict[str, Any]:
    """Load stored exchange keys, risk limits, and mode with env overrides."""
    file_path = Path(path) if path is not None else DEFAULT_SECRETS_PATH
    raw = _read_secrets_file(file_path)
    stored_ex = raw.get("exchange") if isinstance(raw.get("exchange"), dict) else {}
    risk = _parse_risk(raw.get("risk"))

    # Env overrides for risk limits.
    for k, env_name in RISK_ENV_OVERRIDES.items():
        env_v = os.environ.get(env_name)
        if env_v:
            try:
                fv = float(env_v)
                lo, hi = RISK_BOUNDS[k]
                fv = _clamp(fv, lo, hi)
                risk[k] = int(fv) if k == "max_open_positions" else round(fv, 6)
            except Exception:
                pass

    mode = str(stored_ex.get("mode") or MODE_SHADOW_DRY_RUN).upper().strip()
    if mode not in VALID_MODES:
        mode = MODE_SHADOW_DRY_RUN
    env_mode = os.environ.get("YQ_EXECUTION_MODE", "").upper().strip()
    if env_mode in VALID_MODES:
        mode = env_mode

    active_exchange = str(stored_ex.get("active_exchange") or DEFAULT_EXCHANGE).lower().strip()
    if active_exchange not in EXCHANGE_VENUES:
        active_exchange = DEFAULT_EXCHANGE

    raw_risk = raw.get("risk") if isinstance(raw.get("risk"), dict) else {}
    profile = str(raw_risk.get("profile") or DEFAULT_PROFILE).upper().strip()
    if profile not in RISK_PROFILES:
        profile = DEFAULT_PROFILE

    keys: Dict[str, str] = {}
    for field in EXCHANGE_KEY_FIELDS:
        keys[field] = str(stored_ex.get(field) or "").strip()
    # Env credentials override stored ones when set.
    env_map = {
        "binance_testnet_api_key": "BINANCE_TESTNET_API_KEY",
        "binance_testnet_api_secret": "BINANCE_TESTNET_API_SECRET",
        "binance_live_api_key": "BINANCE_LIVE_API_KEY",
        "binance_live_api_secret": "BINANCE_LIVE_API_SECRET",
        "bybit_api_key": "BYBIT_API_KEY",
        "bybit_api_secret": "BYBIT_API_SECRET",
        "delta_testnet_api_key": "DELTA_TESTNET_API_KEY",
        "delta_testnet_api_secret": "DELTA_TESTNET_API_SECRET",
        "delta_live_api_key": "DELTA_LIVE_API_KEY",
        "delta_live_api_secret": "DELTA_LIVE_API_SECRET",
    }
    for field, env_name in env_map.items():
        v = os.environ.get(env_name)
        if v and v.strip():
            keys[field] = v.strip()

    return {
        "mode": mode,
        "risk": risk,
        "profile": profile,
        "active_exchange": active_exchange,
        "exchange": keys,
    }


def _venue_creds(ex: Dict[str, str], mode: str, venue: str) -> Dict[str, str]:
    """Raw saved key/secret pair for a venue and mode."""
    if venue == "delta_india":
        prefix = "delta_testnet" if mode == MODE_BINANCE_TESTNET else "delta_live"
        return {"api_key": ex.get(prefix + "_api_key", ""), "api_secret": ex.get(prefix + "_api_secret", "")}
    if venue == "bybit":
        return {"api_key": ex.get("bybit_api_key", ""), "api_secret": ex.get("bybit_api_secret", "")}
    prefix = "binance_testnet" if mode == MODE_BINANCE_TESTNET else "binance_live"
    return {"api_key": ex.get(prefix + "_api_key", ""), "api_secret": ex.get(prefix + "_api_secret", "")}


def effective_venue(mode: str, cfg: Optional[Dict[str, Any]] = None) -> str:
    """Pick the active venue, falling back to any venue with saved keys."""
    cfg = cfg or load_exchange_config()
    ex = cfg["exchange"]
    venue = cfg.get("active_exchange") or DEFAULT_EXCHANGE
    if mode == MODE_SHADOW_DRY_RUN:
        return venue
    if mode not in (MODE_BINANCE_TESTNET, MODE_LIVE_ARMED):
        return venue
    order = [venue] + [v for v in EXCHANGE_VENUES if v != venue]
    for v in order:
        creds = _venue_creds(ex, mode, v)
        if creds.get("api_key") and creds.get("api_secret"):
            return v
    return venue


def resolve_credentials(mode: str, path: Optional[Path | str] = None, venue: Optional[str] = None) -> Dict[str, str]:
    """Return effective (api_key, api_secret, venue) for the requested mode."""
    cfg = load_exchange_config(path)
    ex = cfg["exchange"]
    if mode == MODE_SHADOW_DRY_RUN:
        return {"api_key": "", "api_secret": "", "venue": venue or cfg.get("active_exchange") or DEFAULT_EXCHANGE}
    v = (venue or effective_venue(mode, cfg)).lower().strip()
    if v not in EXCHANGE_VENUES:
        v = DEFAULT_EXCHANGE
    creds = _venue_creds(ex, mode, v)
    return {"api_key": creds["api_key"], "api_secret": creds["api_secret"], "venue": v}


def validate_risk_updates(updates: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate explicit risk limit edits. Out-of-bounds values raise ValueError."""
    if not updates:
        return {}
    out: Dict[str, Any] = {}
    for k, v in updates.items():
        if k not in RISK_BOUNDS or v is None or v == "":
            continue
        lo, hi = RISK_BOUNDS[k]
        try:
            fv = float(v)
        except Exception:
            raise ValueError(f"{k} must be a number.")
        if fv != fv or fv < lo or fv > hi:
            raise ValueError(f"{k} must be between {lo} and {hi}.")
        out[k] = int(fv) if k == "max_open_positions" else round(fv, 6)
    return out


def save_exchange_settings(
    exchange_keys: Optional[Dict[str, Any]] = None,
    risk: Optional[Dict[str, Any]] = None,
    mode: Optional[str] = None,
    confirm_phrase: Optional[str] = None,
    kill_switch_active: bool = False,
    path: Optional[Path | str] = None,
    risk_profile: Optional[str] = None,
    active_exchange: Optional[str] = None,
) -> Dict[str, Any]:
    """Save keys/risk/mode atomically. Blank keys preserve existing values.

    Raises ValueError for invalid risk bounds or a failed LIVE_ARMED guard.
    """
    file_path = Path(path) if path is not None else DEFAULT_SECRETS_PATH
    raw = _read_secrets_file(file_path)
    existing_ex = dict(raw.get("exchange") or {}) if isinstance(raw.get("exchange"), dict) else {}
    existing_risk = _parse_risk(raw.get("risk"))
    raw_risk = raw.get("risk") if isinstance(raw.get("risk"), dict) else {}
    current_profile = str(raw_risk.get("profile") or DEFAULT_PROFILE).upper().strip()
    if current_profile not in RISK_PROFILES:
        current_profile = DEFAULT_PROFILE

    # Merge non-empty keys only.
    new_keys = dict(existing_ex)
    for field in EXCHANGE_KEY_FIELDS:
        val = (exchange_keys or {}).get(field)
        if val is not None and str(val).strip():
            new_keys[field] = str(val).strip()

    # Phase 22: venue selection (delta_india primary #1).
    target_venue = str(existing_ex.get("active_exchange") or DEFAULT_EXCHANGE).lower().strip()
    if active_exchange is not None and str(active_exchange).strip():
        av = str(active_exchange).strip().lower()
        if av not in EXCHANGE_VENUES:
            raise ValueError(f"Unknown exchange venue: {active_exchange}. Allowed: {', '.join(EXCHANGE_VENUES)}.")
        target_venue = av

    # Phase 22: risk profile (supplies defaults when the profile changes).
    profile = current_profile
    if risk_profile is not None and str(risk_profile).strip():
        rp = str(risk_profile).strip().upper()
        if rp not in RISK_PROFILES:
            raise ValueError(f"Unknown risk profile: {risk_profile}. Allowed: {', '.join(RISK_PROFILES)}.")
        if rp != current_profile:
            profile = rp
            if "max_leverage" not in (risk or {}):
                existing_risk["max_leverage"] = float(RISK_PROFILES[profile]["max_leverage"])

    # Validate explicit risk edits, then merge with existing values.
    validated = validate_risk_updates(risk)
    merged_risk = dict(existing_risk)
    merged_risk.update(validated)
    merged_risk = _parse_risk(merged_risk)

    current_mode = str(existing_ex.get("mode") or MODE_SHADOW_DRY_RUN).upper().strip()
    if current_mode not in VALID_MODES:
        current_mode = MODE_SHADOW_DRY_RUN
    target_mode = current_mode if mode is None else str(mode).upper().strip()
    if target_mode not in VALID_MODES:
        raise ValueError(f"Unknown execution mode: {mode}")
    if target_mode == MODE_LIVE_ARMED:
        has_live = any(
            bool(new_keys.get(k) and new_keys.get(s))
            for k, s in (
                ("delta_live_api_key", "delta_live_api_secret"),
                ("binance_live_api_key", "binance_live_api_secret"),
            )
        )
        if kill_switch_active:
            raise ValueError("LIVE_ARMED blocked: kill-switch is active. Reset the kill-switch first.")
        if not has_live:
            raise ValueError("LIVE_ARMED requires saved Live API key and secret (Delta Exchange India or Binance).")
        if (confirm_phrase or "").strip() != ARM_CONFIRM_PHRASE:
            raise ValueError('LIVE_ARMED requires confirmation phrase "ARM LIVE TRADING".')

    # Kill-switch forces safe halt: never persist LIVE_ARMED while active.
    if kill_switch_active and target_mode == MODE_LIVE_ARMED:
        target_mode = MODE_SHADOW_DRY_RUN

    payload = dict(raw)
    stored_ex = {k: v for k, v in new_keys.items() if k in EXCHANGE_KEY_FIELDS}
    stored_ex["mode"] = target_mode
    stored_ex["active_exchange"] = target_venue
    payload["exchange"] = stored_ex
    stored_risk = dict(merged_risk)
    stored_risk["profile"] = profile
    payload["risk"] = stored_risk
    if isinstance(raw.get("llm"), dict):
        payload["llm"] = raw["llm"]

    _write_secrets_file(file_path, payload)
    return load_exchange_config(file_path)


def force_shadow_mode(path: Optional[Path | str] = None) -> Dict[str, Any]:
    """Revert stored mode to SHADOW_DRY_RUN (used by the kill-switch)."""
    file_path = Path(path) if path is not None else DEFAULT_SECRETS_PATH
    raw = _read_secrets_file(file_path)
    existing_ex = dict(raw.get("exchange") or {}) if isinstance(raw.get("exchange"), dict) else {}
    existing_ex["mode"] = MODE_SHADOW_DRY_RUN
    payload = dict(raw)
    payload["exchange"] = existing_ex
    if not isinstance(payload.get("risk"), dict):
        payload["risk"] = dict(DEFAULT_RISK, profile=DEFAULT_PROFILE)
    _write_secrets_file(file_path, payload)
    return load_exchange_config(file_path)


def public_exchange_payload(path: Optional[Path | str] = None) -> Dict[str, Any]:
    """Safe GET payload with masked key presence flags and active limits."""
    cfg = load_exchange_config(path)
    ex = cfg["exchange"]
    masked = {}
    for field in EXCHANGE_KEY_FIELDS:
        masked[field + "_masked"] = mask_key(ex.get(field))
    return {
        "mode": cfg["mode"],
        "active_mode": cfg["mode"],
        "modes": list(VALID_MODES),
        "default_mode": MODE_SHADOW_DRY_RUN,
        "risk": cfg["risk"],
        "limits": cfg["risk"],
        "profile": cfg.get("profile", DEFAULT_PROFILE),
        "active_profile": cfg.get("profile", DEFAULT_PROFILE),
        "profiles": {k: dict(v) for k, v in RISK_PROFILES.items()},
        "active_exchange": cfg.get("active_exchange", DEFAULT_EXCHANGE),
        "default_exchange": DEFAULT_EXCHANGE,
        "exchanges": list(EXCHANGE_VENUES),
        "has_testnet_keys": bool(ex.get("binance_testnet_api_key") and ex.get("binance_testnet_api_secret")),
        "has_live_keys": bool(
            (ex.get("binance_live_api_key") and ex.get("binance_live_api_secret"))
            or (ex.get("delta_live_api_key") and ex.get("delta_live_api_secret"))
        ),
        "has_binance_live_keys": bool(ex.get("binance_live_api_key") and ex.get("binance_live_api_secret")),
        "has_delta_testnet_keys": bool(ex.get("delta_testnet_api_key") and ex.get("delta_testnet_api_secret")),
        "has_delta_live_keys": bool(ex.get("delta_live_api_key") and ex.get("delta_live_api_secret")),
        "has_bybit_keys": bool(ex.get("bybit_api_key") and ex.get("bybit_api_secret")),
        "masked_keys": masked,
        "confirm_phrase_required": ARM_CONFIRM_PHRASE,
        "live_trading_locked": cfg["mode"] != MODE_LIVE_ARMED,
        "secrets_path_relative": "config/local_secrets.json",
    }


def _sign(api_secret: str, params: Dict[str, Any]) -> str:
    qs = urllib.parse.urlencode(params)
    return hmac.new(api_secret.encode("utf-8"), qs.encode("utf-8"), hashlib.sha256).hexdigest()


def _account_probe(base_url: str, api_key: str, api_secret: str, timeout: float) -> Dict[str, Any]:
    params = {"timestamp": int(time.time() * 1000), "recvWindow": 5000}
    params["signature"] = _sign(api_secret, params)
    r = httpx.get(
        base_url + "/fapi/v2/account",
        params=params,
        headers={"X-MBX-APIKEY": api_key},
        timeout=timeout,
    )
    if r.status_code != 200:
        return {"ok": False, "error": f"HTTP {r.status_code}: {(r.text or '')[:140]}"}
    data = r.json()
    return {
        "ok": True,
        "balance_summary": {
            "total_wallet_balance": data.get("totalWalletBalance"),
            "available_balance": data.get("availableBalance"),
            "total_unrealized_pnl": data.get("totalUnrealizedProfit"),
        },
    }


def _public_probe(timeout: float) -> Dict[str, Any]:
    """Read-only public connectivity checks for Binance and Hyperliquid."""
    summary: Dict[str, Any] = {}
    ok_any = False
    try:
        r = httpx.get("https://api.binance.com/api/v3/time", timeout=timeout)
        summary["binance_public"] = r.status_code == 200
        if r.status_code == 200:
            ok_any = True
    except Exception as exc:
        summary["binance_public"] = False
        summary["binance_public_error"] = type(exc).__name__
    try:
        r = httpx.post(
            "https://api.hyperliquid.xyz/info",
            json={"type": "meta"},
            timeout=timeout,
        )
        summary["hyperliquid_public"] = r.status_code == 200
        if r.status_code == 200:
            ok_any = True
    except Exception as exc:
        summary["hyperliquid_public"] = False
        summary["hyperliquid_public_error"] = type(exc).__name__
    try:
        r = httpx.get("https://api.india.delta.exchange/v2/tickers/BTCUSD", timeout=timeout)
        summary["delta_india_public"] = r.status_code == 200
        if r.status_code == 200:
            ok_any = True
    except Exception as exc:
        summary["delta_india_public"] = False
        summary["delta_india_public_error"] = type(exc).__name__
    return {"ok": ok_any, "balance_summary": summary}


def _delta_account_probe(testnet: bool, api_key: str, api_secret: str, timeout: float) -> Dict[str, Any]:
    """Read-only Delta Exchange India wallet probe (never places an order)."""
    from .delta_india import DeltaIndiaClient, DELTA_INDIA_TESTNET_BASE_URL, DELTA_INDIA_LIVE_BASE_URL
    client = DeltaIndiaClient(
        base_url=DELTA_INDIA_TESTNET_BASE_URL if testnet else DELTA_INDIA_LIVE_BASE_URL,
        api_key=api_key,
        api_secret=api_secret,
        timeout=timeout,
    )
    try:
        balances = client.get_wallet_balances()
        return {"ok": True, "balance_summary": {"venue": "delta_india", "balances": balances if isinstance(balances, list) else []}}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
    finally:
        client.close()


def test_exchange_connection(
    mode: Optional[str] = None,
    path: Optional[Path | str] = None,
    timeout: float = 8.0,
) -> Dict[str, Any]:
    """Test connectivity for the selected mode. Never places an order."""
    cfg = load_exchange_config(path)
    target = (mode or cfg["mode"] or MODE_SHADOW_DRY_RUN).upper().strip()
    started = time.perf_counter()
    if target not in VALID_MODES:
        return {"ok": False, "mode": target, "latency_ms": 0, "error": f"Unknown execution mode: {mode}"}

    if target == MODE_SHADOW_DRY_RUN:
        res = _public_probe(timeout)
        latency_ms = int((time.perf_counter() - started) * 1000)
        out = {"ok": bool(res.get("ok")), "mode": target, "latency_ms": latency_ms,
               "balance_summary": res.get("balance_summary")}
        if not out["ok"]:
            out["error"] = "No public venue reachable (Binance / Hyperliquid)."
        return out

    ex = cfg["exchange"]
    venue = effective_venue(target, cfg)
    is_testnet = target == MODE_BINANCE_TESTNET
    if venue == "delta_india":
        prefix = "delta_testnet" if is_testnet else "delta_live"
        key = ex.get(prefix + "_api_key", "")
        secret = ex.get(prefix + "_api_secret", "")
        label = "Delta Exchange India " + ("Testnet" if is_testnet else "Live")
        if not (key and secret):
            return {"ok": False, "mode": target, "venue": venue, "latency_ms": 0,
                    "error": f"{label} API key and secret are not configured."}
        try:
            res = _delta_account_probe(is_testnet, key, secret, timeout)
        except Exception as exc:
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        latency_ms = int((time.perf_counter() - started) * 1000)
        out = {"ok": bool(res.get("ok")), "mode": target, "venue": venue, "latency_ms": latency_ms}
        if res.get("ok"):
            out["balance_summary"] = res.get("balance_summary")
        else:
            out["error"] = res.get("error") or "Account probe failed."
        return out

    if is_testnet:
        key = ex.get("bybit_api_key", "") if venue == "bybit" else ex.get("binance_testnet_api_key", "")
        secret = ex.get("bybit_api_secret", "") if venue == "bybit" else ex.get("binance_testnet_api_secret", "")
        base = TESTNET_BASE_URL
        if not (key and secret):
            return {"ok": False, "mode": target, "latency_ms": 0,
                    "error": "Binance Testnet API key and secret are not configured."}
    else:
        key = ex.get("bybit_api_key", "") if venue == "bybit" else ex.get("binance_live_api_key", "")
        secret = ex.get("bybit_api_secret", "") if venue == "bybit" else ex.get("binance_live_api_secret", "")
        base = LIVE_BASE_URL
        if not (key and secret):
            return {"ok": False, "mode": target, "latency_ms": 0,
                    "error": "Binance Live API key and secret are not configured."}
    try:
        res = _account_probe(base, key, secret, timeout)
    except Exception as exc:
        res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
    latency_ms = int((time.perf_counter() - started) * 1000)
    out = {"ok": bool(res.get("ok")), "mode": target, "venue": venue, "latency_ms": latency_ms}
    if res.get("ok"):
        out["balance_summary"] = res.get("balance_summary")
    else:
        out["error"] = res.get("error") or "Account probe failed."
    return out
