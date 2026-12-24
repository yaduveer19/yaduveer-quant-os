#!/usr/bin/env python
"""Phase 14.7 statistical validation runner."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

from yq import paths  # noqa: E402
from yq.data.binance_vision import VISION_ROOT  # noqa: E402
from yq.research.vision_statistical_validation import (  # noqa: E402
    render_phase14_7_markdown,
    run_phase14_7_statistical_validation,
)


def _atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="+", default=None)
    ap.add_argument("--timeframes", default="15m,1h")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--purge", type=int, default=6)
    ap.add_argument("--embargo", type=int, default=6)
    ap.add_argument("--holdout-frac", type=float, default=0.30)
    ap.add_argument("--vision-root", default=str(VISION_ROOT))
    ap.add_argument("--out-dir", default=str(paths.REPORTS_ROOT / "phase14_7"))
    args = ap.parse_args()

    symbols = [s.upper() for s in (args.symbols or paths.resolve_symbols())]
    tf_map = {"15m": 15, "1h": 60}
    timeframes = []
    for tok in args.timeframes.split(","):
        key = tok.strip().lower()
        if key not in tf_map:
            raise SystemExit(f"Unsupported timeframe '{tok}'")
        timeframes.append(tf_map[key])

    t0 = time.monotonic()
    result = run_phase14_7_statistical_validation(
        symbols,
        vision_root=Path(args.vision_root),
        timeframes=tuple(timeframes),
        holdout_frac=args.holdout_frac,
        n_folds=args.folds,
        purge_bars=args.purge,
        embargo_bars=args.embargo,
    )
    elapsed = round(time.monotonic() - t0, 2)
    result["elapsed_seconds"] = elapsed

    out_dir = Path(args.out_dir)
    _atomic_write(out_dir / "STRATEGY_VALIDATION_60D.json", json.dumps(result, indent=2))
    md = render_phase14_7_markdown(result)
    _atomic_write(out_dir / "STRATEGY_VALIDATION_60D.md", md)
    # also status/report placeholders
    _atomic_write(out_dir / "PHASE14_7_STATUS.json", json.dumps({
        "phase": "phase14_7",
        "verdict": result.get("summary", {}).get("verdict"),
        "elapsed_seconds": elapsed,
        "live_authorized": "UNREACHABLE",
    }, indent=2))
    _atomic_write(out_dir / "PHASE14_7_REPORT.md", md)

    print(f"[phase14_7] done in {elapsed}s -> {out_dir}")
    print(f"[phase14_7] verdict={result.get('summary', {}).get('verdict')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())