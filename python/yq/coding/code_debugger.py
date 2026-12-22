"""Code Debugger — analyzes errors and suggests fixes."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from .contracts import CodingAgentRole


class CodeDebugger:
    """Analyzes code errors and suggests fixes.

    Examines error logs, identifies root causes,
    and suggests minimal fixes.
    """

    def __init__(self):
        self._error_cache: Dict[str, List[Dict[str, Any]]] = {}

    def analyze_error(self, error_info: Dict[str, Any]) -> Dict[str, Any]:
        """Analyze an error and return diagnosis."""
        error_type = error_info.get("type", "unknown")
        error_msg = error_info.get("message", "")
        stack = error_info.get("stack_trace", "")

        diagnosis = {
            "error_type": error_type,
            "error_message": error_msg,
            "root_cause_analysis": self._diagnose(error_type, error_msg, stack),
            "suggested_fix": self._suggest_fix(error_type, error_msg, stack),
            "confidence": self._confidence_level(error_type, error_msg),
        }
        return diagnosis

    def _diagnose(self, error_type: str, error_msg: str, stack: str) -> str:
        """Diagnose root cause."""
        # Simple heuristic-based diagnosis
        if "NameError" in error_type:
            return f"Undefined name: {error_msg.split(chr(58))[-1].strip() if ':' in error_msg else error_msg}"
        if "ImportError" in error_type:
            return f"Missing import: {error_msg}"
        if "SyntaxError" in error_type:
            return f"Syntax error in code"
        if "IndentationError" in error_type:
            return f"Indentation error"
        if "TypeError" in error_type:
            return f"Type mismatch: {error_msg}"
        if "ValueError" in error_type:
            return f"Invalid value: {error_msg}"
        return f"Unknown error: {error_msg}"

    def _suggest_fix(self, error_type: str, error_msg: str, stack: str) -> Optional[str]:
        """Suggest a fix for the error."""
        if "NameError" in error_type:
            return "Add missing import or define the variable before use"
        if "ImportError" in error_type:
            return f"Install missing package: {error_msg.split(chr(58))[-1].strip() if ':' in error_msg else error_msg}"
        if "SyntaxError" in error_type:
            return "Fix syntax error - check indentation and brackets"
        if "IndentationError" in error_type:
            return "Fix indentation - use consistent spaces/tabs"
        if "TypeError" in error_type:
            return "Check type compatibility - ensure operands match expected types"
        if "ValueError" in error_type:
            return "Check value constraints - validate input ranges"
        return None

    def _confidence_level(self, error_type: str, error_msg: str) -> float:
        """Return confidence (0.0 to 1.0) in the diagnosis."""
        high_confidence = {"NameError", "SyntaxError", "IndentationError"}
        medium_confidence = {"ImportError", "TypeError", "ValueError"}
        if error_type in high_confidence:
            return 0.85
        if error_type in medium_confidence:
            return 0.65
        return 0.45

    def stats(self) -> Dict[str, Any]:
        """Get debugger statistics."""
        return {
            "total_analyzed": len(self._error_cache),
            "status": "OPERATIONAL",
        }
