"""Security Reviewer — reviews code for security vulnerabilities."""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

from .contracts import CodingAgentRole, CodingPermissionScope


class SecurityReviewer:
    """Reviews code for security vulnerabilities."""

    def __init__(self):
        self._reviews: List[Dict[str, Any]] = []

    def review(self, code: Dict[str, Any]) -> Dict[str, Any]:
        """Review code for security issues."""
        findings: List[Dict[str, Any]] = []
        code_str = code.get("code", "")
        target_file = code.get("target_file", "")

        # Check for dangerous patterns
        dangerous_patterns = [
            (r"exec\s*\(", "Dangerous exec() call"),
            (r"eval\s*\(", "Dangerous eval() call"),
            (r"os\.system", "System call detected"),
            (r"subprocess", "Subprocess call detected"),
            (r"pickle\.load", "Pickle deserialization"),
            (r"yaml\.load", "YAML unsafe load"),
            (r"base64\.b64decode", "Base64 decode may hide code"),
            (r"exec\(open", "Exec with open()"),
        ]

        for pattern, description in dangerous_patterns:
            if re.search(pattern, code_str):
                findings.append({
                    "severity": "HIGH",
                    "message": description,
                    "pattern": pattern,
                    "line": 0,
                })

        # Check for hardcoded secrets
        secret_patterns = [
            r"api_key\s*=\s*['\"][^'\"]+['\"]",
            r"secret\s*=\s*['\"][^'\"]+['\"]",
            r"token\s*=\s*['\"][^'\"]+['\"]",
        ]
        for pattern in secret_patterns:
            matches = re.findall(pattern, code_str)
            if matches:
                findings.append({
                    "severity": "HIGH",
                    "message": "Potential hardcoded secret detected",
                    "matches": len(matches),
                    "line": 0,
                })

        review = {
            "target_file": target_file,
            "total_findings": len(findings),
            "high_severity": len([f for f in findings if f["severity"] == "HIGH"]),
            "medium_severity": len([f for f in findings if f["severity"] == "MEDIUM"]),
            "low_severity": len([f for f in findings if f["severity"] == "LOW"]),
            "approved": len([f for f in findings if f["severity"] == "LOW"]) == 0,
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
