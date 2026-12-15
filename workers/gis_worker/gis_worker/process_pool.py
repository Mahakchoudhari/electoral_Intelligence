"""Bounded process-pool execution for CPU-heavy Shapely geometry validation off the event loop."""
from __future__ import annotations

import asyncio
import json
from concurrent.futures import ProcessPoolExecutor
from typing import Any


def _compute_local_geometry_diagnostics(geojson_str: str | None) -> dict[str, Any]:
    """Executed inside a separate OS worker process so Shapely CPU work never stalls heartbeats."""
    if not geojson_str:
        return {"present": False, "shapely_valid": False, "vertices": 0, "rings": 0, "reason": "Empty geometry"}
    import shapely
    from shapely.validation import explain_validity

    geom = shapely.from_geojson(geojson_str)
    valid = bool(shapely.is_valid(geom))
    reason = "Valid Geometry" if valid else str(explain_validity(geom))
    vertices = int(shapely.get_num_coordinates(geom))
    geom_type = str(geom.geom_type)
    bounds = list(geom.bounds) if not geom.is_empty else []
    n_geoms = int(shapely.get_num_geometries(geom))
    return {
        "present": True,
        "geom_type": geom_type,
        "parts": n_geoms,
        "vertices": vertices,
        "bounds": [round(x, 6) for x in bounds],
        "shapely_valid": valid,
        "reason": reason,
    }


class SpatialProcessPool:
    """Lifecycle-managed ProcessPoolExecutor bounded for Railway CPU/RAM limits."""

    def __init__(self, max_workers: int = 2):
        self.max_workers = max(1, int(max_workers))
        self._executor: ProcessPoolExecutor | None = None

    def start(self) -> None:
        if self._executor is None:
            self._executor = ProcessPoolExecutor(max_workers=self.max_workers)

    def stop(self) -> None:
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=False)
            self._executor = None

    async def inspect_geojson(self, geojson_str: str | None) -> dict[str, Any]:
        if self._executor is None:
            self.start()
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, _compute_local_geometry_diagnostics, geojson_str)
