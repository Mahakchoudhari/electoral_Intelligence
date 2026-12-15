"""Adaptive idle backoff for maintenance loops (no busy polling)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class AdaptiveBackoff:
    min_seconds: float
    max_seconds: float
    multiplier: float = 1.6
    _current: float | None = None

    def reset(self) -> float:
        self._current = self.min_seconds
        return self._current

    def on_work(self) -> float:
        return self.reset()

    def on_idle(self) -> float:
        base = self.min_seconds if self._current is None else self._current
        self._current = min(self.max_seconds, base * self.multiplier)
        return self._current