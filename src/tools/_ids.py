"""Stable references for mock actions, independent of process and wall clock."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def stable_action_id(prefix: str, **fields: Any) -> str:
    """Hash canonical action fields instead of generating a random reference."""
    payload = json.dumps(
        fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24].upper()
    return f"{prefix}-{digest}"
