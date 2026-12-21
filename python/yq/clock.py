"""Clock offset estimation against the official exchange server time endpoint.

Method (documented in docs/CLOCK_AND_LATENCY_SPEC.md):
  - Take several samples of GET https://fapi.binance.com/fapi/v1/time.
  - For each sample record local wall-clock nanoseconds before (t0) and after (t1)
    the HTTP response, and the server time in milliseconds.
  - offset_i = server_time - (t0 + t1) / 2   (exchange clock minus local clock)
  - rtt_i    = t1 - t0
  - Pick the sample with the smallest RTT (least network asymmetry exposure).
    Uncertainty is half of the minimum RTT plus half of the spread between the
    offsets of samples whose RTT is within 1.5x of the minimum.

This is an estimate, not a guarantee. It assumes a roughly symmetric network path
and a stable local clock during the few seconds of sampling. The corrected
one-way delay (receive_wall - offset - exchange_ts) is still an estimate; it is
never reported as pure network latency without this offset and its uncertainty.
"""
from __future__ import annotations

import math
import time
from typing import Any, Callable

OFFICIAL_TIME_URL = "https://fapi.binance.com/fapi/v1/time"
METHOD = "min_rtt_midpoint_v1"


def estimate_clock_offset(samples: list[dict]) -> dict:
    """Estimate clock offset from samples with t0_ns, t1_ns, server_ms."""
    clean: list[dict] = []
    for s in samples or []:
        try:
            t0 = int(s["t0_ns"])
            t1 = int(s["t1_ns"])
            server_ms = int(s["server_ms"])
        except (KeyError, TypeError, ValueError):
            continue
        if t1 < t0:
            continue
        midpoint_ns = (t0 + t1) / 2.0
        rtt_ms = (t1 - t0) / 1_000_000.0
        offset_ms = server_ms - midpoint_ns / 1_000_000.0
        clean.append({"t0_ns": t0, "t1_ns": t1, "server_ms": server_ms,
                      "rtt_ms": rtt_ms, "offset_ms": offset_ms})
    if not clean:
        return {"ok": False, "offset_ms": None, "uncertainty_ms": None, "samples": 0,
                "method": METHOD, "source": OFFICIAL_TIME_URL}
    min_rtt = min(c["rtt_ms"] for c in clean)
    best = min(clean, key=lambda c: c["rtt_ms"])
    near = [c["offset_ms"] for c in clean if c["rtt_ms"] <= max(min_rtt * 1.5, min_rtt + 0.5)]
    near_sorted = sorted(near)
    spread = near_sorted[-1] - near_sorted[0] if len(near_sorted) > 1 else 0.0
    rtts = sorted(c["rtt_ms"] for c in clean)
    mid = len(rtts) // 2
    median_rtt = rtts[mid] if len(rtts) % 2 else (rtts[mid - 1] + rtts[mid]) / 2.0
    # Conservative uncertainty: half the best RTT plus half the offset spread
    # among the low-RTT samples, with a 0.5 ms floor for timer/serialisation noise.
    uncertainty = max(0.5, min_rtt / 2.0 + spread / 2.0)
    return {
        "ok": True,
        "offset_ms": round(best["offset_ms"], 3),
        "uncertainty_ms": round(uncertainty, 3),
        "samples": len(clean),
        "rtt_min_ms": round(min_rtt, 3),
        "rtt_median_ms": round(median_rtt, 3),
        "offset_min_ms": round(min(c["offset_ms"] for c in clean), 3),
        "offset_max_ms": round(max(c["offset_ms"] for c in clean), 3),
        "offset_spread_ms": round(spread, 3),
        "method": METHOD,
        "source": OFFICIAL_TIME_URL,
        "assumptions": ("symmetric network path; exchange timestamp near send time; "
                        "stable local clock during sampling"),
        "corrected": True,
    }


class ClockSync:
    """Periodic exchange-vs-local clock offset estimator."""

    def __init__(self, provider: Callable[[], int | None] | None = None, *,
                 samples: int = 5, spacing_s: float = 0.12,
                 interval_s: float = 300.0, clock: Callable[[], int] | None = None,
                 wall_ns: Callable[[], int] | None = None,
                 sleep: Callable[[float], None] | None = None) -> None:
        self.provider = provider
        self.samples = max(1, min(15, int(samples)))
        self.spacing_s = max(0.0, float(spacing_s))
        self.interval_s = max(5.0, float(interval_s))
        self._clock = clock or (lambda: int(time.time() * 1000))
        self._wall_ns = wall_ns or time.time_ns
        self._sleep = sleep or time.sleep
        self.last: dict[str, Any] = {
            "ok": False, "offset_ms": None, "uncertainty_ms": None, "samples": 0,
            "method": METHOD, "source": OFFICIAL_TIME_URL, "updated_at_ms": None,
            "error": "not synced yet",
        }
        self.history: list[dict] = []

    def sample_once(self) -> dict | None:
        if self.provider is None:
            return None
        try:
            t0 = int(self._wall_ns())
            server_ms = self.provider()
            t1 = int(self._wall_ns())
        except Exception:
            return None
        if server_ms is None:
            return None
        try:
            server_ms = int(server_ms)
        except (TypeError, ValueError):
            return None
        return {"t0_ns": t0, "t1_ns": t1, "server_ms": server_ms}

    def sync(self) -> dict:
        rows: list[dict] = []
        for i in range(self.samples):
            row = self.sample_once()
            if row is not None:
                rows.append(row)
            if i < self.samples - 1 and self.spacing_s > 0:
                self._sleep(self.spacing_s)
        est = estimate_clock_offset(rows)
        now = self._clock()
        if est.get("ok"):
            est.update({"updated_at_ms": now, "attempted_at_ms": now, "error": None})
            self.last = est
            self.history.append({k: est.get(k) for k in ("offset_ms", "uncertainty_ms", "rtt_min_ms", "updated_at_ms")})
            self.history = self.history[-50:]
        else:
            prev = dict(self.last)
            prev.update({"ok": False, "attempted_at_ms": now, "error": "server time unavailable"})
            # Keep the last good offset so corrections can continue to be applied,
            # but expose that this attempt failed and when the good estimate was made.
            self.last = prev
        return dict(self.last)

    def status(self) -> dict:
        out = dict(self.last)
        now = self._clock()
        updated = out.get("updated_at_ms")
        out["age_ms"] = (now - int(updated)) if updated is not None else None
        out["interval_sec"] = self.interval_s
        out["offset_applied"] = out.get("ok") is True
        out["note"] = ("offset = exchange_clock - local_clock; corrected_delay = observed_age - offset. "
                       "Estimate only; see uncertainty_ms.")
        return out

    def offset_ms(self) -> float:
        v = self.last.get("offset_ms")
        return float(v) if isinstance(v, (int, float)) and math.isfinite(float(v)) else 0.0

    def uncertainty_ms(self) -> float | None:
        v = self.last.get("uncertainty_ms")
        return float(v) if isinstance(v, (int, float)) and math.isfinite(float(v)) else None
