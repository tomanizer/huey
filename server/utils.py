"""Shared utilities for the QueryService backend."""

import math
from typing import Any


def quote_identifier(identifier: str) -> str:
    """Double-quote a SQL identifier, escaping any embedded quotes."""
    return '"' + identifier.replace('"', '""') + '"'


def json_safe_value(value: Any) -> Any:
    """Return *value* with non-finite floats (NaN, +/-Inf) replaced by ``None``.

    JSON has no NaN/Infinity and Starlette serializes with ``allow_nan=False``,
    so these values would otherwise turn a valid query into an HTTP 500.
    Lists, tuples and dicts (e.g. LIST/STRUCT aggregation results) are walked recursively.
    """
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (list, tuple)):
        return [json_safe_value(item) for item in value]
    if isinstance(value, dict):
        return {key: json_safe_value(item) for key, item in value.items()}
    return value
