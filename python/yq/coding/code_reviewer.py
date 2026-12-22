"""Code Reviewer — reviews code quality and style."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from .contracts import CodingAgentRole


class CodeReviewer:
    """Reviews code for quality, style, and potential issues."""

    def __init__(self):
        self._reviews: List[Dict[str, Any]] = []

    def review(self, code: Dict[str, Any]) -> Dict[str, Any]:
        """Review code and return findings."""
        findings: List[Dict[str, Any]] = []
        code_str = code.get("code", "")
        target_file = code.get("target_file", "")

        # Basic checks
        if not code_str.strip():
            findings.append({
                "severity": "HIGH",
                "message": "Empty code submitted for review",
                "line": 0,
            })

        # Check for common issues
        if "import *" in code_str:
            findings.append({
                "severity": "MEDIUM",
                "message": "Wildcard import detected - consider explicit imports",
                "line": 0,
            })

        if "exec(" in code_str or "eval(" in code_str:
            findings.append({
                "severity": "HIGH",
                "message": "Dangerous function (exec/eval) detected",
                "line": 0,
            })

        if "TODO" in code_str or "FIXME" in code_str:
            findings.append({
                "severity": "LOW",
                "message": "TODO/FIXME comment found",
                "line": 0,
            })

        review = {
            "target_file": target_file,
            "total_findings": len(findings),
            "findings": findings,
            "approved": len([f for f in findings if f["severity"] in ("HIGH", "MEDIUM")]) == 0,
            "reviewed_at_ms": int(time.time() * 1000),
        }
        self._reviews.append(review)
        return review

    def stats(self) -> Dict[str, Any]:
        """Get reviewer statistics."""
        return {
            "total_reviews": len(self._reviews),
            "status": "OPERATIONAL",
        }
