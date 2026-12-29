"""Integration tests for Zone 1 transactional versioning (task 1.6)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pymongo import AsyncMongoClient
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.models import EntityDocument, SourceRef
from sis.versioning import commit_run, get_live_inventory_version


def _device(ent_id: str, name: str, serial: str, site: str = "MAN1") -> EntityDocument:
    return EntityDocument(
        _id=ent_id,
        level="resource",
        kind="device",
        name=name,
        site=site,
        sources=[SourceRef(system="netbox", type="dcim.device", id=serial)],
        attrs={"serial": serial},
    )


async def test_commit_run_advances_version_and_records_history(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, _ = mongo_env
    assert await get_live_inventory_version(db) == 0

    r1 = await commit_run(
        client,
        db,
        source="netbox",
        entity_upserts=[_device("ent:dev:1", "man-core-r1", "SN-001")],
    )
    assert r1.version_advanced is True
    assert r1.inventory_version == 1
    assert await get_live_inventory_version(db) == 1

    # Second change to same entity increments record_version and archives version 1
    r2 = await commit_run(
        client,
        db,
        source="netbox",
        entity_upserts=[_device("ent:dev:1", "man-core-r1-renamed", "SN-001")],
    )
    assert r2.inventory_version == 2
    current = await db["entities"].find_one({"_id": "ent:dev:1"})
    assert current is not None
    assert current["record_version"] == 2
    assert current["inventory_version"] == 2
    assert current["name"] == "man-core-r1-renamed"

    hist = await db["entity_history"].find_one({"entity_id": "ent:dev:1", "record_version": 1})
    assert hist is not None
    assert hist["inventory_version"] == 1
    assert hist["document"]["name"] == "man-core-r1"


async def test_empty_run_keeps_version(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, _ = mongo_env
    r1 = await commit_run(
        client,
        db,
        source="netbox",
        entity_upserts=[_device("ent:dev:1", "man-core-r1", "SN-001")],
    )
    assert r1.inventory_version == 1

    r_empty = await commit_run(client, db, source="netbox", entity_upserts=[], itsm_upserts=[])
    assert r_empty.version_advanced is False
    assert r_empty.inventory_version == 1
    assert await get_live_inventory_version(db) == 1


async def test_aborted_transaction_does_not_consume_version(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, _ = mongo_env
    r1 = await commit_run(
        client,
        db,
        source="netbox",
        entity_upserts=[_device("ent:dev:1", "man-core-r1", "SN-001")],
    )
    assert r1.inventory_version == 1

    async def fail_before_commit(_session: AsyncClientSession, _ver: int) -> None:
        raise RuntimeError("simulated mid-transaction failure")

    with pytest.raises(RuntimeError, match="simulated mid-transaction failure"):
        await commit_run(
            client,
            db,
            source="netbox",
            entity_upserts=[_device("ent:dev:2", "man-core-r2", "SN-002")],
            on_before_commit=fail_before_commit,
        )

    assert await get_live_inventory_version(db) == 1
    assert await db["entities"].find_one({"_id": "ent:dev:2"}) is None

    # Next successful run receives version 2 (no gap!)
    r2 = await commit_run(
        client,
        db,
        source="netbox",
        entity_upserts=[_device("ent:dev:2", "man-core-r2", "SN-002")],
    )
    assert r2.inventory_version == 2


async def test_concurrent_runs_receive_distinct_versions(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, _ = mongo_env

    res_a, res_b = await asyncio.gather(
        commit_run(
            client,
            db,
            source="netbox",
            entity_upserts=[_device("ent:dev:a", "router-a", "SN-A")],
        ),
        commit_run(
            client,
            db,
            source="servicenow",
            entity_upserts=[_device("ent:dev:b", "router-b", "SN-B")],
        ),
    )

    assert res_a.inventory_version != res_b.inventory_version
    assert {res_a.inventory_version, res_b.inventory_version} == {1, 2}
    assert await get_live_inventory_version(db) == 2
