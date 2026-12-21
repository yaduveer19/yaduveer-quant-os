#!/usr/bin/env bash
# Local check script for YADUVEER QUANT AI (Phase 1).
# Runs: Phase 0 formula checks, Python tests, Rust workspace tests.
set -u
cd "$(dirname "$0")/.." || exit 1
export PATH="$HOME/.cargo/bin:$PATH"
fail=0

echo "== Phase 0 formula checks"
.venv/Scripts/python.exe scripts/phase0_formula_check.py | tail -2 || fail=1

echo "== Python tests (pytest)"
.venv/Scripts/python.exe -m pytest -q || fail=1

echo "== Rust workspace tests (cargo test)"
cargo test --workspace 2>&1 | grep -E "^(test result|error|running|   Compiling|    Finished)" || fail=1

if [ "$fail" -ne 0 ]; then
  echo "CHECKS FAILED"
  exit 1
fi
echo "ALL CHECKS PASSED"
