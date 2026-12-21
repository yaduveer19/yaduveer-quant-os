"""Run the local API server:  python -m yq.server  (from the python/ folder or with PYTHONPATH)."""
from __future__ import annotations

import argparse

import uvicorn


def main() -> None:
    p = argparse.ArgumentParser(description="YADUVEER QUANT AI local server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--log-level", default="info")
    args = p.parse_args()
    if args.host not in ("127.0.0.1", "localhost"):
        raise SystemExit("Refusing to bind a non-local address. This Phase 1 build is local only.")
    uvicorn.run("yq.api:app", host=args.host, port=args.port, log_level=args.log_level, access_log=False)


if __name__ == "__main__":
    main()
