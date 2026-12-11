"""Root Admin settings — safe capability metadata only (no secrets, no settings table)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .data_quality import SCHEMA_NOTES as DQ_NOTES
from .imports import SCHEMA_NOTES as IMPORT_NOTES

# Hard-coded module capabilities derived from live API contracts.
# Never include credentials, JWT secrets, connection strings, or env values.
#
# Workstream C owns import commit + DQ resolve flags (true when those endpoints work).
# Workstream A (GIS write / wards) and Workstream B (results corrections) flip their
# own flags when their endpoints land — leave comments, do not claim their scope.
CAPABILITIES: dict[str, Any] = {
    "modules": {
        "dashboard": {"read": True, "write": False},
        "users": {"read": True, "write": True},
        "geography": {
            "districts": {"read": True, "create": True, "update": True},
            "constituencies": {"read": True, "create": True, "update": True},
            "villages": {"read": True, "create": True, "update": True},
            "urban_wards": {"available": True},
        },
        # GIS Studio: create/patch/validate/versions/rollback/export/import + snap/split/merge.
        "gis_boundaries": {
            "read": True,
            "write": True,
            "versioning": True,
            "rollback": True,
            "advanced_editing": True,
            "geojson_import": True,
            "geojson_export": True,
        },
        "polling_stations": {"read": True, "write": True},
        "election_booths": {"read": True, "write": True},
        "elections": {"read": True, "write": True},
        "parties": {"read": True, "write": True},
        "candidates": {"read": True, "write": True},
        # Corrections only — create/hard-delete remain 501.
        "booth_results": {"read": True, "write": True, "corrections": True},
        "audit_logs": {
            "read": True,
            "write": False,
            "delete": False,
            "entity_filters": True,
        },
        "data_quality": {
            "read": True,
            "resolve_persistent": True,
            "fabricated_scores": False,
        },
        "imports": {
            "upload_staging": True,
            "validate_dry_run": True,
            "abort": True,
            "commit": True,
            # Staging /import-batches/geojson stays 501; GIS uses /boundaries/import.
            "geojson": False,
            "production_refresh": False,
        },
        "settings": {
            "demo_controls": False,
            "persisted_server_settings": False,
            "browser_local_preferences": True,
        },
    },
    "limits": {
        "export_max_rows": 5000,
        "import_upload_max_rows": IMPORT_NOTES.get("upload_max_rows", 5000),
        "page_size_max": 100,
    },
    "schema_notes": {
        "data_quality": {
            "fabricated_scores": DQ_NOTES.get("fabricated_scores", False),
            "resolution_persistent": DQ_NOTES.get("resolution_persistent", False),
            "auto_resolve_allowed": DQ_NOTES.get("auto_resolve_allowed", False),
            "resolution_table": DQ_NOTES.get("resolution_table"),
        },
        "imports": {
            "commit_allowed": IMPORT_NOTES.get("commit_allowed", False),
            "refresh_allowed": IMPORT_NOTES.get("refresh_allowed", False),
            "geojson_import_allowed": IMPORT_NOTES.get("geojson_import_allowed", False),
            "allowed_statuses": IMPORT_NOTES.get("allowed_statuses", []),
        },
    },
    "security": {
        "credentials_exposed": False,
        "jwt_secrets_exposed": False,
        "demo_reset_available": False,
        "simulated_latency_available": False,
        "mock_audit_toggle_available": False,
    },
}


async def get_settings_capabilities(
    session: AsyncSession | None = None,
) -> dict[str, Any]:
    """Return non-sensitive capability metadata for the Settings console.

    ``session`` is accepted for dependency-injection symmetry but unused —
    capabilities are contract metadata, not DB-backed configuration.
    """
    _ = session
    return {
        "capabilities": CAPABILITIES,
        "preferences_storage": "browser_local",
        "server_settings_table": False,
    }
