"""Configurable thresholds for Phase 1 GIS anomaly detection (PostGIS-side)."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _f(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class SliverThresholds:
    """Sliver detection: absolute area, relative area, and shape compactness.

    Compactness uses Polsby–Popper: 4πA / P² (1 = circle, →0 for elongated shapes).
    """

    absolute_area_km2: float = 0.005  # 0.5 ha
    relative_area_of_ac: float = 0.00005  # 0.005% of AC area
    max_compactness: float = 0.12  # below → elongated / sliver-like
    min_perimeter_m: float = 50.0

    @classmethod
    def from_env(cls) -> "SliverThresholds":
        return cls(
            absolute_area_km2=_f("GIS_SLIVER_ABS_KM2", 0.005),
            relative_area_of_ac=_f("GIS_SLIVER_REL_OF_AC", 0.00005),
            max_compactness=_f("GIS_SLIVER_MAX_COMPACTNESS", 0.12),
            min_perimeter_m=_f("GIS_SLIVER_MIN_PERIMETER_M", 50.0),
        )


@dataclass(frozen=True)
class OverlapThresholds:
    """Village polygon overlap screening. Shared edges (zero-area) are excluded."""

    min_intersection_m2: float = 1.0  # ignore shared boundaries / numeric noise
    near_identical_iou: float = 0.95
    partial_iou_min: float = 0.01

    @classmethod
    def from_env(cls) -> "OverlapThresholds":
        return cls(
            min_intersection_m2=_f("GIS_OVERLAP_MIN_INTERSECTION_M2", 1.0),
            near_identical_iou=_f("GIS_OVERLAP_NEAR_IDENTICAL_IOU", 0.95),
            partial_iou_min=_f("GIS_OVERLAP_PARTIAL_IOU_MIN", 0.01),
        )


@dataclass(frozen=True)
class GapThresholds:
    uncovered_warn_km2: float = 0.25
    internal_gap_min_km2: float = 0.05
    edge_gap_buffer_m: float = 25.0

    @classmethod
    def from_env(cls) -> "GapThresholds":
        return cls(
            uncovered_warn_km2=_f("GIS_GAP_UNCOVERED_KM2", 0.25),
            internal_gap_min_km2=_f("GIS_GAP_INTERNAL_MIN_KM2", 0.05),
            edge_gap_buffer_m=_f("GIS_GAP_EDGE_BUFFER_M", 25.0),
        )


@dataclass(frozen=True)
class DetectionConfig:
    sliver: SliverThresholds
    overlap: OverlapThresholds
    gap: GapThresholds

    @classmethod
    def from_env(cls) -> "DetectionConfig":
        return cls(
            sliver=SliverThresholds.from_env(),
            overlap=OverlapThresholds.from_env(),
            gap=GapThresholds.from_env(),
        )


DETECTION_CONFIG = DetectionConfig.from_env()
