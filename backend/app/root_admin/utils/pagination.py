"""Bounded pagination helpers for Root Admin list endpoints."""

from __future__ import annotations


def normalize_page(page: int | None, *, default: int = 1) -> int:
    value = int(page or default)
    return value if value >= 1 else 1


def normalize_page_size(
    page_size: int | None,
    *,
    default: int = 50,
    maximum: int = 100,
) -> int:
    value = int(page_size or default)
    if value < 1:
        return default
    return min(value, maximum)


def offset_for(page: int, page_size: int) -> int:
    return (normalize_page(page) - 1) * normalize_page_size(page_size)
