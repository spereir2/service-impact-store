"""Typed FastAPI request/response models enforcing mandatory FreshnessBlock (task 6.2, D9)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from sis.models import (
    CustomerSiteRow,
    EngineAssessmentDocument,
    EntityLevel,
    EstimateRecordDocument,
    FreshnessBlock,
    ImpactProjectionDocument,
    OutageEnvelopeDocument,
    OutageKind,
    OutageLifecycleState,
    OutageRelation,
    SiaFormat,
    TicketRole,
)


class EntitySearchRequest(BaseModel):
    query: str
    level: EntityLevel | None = None
    kind: str | None = None
    site: str | None = None
    source_system: str | None = None
    limit: int = Field(default=10, ge=1, le=50)


class SiaAssessmentRequest(BaseModel):
    engine_id: str | None = None
    assessment_id: str | None = None
    format: SiaFormat | None = None
    expires_in_seconds: int | None = None
    payload: dict[str, Any] | list[Any]


class AssessmentResponse(BaseModel):
    assessment: EngineAssessmentDocument
    projection_id: str | None = None
    outage_id: str | None = None
    created: bool = True
    cleared_assessment_ids: list[str] = Field(default_factory=list)
    freshness: FreshnessBlock


class AssessmentListResponse(BaseModel):
    excluded_count: int = 0
    items: list[AssessmentResponse]


class ProjectionResponse(BaseModel):
    projection: ImpactProjectionDocument
    freshness: FreshnessBlock


class ProjectionListResponse(BaseModel):
    excluded_count: int = 0
    items: list[ProjectionResponse]


class OutageResponse(BaseModel):
    """Zone 3 response clearly separating envelope, per-engine assessments, and derived rows."""

    envelope: OutageEnvelopeDocument
    assessments: dict[str, EngineAssessmentDocument] = Field(default_factory=dict)
    customer_site_rows: list[CustomerSiteRow] = Field(default_factory=list)
    freshness: FreshnessBlock


class OutageListResponse(BaseModel):
    excluded_count: int = 0
    items: list[OutageResponse]


class OutageSearchRequest(BaseModel):
    query: str
    kind: OutageKind | None = None
    lifecycle_states: list[OutageLifecycleState] | None = None
    require_current: bool = False
    limit: int = Field(default=10, ge=1, le=50)


class OutageSearchHit(BaseModel):
    score: float
    envelope: OutageEnvelopeDocument
    text: str
    freshness: FreshnessBlock


class OutageSearchResponse(BaseModel):
    query: str
    excluded_count: int = 0
    hits: list[OutageSearchHit]


class LinkTicketRequest(BaseModel):
    system: str = "servicenow"
    ticket_type: str = "incident"
    ticket_id: str
    role: TicketRole = "related"


class LinkOutageRequest(BaseModel):
    target_outage_id: str
    relation: OutageRelation = "related"


class FreezeOutageRequest(BaseModel):
    reason: str = "Explicit freeze requested via API"


class EstimateItemResponse(BaseModel):
    estimate: EstimateRecordDocument
    freshness: FreshnessBlock


class OutageEstimatesResponse(BaseModel):
    outage_id: str
    current: EstimateItemResponse | None = None
    history: list[EstimateItemResponse] = Field(default_factory=list)
    freshness: FreshnessBlock


class AgentRetrieveRequest(BaseModel):
    query: str
    kinds: list[str] | None = None
    level: EntityLevel | None = None
    site: str | None = None
    require_current: bool = False
    limit: int = Field(default=10, ge=1, le=50)
