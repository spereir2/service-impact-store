"""Integration tests for Zone 3 outage event envelopes (tasks 5.1–5.6)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import httpx
import pytest
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.impact.assessments import AssessmentService
from sis.impact.projections import ProjectionService
from sis.ingestion.adapters.base import ReadOnlyHttpClient
from sis.ingestion.adapters.netbox import NetBoxAdapter
from sis.ingestion.adapters.servicenow import ServiceNowAdapter
from sis.ingestion.runner import IngestionRunner
from sis.models import ItsmRecordDocument
from sis.outages.envelope import OutageEnvelopeStore
from sis.outages.freeze import OutageFrozenError, freeze_outage
from sis.outages.intake import OutageIntakeService
from sis.outages.lifecycle import propagate_projection_supersession, transition_lifecycle
from sis.rag.embed import HashEmbedder
from tests.fixtures.nexfibre import build_nexfibre_dataset
from tests.mocks.netbox_mock import create_netbox_mock
from tests.mocks.servicenow_mock import create_servicenow_mock


async def _seed_all(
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


async def test_impact_first_envelope_multi_ticket_explicit_kind_and_no_local_blast_radius(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    _, embedder = await _seed_all(client, db, settings)

    asm_svc = AssessmentService(db, settings)
    intake = OutageIntakeService(db, settings, embedder)
    store = OutageEnvelopeStore(db, settings, embedder)

    # 1. SIA assessment opens outage envelope BEFORE any ticket settles
    out_opt = await asm_svc.intake_assessment(
        {
            "engine_id": "engine-optical",
            "assessment_id": "opt-1",
            "originating_resources": ["CIR-MAN1-LON1-PRI"],
            "nodes": [{"id": "CIR-MAN1-LON1-PRI", "severity": "critical", "cause": "fibre cut"}],
            "edges": [],
        }
    )
    assert out_opt.projection is not None
    envelope = await intake.on_assessment_and_projection(out_opt.assessment, out_opt.projection)
    assert envelope is not None
    assert envelope.kind == "unplanned"
    assert envelope.lifecycle_state == "active"
    assert envelope.correlation_status == "pending"
    assert envelope.ticket_links == []
    assert "engine-optical" in envelope.assessment_refs
    assert "engine-optical" in envelope.projection_refs

    # Raw MongoDB document contains NO locally computed blast-radius rows
    raw_doc = await db["outages"].find_one({"_id": envelope.id})
    assert raw_doc is not None
    assert "customer_site_rows" not in raw_doc
    assert "affected_services" not in raw_doc
    assert "affected" not in raw_doc

    # Resolved view cleanly joins derived customer_site_rows from Zone 2
    view = await store.resolve_view(envelope)
    assert len(view.customer_site_rows) >= 1
    assert any(r.customer_id == "cust-acme" and r.site == "MAN1" for r in view.customer_site_rows)

    # 2. Second SIA engine adds independent assessment pointers to the same envelope
    out_ip = await asm_svc.intake_assessment(
        {
            "engine_id": "engine-ip",
            "assessment_id": "ip-1",
            "resources": [
                {"resource_id": "man1-core-r1", "severity": "critical", "cause": "bgp down"}
            ],
        }
    )
    assert out_ip.projection is not None
    envelope = await intake.on_assessment_and_projection(out_ip.assessment, out_ip.projection)
    assert envelope is not None
    assert set(envelope.assessment_refs.keys()) == {"engine-optical", "engine-ip"}
    assert set(envelope.projection_refs.keys()) == {"engine-optical", "engine-ip"}

    # 3. Correlating incident attaches as primary ticket
    inc_doc = await db["itsm_records"].find_one({"ticket_id": "INC0001001"})
    assert inc_doc is not None
    envelope = await intake.on_itsm_ticket(ItsmRecordDocument.model_validate(inc_doc))
    assert envelope is not None
    assert envelope.correlation_status == "correlated"
    assert envelope.ticket_links[0].ticket_id == "INC0001001"
    assert envelope.ticket_links[0].role == "primary"

    # 4. Emergency change request attaches as remediation WITHOUT changing kind='unplanned'
    emerg_chg = ItsmRecordDocument(
        _id="itsm:servicenow:CHG00999",
        record_type="change_request",
        ticket_id="CHG00999",
        state="Implement",
        change_type="Emergency",
        short_description="Emergency fibre reroute",
        justification="Restore MAN1-LON1 connectivity",
        ci_ids=["ent:circuits.circuit:nb-701"],
    )
    envelope = await intake.on_itsm_ticket(emerg_chg)
    assert envelope is not None
    assert envelope.kind == "unplanned"
    assert len(envelope.ticket_links) == 2
    assert any(t.ticket_id == "CHG00999" and t.role == "remediation" for t in envelope.ticket_links)

    # Root cause attributes both SIA engines and ServiceNow ticket
    assert {e.source for e in envelope.root_cause.engines} == {"engine-optical", "engine-ip"}
    assert any(t.source == "servicenow" for t in envelope.root_cause.tickets)


async def test_planned_outage_incident_attach_and_explicit_outage_linking(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    _, embedder = await _seed_all(client, db, settings)
    intake = OutageIntakeService(db, settings, embedder)
    store = OutageEnvelopeStore(db, settings, embedder)

    # Planned outage created from scheduled change (impact computed on Zone 2 planned-change)
    chg_doc = await db["itsm_records"].find_one({"ticket_id": "CHG0003001"})
    assert chg_doc is not None
    planned = await intake.on_itsm_ticket(ItsmRecordDocument.model_validate(chg_doc))
    assert planned is not None
    assert planned.kind == "planned"
    assert planned.lifecycle_state == "scheduled"
    assert "planned-change" in planned.projection_refs

    # Incident raised during planned window attaches as related WITHOUT changing kind='planned'
    overrun_inc = ItsmRecordDocument(
        _id="itsm:servicenow:INC-OVR-1",
        record_type="incident",
        ticket_id="INC-OVR-1",
        state="In Progress",
        short_description="Maintenance overrun on man1-core-r1",
        ci_ids=["ent:dcim.device:nb-101"],
    )
    planned = await intake.on_itsm_ticket(overrun_inc)
    assert planned is not None
    assert planned.kind == "planned"
    assert any(t.ticket_id == "INC-OVR-1" and t.role == "related" for t in planned.ticket_links)

    # Separate ticket-initiated envelope explicitly linked without mutating ownership
    separate_inc = ItsmRecordDocument(
        _id="itsm:servicenow:INC-SEP-2",
        record_type="incident",
        ticket_id="INC-SEP-2",
        state="New",
        short_description="Customer call on unrelated site BHM1",
        ci_ids=["ent:dcim.device:nb-121"],
    )
    sep = await intake.on_itsm_ticket(separate_inc)
    assert sep is not None
    assert sep.id != planned.id

    src_linked, tgt_linked = await intake.link_outages_explicit(
        planned.id, sep.id, relation="related"
    )
    assert any(ref.outage_id == sep.id for ref in src_linked.linked_outages)
    assert any(ref.outage_id == planned.id for ref in tgt_linked.linked_outages)
    # Original ownership and IDs remain untouched
    assert (await store.get_envelope(planned.id)) is not None
    assert (await store.get_envelope(sep.id)) is not None


async def test_pointer_carry_through_freeze_protection_filters_and_vector_search(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    runner, embedder = await _seed_all(client, db, settings)

    asm_svc = AssessmentService(db, settings)
    prj_svc = ProjectionService(db, settings)
    intake = OutageIntakeService(db, settings, embedder)
    store = OutageEnvelopeStore(db, settings, embedder)

    # Outage A (unfrozen) and Outage B (will be frozen)
    a1 = await asm_svc.intake_assessment(
        {
            "engine_id": "engine-optical",
            "assessment_id": "opt-a",
            "resources": [
                {"resource_id": "CIR-MAN1-LON1-PRI", "severity": "critical", "cause": "fibre cut"}
            ],
        }
    )
    assert a1.projection is not None
    out_a = await intake.on_assessment_and_projection(a1.assessment, a1.projection)
    assert out_a is not None

    b1 = await asm_svc.intake_assessment(
        {
            "engine_id": "engine-ip",
            "assessment_id": "ip-b",
            "resources": [
                {"resource_id": "CIR-LON1-BHM1-01", "severity": "major", "cause": "wavelength loss"}
            ],
        }
    )
    assert b1.projection is not None
    out_b = await intake.on_assessment_and_projection(b1.assessment, b1.projection)
    assert out_b is not None

    # Resolve and freeze Outage B at version 1
    out_b = await transition_lifecycle(db, settings, embedder, out_b.id, "resolved")
    out_b = await freeze_outage(db, settings, embedder, out_b.id)
    assert out_b.freeze_state == "frozen"
    locked_b_ptr = out_b.projection_refs["engine-ip"]

    # Attempting to transition a frozen outage raises OutageFrozenError
    with pytest.raises(OutageFrozenError):
        await transition_lifecycle(db, settings, embedder, out_b.id, "active")

    # Advance inventory to v2 and recompute active projections
    r2 = await runner.apply_runtime_state("ent:circuits.circuit:nb-701", oper_status="down")
    superseded = await prj_svc.recompute_active_projections(r2.inventory_version)
    updated_ids = await propagate_projection_supersession(db, settings, embedder, superseded)

    assert out_a.id in updated_ids
    assert out_b.id not in updated_ids

    refreshed_a = await store.get_envelope(out_a.id)
    refreshed_b = await store.get_envelope(out_b.id)
    assert refreshed_a is not None and refreshed_b is not None
    assert refreshed_a.projection_refs["engine-optical"].inventory_version == r2.inventory_version
    assert refreshed_b.projection_refs["engine-ip"] == locked_b_ptr

    # Filter outages by affected customer and site
    acme_outages = await store.list_outages(customer="cust-acme", site="MAN1")
    assert any(o.id == out_a.id for o in acme_outages)
    assert all(o.id != out_b.id for o in acme_outages)

    # Vector search over outages (wait briefly for mongot indexing)
    hits = []
    for _ in range(15):
        hits = await store.vector_search("fibre cut Manchester", kind="unplanned", limit=5)
        if hits:
            break
        await asyncio.sleep(0.5)
    assert len(hits) >= 1
    assert hits[0][0].kind == "unplanned"
    assert out_a.window.started_at is not None
    assert (
        len(
            await store.list_outages(
                from_dt=out_a.window.started_at - timedelta(minutes=5),
                to_dt=out_a.window.started_at + timedelta(minutes=5),
            )
        )
        >= 1
    )
