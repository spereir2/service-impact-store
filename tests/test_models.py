"""Unit tests for Pydantic v2 domain models (task 1.4)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from sis.models import (
    CustomerSiteRow,
    Edge,
    EngineAssessmentDocument,
    EngineAssessmentPointer,
    EngineProjectionPointer,
    EntityDocument,
    FreshnessBlock,
    ImpactPathHop,
    ImpactProjectionDocument,
    ItsmRecordDocument,
    LinkedOutageRef,
    OutageEnvelopeDocument,
    SourceRef,
    TicketLink,
)


def test_entity_valid_with_site_customer_and_downward_edge() -> None:
    ent = EntityDocument(
        _id="ent:cs:vpn-1",
        level="customer_service",
        kind="l3vpn",
        name="Acme VPN",
        site="MAN1",
        customer_id="cust-acme",
        sources=[SourceRef(system="netbox", type="customer.service", id=10)],
        edges=[
            Edge(
                target="ent:ns:mpls-1",
                rel="depends_on",
                type="impacting",
                target_level="network_service",
            )
        ],
    )
    assert ent.id == "ent:cs:vpn-1"
    assert ent.site == "MAN1"
    assert ent.customer_id == "cust-acme"
    assert ent.edges[0].type == "impacting"


def test_entity_rejects_unknown_level() -> None:
    with pytest.raises(ValidationError):
        EntityDocument(
            _id="ent:bad:1",
            level="invalid_level",  # type: ignore[arg-type]
            kind="device",
            name="bad",
        )


def test_edge_rejects_untyped_or_unknown_type() -> None:
    with pytest.raises(ValidationError):
        Edge(target="ent:1", rel="depends_on", type="unknown")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        Edge(target="ent:1", rel="depends_on", type=None)  # type: ignore[arg-type]


def test_entity_rejects_upward_impacting_edge() -> None:
    with pytest.raises(ValidationError, match="cannot point upward"):
        EntityDocument(
            _id="ent:dev:1",
            level="resource",
            kind="device",
            name="man-core-r1",
            edges=[
                Edge(
                    target="ent:cs:1",
                    rel="depends_on",
                    type="impacting",
                    target_level="customer_service",
                )
            ],
        )


def test_entity_allows_same_level_impacting_and_upward_informational() -> None:
    ent = EntityDocument(
        _id="ent:ns:1",
        level="network_service",
        kind="mpls",
        name="ns-1",
        edges=[
            Edge(
                target="ent:ns:2",
                rel="peers_with",
                type="impacting",
                target_level="network_service",
            ),
            Edge(
                target="ent:cs:1",
                rel="monitored_by",
                type="informational",
                target_level="customer_service",
            ),
        ],
    )
    assert len(ent.edges) == 2


def test_zone2_assessment_and_projection_models() -> None:
    assessment = EngineAssessmentDocument(
        _id="asm:opt:1",
        engine_id="engine-optical",
        assessment_id="opt-1",
        format="graph",
        payload_hash="abc123",
        raw_payload={"root_nodes": ["ent:circuit:1"]},
        originating_resources=["ent:circuit:1"],
        inventory_version=42,
    )
    projection = ImpactProjectionDocument(
        _id="prj:opt:1:v42",
        assessment_ref=assessment.id,
        engine_id="engine-optical",
        inventory_version=42,
        customer_site_rows=[
            CustomerSiteRow(
                customer_id="cust-acme",
                customer_service_id="ent:cs:1",
                customer_service_name="Acme VPN",
                customer_topology_id="ent:ct:1",
                site="MAN1",
                severity="critical",
                health=0.0,
                inventory_version=42,
                paths=[[ImpactPathHop(entity_id="ent:circuit:1")]],
            )
        ],
    )
    assert projection.assessment_ref == assessment.id
    assert projection.customer_site_rows[0].site == "MAN1"


def test_outage_envelope_forbids_local_blast_radius_rows() -> None:
    outage = OutageEnvelopeDocument(
        _id="out:1",
        kind="unplanned",
        lifecycle_state="active",
        freeze_state="unfrozen",
        ticket_links=[TicketLink(ticket_type="incident", ticket_id="INC001", role="primary")],
        linked_outages=[LinkedOutageRef(outage_id="out:2", relation="related")],
        assessment_refs={
            "engine-optical": EngineAssessmentPointer(
                assessment_id="asm:opt:1", inventory_version=42
            )
        },
        projection_refs={
            "engine-optical": EngineProjectionPointer(
                projection_id="prj:opt:1:v42", inventory_version=42
            )
        },
    )
    assert outage.kind == "unplanned"
    assert outage.freeze_state == "unfrozen"

    with pytest.raises(ValidationError):
        OutageEnvelopeDocument.model_validate(
            {
                "_id": "out:bad",
                "kind": "unplanned",
                "lifecycle_state": "active",
                "customer_site_rows": [{"customer_id": "cust-1"}],
            }
        )

    with pytest.raises(ValidationError):
        OutageEnvelopeDocument.model_validate(
            {
                "_id": "out:bad2",
                "kind": "planned",
                "lifecycle_state": "scheduled",
                "affected_services": ["ent:cs:1"],
            }
        )


def test_frozen_outage_sets_frozen_at() -> None:
    outage = OutageEnvelopeDocument(
        _id="out:frozen",
        kind="unplanned",
        lifecycle_state="closed",
        freeze_state="frozen",
    )
    assert outage.frozen_at is not None


def test_itsm_and_freshness_models() -> None:
    ticket = ItsmRecordDocument(
        _id="itsm:sn:INC001",
        record_type="incident",
        ticket_id="INC001",
        state="In Progress",
        short_description="Core fibre cut",
        ci_ids=["ent:circuit:1"],
    )
    freshness = FreshnessBlock(
        status="current",
        is_current=True,
        stamped_version=42,
        live_version=42,
        version_lag=0,
    )
    assert ticket.record_type == "incident"
    assert freshness.is_current is True
