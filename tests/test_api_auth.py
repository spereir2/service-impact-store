"""API key authentication for protected FastAPI routes."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.api.app import create_app
from sis.config import Settings
from sis.rag.embed import HashEmbedder


def test_create_app_requires_configured_api_key() -> None:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        embedder="hash",
        api_key="",
        netbox_webhook_secret="sis-test-netbox-webhook-secret",
        servicenow_webhook_secret="sis-test-servicenow-webhook-secret",
    )
    with pytest.raises(RuntimeError, match="SIS_API_KEY"):
        create_app(settings=settings)


async def test_protected_routes_require_matching_api_key(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    embedder = HashEmbedder(dims=settings.embedding_dims)
    app = create_app(client=client, db=db, settings=settings, embedder=embedder)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://sis-api",
        ) as api,
    ):
        missing = await api.get("/outages")
        assert missing.status_code == 401
        assert missing.json()["detail"] == "Invalid API key"

        missing_write = await api.post(
            "/sia/assessments",
            json={
                "engine_id": "engine-optical",
                "assessment_id": "auth-missing",
                "payload": {"originating_resources": [], "nodes": [], "edges": []},
            },
        )
        assert missing_write.status_code == 401

        wrong = await api.get("/outages", headers={"X-API-Key": "wrong-key"})
        assert wrong.status_code == 401
        assert wrong.json()["detail"] == "Invalid API key"

        empty = await api.get("/freshness", headers={"X-API-Key": ""})
        assert empty.status_code == 401

        accepted = await api.get("/outages", headers={"X-API-Key": settings.api_key})
        assert accepted.status_code == 200
        assert accepted.json()["items"] == []

        health = await api.get("/health")
        assert health.status_code == 200
