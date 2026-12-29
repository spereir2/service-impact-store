"""Zone 2 Service Impact models: engine-asserted assessments and derived customer/site rows."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from sis.models.common import EntityLevel, Severity, utc_now

SiaFormat = Literal["graph", "path_tree", "netbox_trace", "flat"]
Zone2Status = Literal["active", "superseded", "cleared", "expired"]


class ImpactedNode(BaseModel):
    """Normalised resource node asserted as impacted by an external SIA engine."""

    resource_ref: str
    entity_id: str | None = None
    severity: Severity = "major"
    cause: str | None = None


class ImpactedEdge(BaseModel):
    """Directed edge preserved from structured graph/path SIA input."""

    source: str
    target: str
    rel: str = "connected_to"


class EngineAssessmentDocument(BaseModel):
    """Zone 2 Tier A: raw and normalised SIA assertion keyed by (engine_id, assessment_id)."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="_id")
    engine_id: str
    assessment_id: str
    format: SiaFormat
    analysed_at: datetime = Field(default_factory=utc_now)
    payload_hash: str
    raw_payload: dict[str, Any] | list[Any]
    originating_resources: list[str] = Field(default_factory=list)
    impacted_nodes: list[ImpactedNode] = Field(default_factory=list)
    impacted_edges: list[ImpactedEdge] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    inventory_version: int = Field(ge=0)
    status: Zone2Status = "active"
    superseded_by: str | None = None
    cleared_at: datetime | None = None
    expires_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)


class ImpactPathHop(BaseModel):
    """Single hop along an upward propagation path from originating resource to entity."""

    entity_id: str
    rel: str | None = None


class ProjectedEntity(BaseModel):
    """Impacted entity derived during upward assurance-graph traversal."""

    entity_id: str
    level: EntityLevel
    kind: str
    name: str
    site: str | None = None
    customer_id: str | None = None
    severity: Severity
    health: float = Field(ge=0.0, le=100.0)
    inventory_version: int = Field(ge=0)
    paths: list[list[ImpactPathHop]] = Field(default_factory=list)


class CustomerSiteRow(BaseModel):
    """Derived customer/site impact row computed on Zone 2 Tier B."""

    customer_id: str | None = None
    customer_service_id: str
    customer_service_name: str
    customer_topology_id: str | None = None
    site: str | None = None
    severity: Severity
    health: float = Field(ge=0.0, le=100.0)
    inventory_version: int = Field(ge=0)
    paths: list[list[ImpactPathHop]] = Field(default_factory=list)


class InformationalExposure(BaseModel):
    """Entity linked to an impacted dependency via an informational edge (no health penalty)."""

    entity_id: str
    level: EntityLevel
    rel: str
    target_entity_id: str


class ImpactProjectionDocument(BaseModel):
    """Zone 2 Tier B: derived customer/site projection linked to an engine assessment."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="_id")
    assessment_ref: str
    engine_id: str
    inventory_version: int = Field(ge=0)
    entities: list[ProjectedEntity] = Field(default_factory=list)
    customer_site_rows: list[CustomerSiteRow] = Field(default_factory=list)
    informational_exposure: list[InformationalExposure] = Field(default_factory=list)
    status: Zone2Status = "active"
    superseded_by: str | None = None
    cleared_at: datetime | None = None
    expires_at: datetime | None = None
    computed_at: datetime = Field(default_factory=utc_now)
