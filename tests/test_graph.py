"""Integration tests for the four-level assurance graph (tasks 3.1–3.5)."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.graph.edges import retype_failover_edges
from sis.graph.repo import GraphRepository
from sis.ingestion.adapters.base import ReadOnlyHttpClient
from sis.ingestion.adapters.netbox import NetBoxAdapter
from sis.ingestion.adapters.servicenow import ServiceNowAdapter
from sis.ingestion.runner import IngestionRunner
from sis.models import EntityDocument
from sis.rag.embed import HashEmbedder
from tests.fixtures.nexfibre import build_nexfibre_dataset
from tests.mocks.netbox_mock import create_netbox_mock
from tests.mocks.servicenow_mock import create_servicenow_mock


async def _seed_nexfibre(
    client: AsyncMongoClient[dict[str, Any]],
    db: AsyncDatabase[dict[str, Any]],
    settings: Settings,
) -> tuple[IngestionRunner, GraphRepository, HashEmbedder]:
    embedder = HashEmbedder(dims=settings.embedding_dims)
    runner = IngestionRunner(client, db, settings, embedder)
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
        await runner.run_poll([NetBoxAdapter(nb_http), ServiceNowAdapter(sn_http)], use_hwm=False)
    return runner, GraphRepository(db, settings, embedder), embedder


def _plan_uses_ixscan(plan: dict[str, Any], index_name: str) -> bool:
    """Recursively check winningPlan for an IXSCAN stage on index_name."""
    stack: list[Any] = [plan.get("queryPlanner", {}).get("winningPlan", {})]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if node.get("stage") == "IXSCAN" and node.get("indexName") == index_name:
                return True
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return False


async def test_reverse_dependants_uses_ixscan_and_vector_search_filters_level(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    _, repo, _ = await _seed_nexfibre(client, db, settings)

    # Reverse dependant lookup uses IXSCAN on edges_target_type
    circuit_id = "ent:circuits.circuit:nb-701"
    deps = await repo.find_dependants(circuit_id, edge_type="impacting")
    assert any(d.id == "ent:service.instance:nb-951" for d in deps)

    plan = await repo.explain_dependants(circuit_id, edge_type="impacting")
    assert _plan_uses_ixscan(plan, "edges_target_type")

    # Wait briefly for Atlas Local mongot to index newly inserted embeddings
    hits: list[tuple[EntityDocument, float]] = []
    for _ in range(15):
        hits = await repo.vector_search(
            "Acme Enterprise VPN MAN1",
            level="customer_service",
            limit=5,
        )
        if hits:
            break
        await asyncio.sleep(0.5)

    assert len(hits) > 0
    assert all(ent.level == "customer_service" for ent, _ in hits)


async def test_point_in_time_snapshot_read(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    runner, repo, _ = await _seed_nexfibre(client, db, settings)

    dev_doc = await db["entities"].find_one({"name": "man1-core-r1"})
    assert dev_doc is not None
    ent_id = str(dev_doc["_id"])

    # Advance entity at inventory version 2
    await runner.apply_runtime_state(ent_id, oper_status="down")

    latest = await repo.get_entity(ent_id)
    assert latest is not None
    assert latest.state.oper_status == "down"
    assert latest.inventory_version == 2

    at_v1 = await repo.get_entity(ent_id, at_version=1)
    assert at_v1 is not None
    assert at_v1.state.oper_status == "up"
    assert at_v1.inventory_version == 1


async def test_failover_retypes_edges_and_regenerates_embedding(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    runner, repo, embedder = await _seed_nexfibre(client, db, settings)

    cs_id = "ent:cmdb_ci_service_business:sn-sn-cs-acme-vpn"
    before = await repo.get_entity(cs_id)
    assert before is not None
    edges_before = {e.target: e.type for e in before.edges}
    assert edges_before["ent:service.instance:nb-951"] == "impacting"
    assert edges_before["ent:service.instance:nb-952"] == "informational"
    hash_before = before.summary_hash

    # Standby path becomes active -> re-type edges
    await runner.apply_runtime_state("ent:service.instance:nb-952", role="active")
    retype_res = await retype_failover_edges(client, db, embedder, "ent:service.instance:nb-952")
    assert retype_res is not None
    assert retype_res.version_advanced is True

    after = await repo.get_entity(cs_id)
    assert after is not None
    edges_after = {e.target: e.type for e in after.edges}
    assert edges_after["ent:service.instance:nb-952"] == "impacting"
    assert edges_after["ent:service.instance:nb-951"] == "informational"
    assert after.record_version == before.record_version + 1
    assert after.summary_hash != hash_before


async def test_fixture_reachability_and_cycle_termination(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    _, repo, _ = await _seed_nexfibre(client, db, settings)

    # Every customer_topology reaches at least one resource through impacting edges
    topologies = [
        EntityDocument.model_validate(d)
        async for d in db["entities"].find({"level": "customer_topology"})
    ]
    assert len(topologies) == 3
    for topo in topologies:
        resources = await repo.reach_resources_from(topo.id)
        assert len(resources) >= 1, f"{topo.id} failed to reach any resource"

    # NorthBank topology traverses cyclic NS-RING-LDS1-A <-> NS-RING-LDS1-B and terminates cleanly
    nb_resources = await repo.reach_resources_from(
        "ent:cmdb_ci_customer_topology:sn-sn-ct-northbank-uk"
    )
    assert len(nb_resources) == len(set(nb_resources))
    assert "ent:circuits.circuit:nb-703" in nb_resources
