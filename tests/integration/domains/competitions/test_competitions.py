"""Integration tests for /api/v1/competitions endpoints."""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_competition_crud_flow(client: AsyncClient, authenticated_client: AsyncClient) -> None:
    # Create requires auth
    payload = {
        "name": "December 2026 Live Lab",
        "description": "Human vs AI vs NIFTYBEES",
        "mode": "LIVE",
        "starting_capital": "100000.00",
        "blind_mode_enabled": True,
    }
    create_resp = await authenticated_client.post("/api/v1/competitions", json=payload)
    assert create_resp.status_code == 201
    create_body = create_resp.json()
    assert create_body["success"] is True
    assert create_body["error"] is None
    created = create_body["data"]
    comp_id = created["id"]
    assert created["name"] == payload["name"]
    assert created["mode"] == "LIVE"
    assert created["status"] == "ACTIVE"

    # List competitions
    list_resp = await client.get("/api/v1/competitions?mode=LIVE")
    assert list_resp.status_code == 200
    list_body = list_resp.json()
    assert list_body["success"] is True
    assert list_body["error"] is None
    assert len(list_body["data"]) == 1
    assert list_body["meta"] == {
        "total": 1,
        "page": 1,
        "limit": 20,
        "total_pages": 1,
        "skip": 0,
        "has_next": False,
        "has_prev": False,
    }

    # Get competition
    get_resp = await client.get(f"/api/v1/competitions/{comp_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["data"]["id"] == comp_id

    # Patch competition
    patch_resp = await authenticated_client.patch(
        f"/api/v1/competitions/{comp_id}",
        json={"status": "PAUSED", "blind_mode_enabled": False},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["data"]["status"] == "PAUSED"
    assert patch_resp.json()["data"]["blind_mode_enabled"] is False

    # Missing ID -> 404
    missing_resp = await client.get(f"/api/v1/competitions/{uuid4()}")
    assert missing_resp.status_code == 404
    missing_body = missing_resp.json()
    assert missing_body["success"] is False
    assert missing_body["data"] is None
    assert missing_body["error"]["code"] == "COMPETITION_NOT_FOUND"


@pytest.mark.asyncio
async def test_competition_create_unauthenticated_and_validation(client: AsyncClient) -> None:
    resp = await client.post("/api/v1/competitions", json={"name": "No Auth"})
    assert resp.status_code == 401
    assert resp.json()["success"] is False
