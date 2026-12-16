"""Normalize Python values for PostgreSQL JSONB columns (evidence, preview, snapshot)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
import math
from typing import Any
from uuid import UUID


class JsonNormalizationError(TypeError):
    """Raised when a value cannot be represented in JSON without lossy coercion."""


def normalize_for_jsonb(value: Any, *, path: str = "$") -> Any:
    """Return a structure of JSON-native types suitable for SQLAlchemy JSONB binds."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise JsonNormalizationError(
                f"Value at {path} is non-finite float {value!r}, unsupported in PostgreSQL JSONB"
            )
        return value
    if isinstance(value, str):
        return value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, Enum):
        return normalize_for_jsonb(value.value, path=path)
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in value.items():
            out[str(key)] = normalize_for_jsonb(item, path=f"{path}.{key}")
        return out
    row_mapping = getattr(value, "_mapping", None)
    if isinstance(row_mapping, Mapping):
        return normalize_for_jsonb(dict(row_mapping), path=path)
    if isinstance(value, (list, tuple, set, frozenset)):
        seq: list[Any] = value if isinstance(value, list) else list(value)
        return [normalize_for_jsonb(item, path=f"{path}[{index}]") for index, item in enumerate(seq)]
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        raise JsonNormalizationError(
            f"Value at {path} has unsupported sequence type {type(value).__name__!r} for JSONB storage"
        )
    raise JsonNormalizationError(
        f"Value at {path} has unsupported type {type(value).__name__!r} for JSONB storage"
    )


def normalize_row_mapping(row: Mapping[str, Any] | Any) -> dict[str, Any]:
    """Shorthand for SQLAlchemy Row / RowMapping / row-like objects in proposal payloads."""
    if row is None:
        return {}
    if isinstance(row, dict):
        return normalize_for_jsonb(row)  # type: ignore[return-value]
    if isinstance(row, Mapping):
        return normalize_for_jsonb(dict(row))  # type: ignore[return-value]
    row_mapping = getattr(row, "_mapping", None)
    if isinstance(row_mapping, Mapping):
        return normalize_for_jsonb(dict(row_mapping))  # type: ignore[return-value]
    raise JsonNormalizationError(f"Expected mapping row, got {type(row).__name__!r}")