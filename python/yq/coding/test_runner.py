"""Test Runner — runs tests and reports results."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from .contracts import CodingAgentRole


class TestRunner:
    """Runs tests and reports results.

    Integrates with pytest for deterministic test execution.
    """

    def __init__(self, test_path: Optional[str] = None):
        self._test_path = test_path or "tests/"
        self._results: List[Dict[str, Any]] = []
        self._last_run: Optional[Dict[str, Any]] = None

    def run_tests(self, test_path: Optional[str] = None, verbose: bool = False) -> Dict[str, Any]:
        """Run tests and return results."""
        path = test_path or self._test_path
        try:
            cmd = ["python", "-m", "pytest", path, "-q", "-o", "addopts="]
            if verbose:
                cmd = ["python", "-m", "pytest", path, "-v", "-o", "addopts="]
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=300,
                cwd=str(Path(__file__).parent.parent.parent.parent),
            )
            output = result.stdout + result.stderr
            # Parse pass/fail counts
            passed = 0
            failed = 0
            skipped = 0
            for line in output.splitlines():
                if "passed" in line and "failed" in line:
                    parts = line.split(",")
                    for part in parts:
                        part = part.strip()
                        if "passed" in part:
                            try:
                                passed = int(part.split()[0])
                            except (ValueError, IndexError):
                                pass
                        if "failed" in part:
                            try:
                                failed = int(part.split()[0])
                            except (ValueError, IndexError):
                                pass
                        if "skipped" in part:
                            try:
                                skipped = int(part.split()[0])
                            except (ValueError, IndexError):
                                pass

            run_result = {
                "exit_code": result.returncode,
                "passed": passed,
                "failed": failed,
                "skipped": skipped,
                "output": output[-2000:],  # Last 2000 chars
                "success": result.returncode == 0,
                "test_path": path,
            }
            self._last_run = run_result
            self._results.append(run_result)
            return run_result
        except subprocess.TimeoutExpired:
            return {
                "exit_code": -1,
                "passed": 0,
                "failed": 0,
                "skipped": 0,
                "output": "TIMEOUT",
                "success": False,
                "test_path": path,
            }
        except Exception as e:
            return {
                "exit_code": -1,
                "passed": 0,
                "failed": 0,
                "skipped": 0,
                "output": str(e),
                "success": False,
                "test_path": path,
            }

    def get_last_run(self) -> Optional[Dict[str, Any]]:
        """Get last test run result."""
        return self._last_run

    def stats(self) -> Dict[str, Any]:
        """Get runner statistics."""
        return {
            "total_runs": len(self._results),
            "last_success": self._last_run.get("success") if self._last_run else None,
            "status": "OPERATIONAL",
        }
