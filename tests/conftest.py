"""Shared pytest setup. Tests use no network and never touch runtime data.

YQ_DATA_DIR is redirected to a temp folder *before* yq modules are imported so
tests cannot reset or close real paper positions in the project data/ folder.
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["YQ_DATA_DIR"] = tempfile.mkdtemp(prefix="yq-test-data-")

ROOT = Path(__file__).resolve().parents[1]
PYTHON_DIR = ROOT / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))
