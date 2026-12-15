"""Root Admin HTTP router — registers domain route modules under /api/root-admin."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from .dependencies import require_root_admin
from .routes import (
    audit_logs,
    dashboard,
    data_quality,
    elections,
    geography,
    gis,
    gis_integrity,
    imports,
    polling,
    polling_identity,
    job_stream,
    results,
    settings,
    users,
)

# Router-level auth as belt-and-suspenders; handlers still Depends(require_root_admin)
# when they need the acting identity injected.
router = APIRouter(
    prefix="/api/root-admin",
    tags=["Root Admin"],
    dependencies=[Depends(require_root_admin)],
)
router.include_router(users.router)
router.include_router(dashboard.router)
router.include_router(geography.router)
router.include_router(gis.router)
router.include_router(gis_integrity.router)
router.include_router(polling.router)
router.include_router(polling_identity.router)
router.include_router(job_stream.router)
router.include_router(elections.router)
router.include_router(results.router)
router.include_router(audit_logs.router)
router.include_router(data_quality.router)
router.include_router(imports.router)
router.include_router(settings.router)
