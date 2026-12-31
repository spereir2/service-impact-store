"""Integration tests for ingestion runner, webhooks, runtime state, and E2E (tasks 2.7–2.10)."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.ingestion.adapters.base import ReadOnlyHttpClient, SourceObject
from sis.ingestion.adapters.netbox import NetBoxAdapter
from sis.ingestion.adapters.servicenow import ServiceNowAdapter
from sis.ingestion.runner import IngestionRunner
from sis.ingestion.webhooks import (
    WebhookDebouncer,
    compute_hmac_signature,
    verify_hmac_signature,
)
from sis.models import Alarm, EntityDocument
from sis.rag.embed import HashEmbedder
from sis.versioning import get_live_inventory_version
from tests.fixtures.nexfibre import build_nexfibre_dataset
from tests.mocks.netbox_mock import create_netbox_mock
from tests.mocks.servicenow_mock import create_servicenow_mock


async def test_runner_error_isolation_yields_partial(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    runner = IngestionRunner(client, db, settings, HashEmbedder(dims=settings.embedding_dims))

    objs = [
        SourceObject(
            system="netbox",
            object_type="dcim.device",
            source_id=10,
            payload={"id": 10, "name": "ok-r1", "site": {"name": "MAN1"}},
        ),
        SourceObject(
            system="servicenow",
            object_type="incident",
            source_id="inc-bad",
            payload={"number": "INC-BAD"},  # missing short_description
        ),
    ]
    res = await runner.ingest_source_objects(source="mixed", objects=objs, mode="poll")
    assert res.status == "partial"
    assert res.inventory_version == 1
    assert await db["entities"].find_one({"_id": "ent:dcim.device:nb-10"}) is not None

    run_doc = await db["ingestion_runs"].find_one({"_id": res.run_id})
    assert run_doc is not None
    assert run_doc["status"] == "partial"
    assert len(run_doc["errors"]) == 1


async def test_webhook_hmac_idempotency_and_debounce_burst(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    runner = IngestionRunner(client, db, settings, HashEmbedder(dims=settings.embedding_dims))

    body = b'{"event":"updated","model":"device","data":{"id":101}}'
    sig = compute_hmac_signature(body, settings.netbox_webhook_secret)
    assert verify_hmac_signature(body, sig, settings.netbox_webhook_secret) is True
    assert verify_hmac_signature(body, f"sha256={sig}", settings.netbox_webhook_secret) is True
    assert verify_hmac_signature(body, "bad-sig", settings.netbox_webhook_secret) is False
    assert verify_hmac_signature(body, sig, "") is False

    debouncer = WebhookDebouncer(db, runner, debounce_seconds=0.25)

    # Burst of 20 distinct webhook events -> single inventory version advance
    for i in range(1, 21):
        obj = SourceObject(
            system="netbox",
            object_type="dcim.device",
            source_id=5000 + i,
            payload={"id": 5000 + i, "name": f"burst-dev-{i}", "site": {"name": "MAN1"}},
        )
        enq = await debouncer.enqueue(
            system="netbox",
            object_id=5000 + i,
            action="updated",
            timestamp="2026-06-01T09:00:00Z",
            objects=[obj],
        )
        assert enq.accepted is True
        assert enq.duplicate is False

    await debouncer.wait_for_flush()
    assert await get_live_inventory_version(db) == 1

    # Duplicate delivery ignored -> version and record_version stay at 1
    dup_obj = SourceObject(
        system="netbox",
        object_type="dcim.device",
        source_id=5001,
        payload={"id": 5001, "name": "burst-dev-1-dup", "site": {"name": "MAN1"}},
    )
    dup = await debouncer.enqueue(
        system="netbox",
        object_id=5001,
        action="updated",
        timestamp="2026-06-01T09:00:00Z",
        objects=[dup_obj],
    )
    assert dup.duplicate is True
    assert dup.accepted is False
    assert await get_live_inventory_version(db) == 1
    doc = await db["entities"].find_one({"_id": "ent:dcim.device:nb-5001"})
    assert doc is not None
    assert doc["record_version"] == 1


async def test_runtime_state_preserves_edges_and_emits_change_stream(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    runner = IngestionRunner(client, db, settings, HashEmbedder(dims=settings.embedding_dims))

    # Seed one device with an edge via poll
    dataset = build_nexfibre_dataset()
    nb_app = create_netbox_mock(dataset)
    async with ReadOnlyHttpClient(
        base_url="http://netbox-mock",
        transport=httpx.ASGITransport(app=nb_app),
    ) as nb_http:
        await runner.run_poll([NetBoxAdapter(nb_http)], use_hwm=False)

    doc_before = await db["entities"].find_one({"name": "man1-core-r1"})
    assert doc_before is not None
    ent_id = str(doc_before["_id"])
    edges_before = list(doc_before["edges"])
    assert len(edges_before) > 0

    received: list[dict[str, Any]] = []
    ready = asyncio.Event()

    async def watch_entity() -> None:
        async with await db["entities"].watch(
            [{"$match": {"documentKey._id": ent_id}}],
            full_document="updateLookup",
        ) as stream:
            ready.set()
            async for change in stream:
                received.append(change)
                break

    watcher = asyncio.create_task(watch_entity())
    await asyncio.wait_for(ready.wait(), timeout=5.0)

    await runner.apply_runtime_state(
        ent_id,
        oper_status="degraded",
        append_alarm=Alarm(alarm_id="ALM-1", severity="critical", message="LOS on et-0/0/0"),
    )

    await asyncio.wait_for(watcher, timeout=5.0)
    assert len(received) == 1

    doc_after = await db["entities"].find_one({"_id": ent_id})
    assert doc_after is not None
    ent_after = EntityDocument.model_validate(doc_after)
    assert ent_after.edges == EntityDocument.model_validate(doc_before).edges
    assert ent_after.state.oper_status == "degraded"
    assert len(ent_after.state.alarms) == 1
    assert ent_after.state.alarms[0].alarm_id == "ALM-1"


async def test_ingestion_end_to_end_history_versions_and_get_only(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    runner = IngestionRunner(client, db, settings, HashEmbedder(dims=settings.embedding_dims))
    dataset = build_nexfibre_dataset()
    nb_app = create_netbox_mock(dataset)
    sn_app = create_servicenow_mock(dataset)

    async with (
        ReadOnlyHttpClient(
            base_url="http://netbox-mock",
            transport=httpx.ASGITransport(app=nb_app),
        ) as nb_http,
        ReadOnlyHttpClient(
            base_url="http://servicenow-mock",
            transport=httpx.ASGITransport(app=sn_app),
        ) as sn_http,
    ):
        nb_adapter = NetBoxAdapter(nb_http)
        sn_adapter = ServiceNowAdapter(sn_http)

        # Full poll -> inventory version 1
        r1 = await runner.run_poll([nb_adapter, sn_adapter], use_hwm=False)
        assert r1.inventory_version == 1
        assert r1.status == "succeeded"

        # Second poll with no changes -> inventory version remains 1
        r_noop = await runner.run_poll([nb_adapter, sn_adapter], use_hwm=True)
        assert r_noop.version_advanced is False
        assert r_noop.inventory_version == 1

        # All outbound requests across both sources were strictly GET
        assert len(nb_http.request_log) > 0
        assert len(sn_http.request_log) > 0
        assert all(req["method"] == "GET" for req in nb_http.request_log)
        assert all(req["method"] == "GET" for req in sn_http.request_log)

    # Verify expected counts (reconciled devices, sites, circuits, services, customer entities)
    assert await db["entities"].count_documents({"level": "customer_service"}) == 4
    assert await db["entities"].count_documents({"level": "customer_topology"}) == 3
    assert await db["itsm_records"].count_documents({"record_type": "incident"}) == 1
    assert await db["itsm_records"].count_documents({"record_type": "problem"}) == 2
    assert await db["itsm_records"].count_documents({"record_type": "change_request"}) == 1

    # Apply two webhook updates to man1-core-r1 -> record versions 1, 2, 3 retrievable
    dev_doc = await db["entities"].find_one({"name": "man1-core-r1"})
    assert dev_doc is not None
    ent_id = str(dev_doc["_id"])

    r2 = await runner.apply_runtime_state(ent_id, oper_status="degraded")
    assert r2.inventory_version == 2
    r3 = await runner.apply_runtime_state(ent_id, oper_status="down")
    assert r3.inventory_version == 3

    latest = await db["entities"].find_one({"_id": ent_id})
    assert latest is not None
    assert latest["record_version"] == 3
    assert latest["inventory_version"] == 3

    hist_docs = [
        h async for h in db["entity_history"].find({"entity_id": ent_id}).sort("record_version", 1)
    ]
    assert [h["record_version"] for h in hist_docs] == [1, 2]
    assert [h["inventory_version"] for h in hist_docs] == [1, 2]
