"""HMAC webhook authentication for NetBox and ServiceNow deliveries."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.api.app import create_app
from sis.config import Settings
from sis.ingestion.webhooks import compute_hmac_signature
from sis.rag.embed import HashEmbedder
from tests.conftest import TEST_API_KEY, TEST_NETBOX_WEBHOOK_SECRET, TEST_SERVICENOW_WEBHOOK_SECRET


def _settings(**overrides: str) -> Settings:
    values: dict[str, str] = {
        "api_key": TEST_API_KEY,
        "netbox_webhook_secret": TEST_NETBOX_WEBHOOK_SECRET,
        "servicenow_webhook_secret": TEST_SERVICENOW_WEBHOOK_SECRET,
    }
    values.update(overrides)
    return Settings(_env_file=None, embedder="hash", **values)  # type: ignore[call-arg]


def test_create_app_requires_configured_netbox_webhook_secret() -> None:
    settings = _settings(netbox_webhook_secret="")
    with pytest.raises(RuntimeError, match="SIS_NETBOX_WEBHOOK_SECRET"):
        create_app(settings=settings)


def test_create_app_requires_configured_servicenow_webhook_secret() -> None:
    settings = _settings(servicenow_webhook_secret="")
    with pytest.raises(RuntimeError, match="SIS_SERVICENOW_WEBHOOK_SECRET"):
        create_app(settings=settings)


async def test_webhook_routes_reject_wrong_signature_and_accept_correct_signature(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    embedder = HashEmbedder(dims=settings.embedding_dims)
    app = create_app(client=client, db=db, settings=settings, embedder=embedder)

    netbox_payload = {
        "event": "updated",
        "model": "dcim.device",
        "timestamp": "2026-06-01T10:00:00Z",
        "data": {"id": 101, "name": "man1-core-r1", "site": {"name": "MAN1"}},
    }
    servicenow_payload = {
        "action": "updated",
        "table": "incident",
        "timestamp": "2026-06-01T10:00:00Z",
        "record": {
            "sys_id": "inc-webhook-auth",
            "number": "INC-WEBHOOK-AUTH",
            "short_description": "Webhook auth coverage",
        },
    }
    netbox_body = json.dumps(netbox_payload).encode("utf-8")
    servicenow_body = json.dumps(servicenow_payload).encode("utf-8")
    netbox_sig = compute_hmac_signature(netbox_body, settings.netbox_webhook_secret)
    servicenow_sig = compute_hmac_signature(servicenow_body, settings.servicenow_webhook_secret)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://sis-api",
        ) as api,
    ):
        missing_nb = await api.post(
            "/webhooks/netbox",
            content=netbox_body,
            headers={"Content-Type": "application/json"},
        )
        assert missing_nb.status_code == 401
        assert missing_nb.json()["detail"] == "Invalid NetBox webhook HMAC signature"

        wrong_nb = await api.post(
            "/webhooks/netbox",
            content=netbox_body,
            headers={
                "Content-Type": "application/json",
                "X-Hook-Signature": "sha256=deadbeef",
            },
        )
        assert wrong_nb.status_code == 401

        empty_nb = await api.post(
            "/webhooks/netbox",
            content=netbox_body,
            headers={"Content-Type": "application/json", "X-Hook-Signature": ""},
        )
        assert empty_nb.status_code == 401

        accepted_nb = await api.post(
            "/webhooks/netbox",
            content=netbox_body,
            headers={
                "Content-Type": "application/json",
                "X-Hook-Signature": f"sha256={netbox_sig}",
            },
        )
        assert accepted_nb.status_code == 200
        assert accepted_nb.json()["accepted"] is True
        assert accepted_nb.json()["duplicate"] is False

        missing_sn = await api.post(
            "/webhooks/servicenow",
            content=servicenow_body,
            headers={"Content-Type": "application/json"},
        )
        assert missing_sn.status_code == 401
        assert missing_sn.json()["detail"] == "Invalid ServiceNow webhook HMAC signature"

        wrong_sn = await api.post(
            "/webhooks/servicenow",
            content=servicenow_body,
            headers={
                "Content-Type": "application/json",
                "X-Hook-Signature": compute_hmac_signature(
                    servicenow_body, "wrong-servicenow-secret"
                ),
            },
        )
        assert wrong_sn.status_code == 401

        accepted_sn = await api.post(
            "/webhooks/servicenow",
            content=servicenow_body,
            headers={
                "Content-Type": "application/json",
                "X-Hook-Signature": servicenow_sig,
            },
        )
        assert accepted_sn.status_code == 200
        assert accepted_sn.json()["accepted"] is True
        assert accepted_sn.json()["duplicate"] is False
