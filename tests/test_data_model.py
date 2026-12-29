"""Integration test for single-lookup denormalised entity view across all 4 levels (task 1.8)."""

from __future__ import annotations

from typing import Any

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.models import Edge, EntityDocument, SourceRef
from sis.rag.embed import HashEmbedder, ensure_embedding, render_entity_summary
from sis.versioning import commit_run


async def test_four_level_single_lookup_denormalised_view(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, _ = mongo_env
    embedder = HashEmbedder(dims=1024)

    raw_entities = [
        EntityDocument(
            _id="ent:res:dev-1",
            level="resource",
            kind="device",
            name="man-core-r1",
            site="MAN1",
            sources=[SourceRef(system="netbox", type="dcim.device", id=101)],
            attrs={"role": "core", "serial": "SN-101"},
        ),
        EntityDocument(
            _id="ent:ns:mpls-1",
            level="network_service",
            kind="mpls_backbone",
            name="NW-MPLS-MAN1",
            site="MAN1",
            sources=[SourceRef(system="netbox", type="service.instance", id=201)],
            edges=[
                Edge(
                    target="ent:res:dev-1",
                    rel="realised_by",
                    type="impacting",
                    target_level="resource",
                )
            ],
        ),
        EntityDocument(
            _id="ent:cs:vpn-1",
            level="customer_service",
            kind="l3vpn",
            name="Acme Enterprise VPN",
            site="MAN1",
            customer_id="cust-acme",
            sources=[SourceRef(system="servicenow", type="cmdb_ci_service_business", id="ci-301")],
            edges=[
                Edge(
                    target="ent:ns:mpls-1",
                    rel="depends_on",
                    type="impacting",
                    target_level="network_service",
                )
            ],
        ),
        EntityDocument(
            _id="ent:ct:acme-uk",
            level="customer_topology",
            kind="site_group",
            name="Acme UK Topology",
            site="MAN1",
            customer_id="cust-acme",
            sources=[SourceRef(system="servicenow", type="cmdb_ci_customer_topology", id="ci-401")],
            edges=[
                Edge(
                    target="ent:cs:vpn-1",
                    rel="aggregates",
                    type="impacting",
                    target_level="customer_service",
                )
            ],
        ),
    ]

    embedded: list[EntityDocument] = []
    for ent in raw_entities:
        summary = render_entity_summary(ent)
        s_hash, vec, model_id, _ = ensure_embedding(summary, "", None, None, embedder)
        embedded.append(
            ent.model_copy(
                update={
                    "summary": summary,
                    "summary_hash": s_hash,
                    "embedding": vec,
                    "embedding_model": model_id,
                }
            )
        )

    res = await commit_run(client, db, source="netbox", entity_upserts=embedded)
    assert res.inventory_version == 1

    # Verify each of the 4 levels can be read in full in a single find_one lookup
    for expected in embedded:
        doc = await db["entities"].find_one({"_id": expected.id})
        assert doc is not None
        parsed = EntityDocument.model_validate(doc)
        assert parsed.level == expected.level
        assert parsed.site == "MAN1"
        assert parsed.customer_id == expected.customer_id
        assert parsed.inventory_version == 1
        assert parsed.record_version == 1
        assert parsed.state.oper_status == "up"
        assert len(parsed.edges) == len(expected.edges)
        assert parsed.embedding is not None and len(parsed.embedding) == 1024
        assert parsed.embedding_model == "hash-1024"
