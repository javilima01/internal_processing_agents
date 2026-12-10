"""Helpers for reading the mock datasets that back the tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DATASETS_DIR = Path(__file__).resolve().parent.parent / "datasets"


def load_dataset(filename: str) -> Any:
    """Load a JSON dataset from the project's ``datasets`` directory."""
    path = DATASETS_DIR / filename
    if not path.is_file():
        raise FileNotFoundError(f"Mock dataset not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))
