from unittest.mock import AsyncMock, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import require_user, router


def _make_client(mock_pool):
    app = FastAPI()
    app.include_router(router, prefix="/api/caller")
    app.state.pool = mock_pool
    app.dependency_overrides[require_user] = lambda: {"username": "test_caller", "role": "caller"}
    return TestClient(app)


def test_create_village_success():
    pool = MagicMock()
    pool.fetchrow = AsyncMock(
        side_effect=[
            {"ac_no": 101},  # assemblies lookup
            None,            # existing village lookup
            {"village_id": 55, "name": "Rampur Kalan", "ac_no": 101},  # insert
        ]
    )
    client = _make_client(pool)

    resp = client.post("/api/caller/villages", json={"ac_no": 101, "name": "  Rampur   Kalan  "})
    assert resp.status_code == 201
    assert resp.json() == {
        "village_id": 55,
        "name": "Rampur Kalan",
        "ac_no": 101,
        "contact_count": 0,
        "already_exists": False,
    }


def test_create_village_duplicate_returns_existing():
    pool = MagicMock()
    pool.fetchrow = AsyncMock(
        side_effect=[
            {"ac_no": 101},  # assemblies lookup
            {"village_id": 12, "name": "Rampur Kalan", "ac_no": 101},  # existing match
        ]
    )
    client = _make_client(pool)

    resp = client.post("/api/caller/villages", json={"ac_no": 101, "name": "rampur kalan"})
    assert resp.status_code == 201
    assert resp.json() == {
        "village_id": 12,
        "name": "Rampur Kalan",
        "ac_no": 101,
        "contact_count": 0,
        "already_exists": True,
    }


def test_create_village_blank_name_returns_400():
    pool = MagicMock()
    client = _make_client(pool)

    resp = client.post("/api/caller/villages", json={"ac_no": 101, "name": "   "})
    assert resp.status_code == 400


def test_create_village_missing_assembly_returns_404():
    pool = MagicMock()
    pool.fetchrow = AsyncMock(return_value=None)
    client = _make_client(pool)

    resp = client.post("/api/caller/villages", json={"ac_no": 9999, "name": "Rampur"})
    assert resp.status_code == 404
