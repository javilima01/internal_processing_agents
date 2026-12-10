"""Helpers that turn arbitrary agent results into JSON-safe values."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any
from uuid import UUID

_MAX_DEPTH = 25


def to_jsonable(value: Any, *, _depth: int = 0) -> Any:
    """Recursively convert messages, models and dataclasses into JSON types.

    Agent results frequently contain LangChain/LangGraph objects. Keeping the
    conversion in the outbound adapter means the API layer and the domain stay
    independent of those libraries.
    """
    if _depth > _MAX_DEPTH:
        return repr(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Enum):
        return to_jsonable(value.value, _depth=_depth + 1)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (UUID, Path)):
        return str(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, Mapping):
        return {
            str(key): to_jsonable(item, _depth=_depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_jsonable(item, _depth=_depth + 1) for item in value]
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return to_jsonable(dataclasses.asdict(value), _depth=_depth + 1)

    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return to_jsonable(model_dump(mode="json"), _depth=_depth + 1)
        except Exception:
            try:
                return to_jsonable(model_dump(), _depth=_depth + 1)
            except Exception:
                pass

    to_dict = getattr(value, "dict", None)
    if callable(to_dict):
        try:
            return to_jsonable(to_dict(), _depth=_depth + 1)
        except Exception:
            pass

    return repr(value)
