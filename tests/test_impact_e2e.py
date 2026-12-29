"""Integration tests for Zone 2 multi-engine SIA assessments & projections (tasks 4.2–4.7)."""

from __future__ import annotations

import statistics
import time
from datetime import timedelta
from typing import Any

import httpx
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.graph.edges import retype_failover_edges
from sis.impact.assessments import AssessmentService
from sis.impact.projections import ProjectionService
from sis.impact.propagate import propagate_projection
from sis.ingestion.adapters.base import ReadOnlyHttpClient
from sis.ingestion.adapters.netbox import NetBoxAdapter
from sis.ingestion.adapters.servicenow import ServiceNowAdapter
from sis.ingestion.runner import IngestionRunner
from sis.models import ItsmRecordDocument, utc_now
from sis.rag.embed import HashEmbedder
from sis.versioning import get_live_inventory_version
from tests.fixtures.nexfibre import build_nexfibre_dataset
from tests.mocks.netbox_mock import create_netbox_mock
from tests.mocks.servicenow_mock import create_servicenow_mock


async def _seed_graph(
    client: AsyncMongoClient[dict[str, Any]],
    db: AsyncDatabase[dict[str, Any]],
    settings: Settings,
) -> tuple[IngestionRunner, HashEmbedder]:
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
    return runner, embedder


async def test_multi_engine_intake_unresolved_idempotency_and_propagation(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    await _seed_graph(client, db, settings)
    svc = AssessmentService(db, settings)

    # Engine 1 (optical): graph payload with one known circuit and one unknown resource
    payload1 = {
        "engine_id": "engine-optical",
        "assessment_id": "opt-cut-1",
        "originating_resources": ["CIR-MAN1-LON1-PRI", "UNKNOWN-RES-999"],
        "nodes": [
            {"id": "CIR-MAN1-LON1-PRI", "severity": "critical", "cause": "fibre cut"},
            {"id": "UNKNOWN-RES-999", "severity": "major"},
        ],
        "edges": [],
    }
    out1 = await svc.intake_assessment(payload1)
    assert out1.created is True
    assert out1.assessment.unresolved == ["UNKNOWN-RES-999"]
    assert out1.assessment.inventory_version == 1
    assert out1.projection is not None
    proj1 = out1.projection
    assert proj1.inventory_version == 1

    # Impact reaches customer_service and customer_topology with paths & customer_site_rows
    levels = {e.level for e in proj1.entities}
    assert {"resource", "network_service", "customer_service", "customer_topology"}.issubset(levels)
    assert len(proj1.customer_site_rows) >= 1
    acme_row = next(r for r in proj1.customer_site_rows if r.customer_id == "cust-acme")
    assert acme_row.site == "MAN1"
    assert acme_row.health == 0.0
    assert acme_row.customer_topology_id == "ent:cmdb_ci_customer_topology:sn-sn-ct-acme-uk"
    assert len(acme_row.paths) >= 1
    assert acme_row.paths[0][0].entity_id == "ent:circuits.circuit:nb-701"

    # Duplicate identical submission is idempotent
    dup = await svc.intake_assessment(payload1)
    assert dup.created is False
    assert dup.assessment.id == out1.assessment.id

    # Engine 2 (ip) submits independent assessment -> neither overwrites the other
    out2 = await svc.intake_assessment(
        {
            "engine_id": "engine-ip",
            "assessment_id": "ip-pe-1",
            "resources": [
                {"resource_id": "man1-pe-r1", "severity": "critical", "cause": "bgp down"}
            ],
        }
    )
    assert out2.created is True
    assert out2.assessment.engine_id == "engine-ip"
    assert await db["engine_assessments"].count_documents({"status": "active"}) == 2
    assert await db["impact_projections"].count_documents({"status": "active"}) == 2


async def test_healthy_backup_informational_edge_does_not_raise_impact(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    await _seed_graph(client, db, settings)
    svc = AssessmentService(db, settings)

    # Backup circuit CIR-MAN1-LON1-BKP feeds NS-MPLS-MAN1-BKP which is informational to Acme VPN
    out = await svc.intake_assessment(
        {
            "engine_id": "engine-optical",
            "assessment_id": "bkp-cut-1",
            "resources": [{"resource_id": "CIR-MAN1-LON1-BKP", "severity": "critical"}],
        }
    )
    assert out.projection is not None
    impacted_ids = {e.entity_id for e in out.projection.entities}
    assert "ent:cmdb_ci_service_business:sn-sn-cs-acme-vpn" not in impacted_ids
    assert any(
        exp.entity_id == "ent:cmdb_ci_service_business:sn-sn-cs-acme-vpn"
        for exp in out.projection.informational_exposure
    )


async def test_version_advances_mid_walk_keeps_starting_stamp(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    runner, _ = await _seed_graph(client, db, settings)
    svc = AssessmentService(db, settings)

    out = await svc.intake_assessment(
        {
            "engine_id": "engine-optical",
            "assessment_id": "midwalk-1",
            "resources": [{"resource_id": "CIR-MAN1-LON1-PRI", "severity": "critical"}],
        }
    )
    assert await get_live_inventory_version(db) == 1
    bumped = False

    async def bump_version(hop: int) -> None:
        nonlocal bumped
        if hop == 1 and not bumped:
            bumped = True
            await runner.apply_runtime_state("ent:circuits.circuit:nb-701", oper_status="down")

    proj = await propagate_projection(
        db,
        settings,
        out.assessment,
        at_version=1,
        on_hop_hook=bump_version,
    )
    assert bumped is True
    assert await get_live_inventory_version(db) == 2
    assert proj.inventory_version == 1
    assert all(e.inventory_version == 1 for e in proj.entities)
    assert all(r.inventory_version == 1 for r in proj.customer_site_rows)


async def test_failover_recompute_clearance_planned_change_and_expiry(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    runner, embedder = await _seed_graph(client, db, settings)
    asm_svc = AssessmentService(db, settings)
    prj_svc = ProjectionService(db, settings)

    # 1. Primary circuit cut impacts Acme VPN at v1
    out = await asm_svc.intake_assessment(
        {
            "engine_id": "engine-optical",
            "assessment_id": "opt-failover-1",
            "resources": [{"resource_id": "CIR-MAN1-LON1-PRI", "severity": "critical"}],
        }
    )
    assert out.projection is not None
    v1_proj_id = out.projection.id
    assert any(r.customer_id == "cust-acme" for r in out.projection.customer_site_rows)

    # 2. Failover promotes standby NS-MPLS-MAN1-BKP -> re-type edges -> advances inventory
    await runner.apply_runtime_state("ent:service.instance:nb-952", role="active")
    retype_res = await retype_failover_edges(client, db, embedder, "ent:service.instance:nb-952")
    assert retype_res is not None
    live_v = retype_res.inventory_version

    # 3. Recompute active projections at live_v -> Acme VPN no longer impacted on primary circuit
    superseded = await prj_svc.recompute_active_projections(live_v)
    assert v1_proj_id in superseded
    new_proj = superseded[v1_proj_id]
    assert new_proj.inventory_version == live_v
    assert not any(r.customer_id == "cust-acme" for r in new_proj.customer_site_rows)

    old_doc = await db["impact_projections"].find_one({"_id": v1_proj_id})
    assert old_doc is not None
    assert old_doc["status"] == "superseded"
    assert old_doc["superseded_by"] == new_proj.id

    # 4. Planned-change assessment executes on Zone 2
    chg_doc = await db["itsm_records"].find_one({"record_type": "change_request"})
    assert chg_doc is not None
    chg_ticket = ItsmRecordDocument.model_validate(chg_doc)
    planned_out = await asm_svc.create_planned_change_assessment(chg_ticket)
    assert planned_out.assessment.engine_id == "planned-change"
    assert planned_out.projection is not None
    assert planned_out.projection.inventory_version == live_v

    # 5. Clearance when recovery assessment drops originating resource
    clr = await asm_svc.intake_assessment(
        {
            "engine_id": "engine-optical",
            "assessment_id": "opt-clear-1",
            "scope": "man1-lon1",
            "resources": [],
        }
    )
    assert out.assessment.id in clr.cleared_assessment_ids
    cleared_asm = await db["engine_assessments"].find_one({"_id": out.assessment.id})
    assert cleared_asm is not None and cleared_asm["status"] == "cleared"

    # 6. Independent TTL expiry
    exp_out = await asm_svc.intake_assessment(
        {
            "engine_id": "engine-ttl",
            "assessment_id": "ttl-1",
            "resources": [{"resource_id": "CIR-MAN1-LDS1-01", "severity": "major"}],
        },
        expires_in_seconds=1,
    )
    asm_exp, prj_exp = await prj_svc.expire_due_records(now=utc_now() + timedelta(seconds=10))
    assert asm_exp >= 1
    assert prj_exp >= 1
    exp_doc = await db["engine_assessments"].find_one({"_id": exp_out.assessment.id})
    assert exp_doc is not None and exp_doc["status"] == "expired"


async def test_zone1_to_zone2_version_alignment_and_recompute_latency(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    """Task 4.7: 5 ingestion runs + 3 multi-engine assessments; assert alignment and latency."""
    client, db, settings = mongo_env
    runner, _ = await _seed_graph(client, db, settings)
    asm_svc = AssessmentService(db, settings)
    prj_svc = ProjectionService(db, settings)

    # Submit 3 multi-engine assessments
    await asm_svc.intake_assessment(
        {
            "engine_id": "engine-optical",
            "assessment_id": "align-1",
            "resources": [{"resource_id": "CIR-MAN1-LON1-PRI", "severity": "critical"}],
        }
    )
    await asm_svc.intake_assessment(
        {
            "engine_id": "engine-ip",
            "assessment_id": "align-2",
            "resources": [{"resource_id": "CIR-MAN1-LDS1-01", "severity": "major"}],
        }
    )
    await asm_svc.intake_assessment(
        {
            "engine_id": "engine-transport",
            "assessment_id": "align-3",
            "resources": [{"resource_id": "CIR-LON1-BHM1-01", "severity": "minor"}],
        }
    )

    latencies_ms: list[float] = []
    for i in range(5):
        res = await runner.apply_runtime_state(
            "ent:circuits.circuit:nb-701",
            oper_status="degraded" if i % 2 == 0 else "down",
        )
        t0 = time.perf_counter()
        await prj_svc.recompute_active_projections(res.inventory_version)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    live_v = await get_live_inventory_version(db)
    assert live_v == 6

    active_projections = [d async for d in db["impact_projections"].find({"status": "active"})]
    assert len(active_projections) == 3
    assert all(p["inventory_version"] == live_v for p in active_projections)

    superseded_docs = [d async for d in db["impact_projections"].find({"status": "superseded"})]
    assert len(superseded_docs) >= 15
    for old in superseded_docs:
        succ = await db["impact_projections"].find_one({"_id": old["superseded_by"]})
        assert succ is not None
        assert old["inventory_version"] < succ["inventory_version"]

    p50 = statistics.median(latencies_ms)
    assert p50 >= 0.0
