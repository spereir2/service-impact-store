"""Zone 3 Outage Event Envelope models (first-class correlation anchor, never impact calculator)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sis.models.common import utc_now
from sis.models.estimate import DurationEstimate, TimeToFixEstimate

OutageKind = Literal["planned", "unplanned"]
OutageLifecycleState = Literal[
    "scheduled",
    "active",
    "mitigated",
    "resolved",
    "cancelled",
    "closed",
]
FreezeState = Literal["unfrozen", "frozen"]
TicketRole = Literal["primary", "related", "remediation", "child"]
OutageRelation = Literal["related", "parent", "child"]


class TicketLink(BaseModel):
    """Explicit link between an outage envelope and an upstream ITSM ticket."""

    system: str = "servicenow"
    ticket_type: Literal["incident", "problem", "change_request"]
    ticket_id: str
    role: TicketRole = "primary"
    linked_at: datetime = Field(default_factory=utc_now)


class LinkedOutageRef(BaseModel):
    """Explicit link between two outage envelopes without mutating ownership."""

    outage_id: str
    relation: OutageRelation = "related"
    linked_at: datetime = Field(default_factory=utc_now)


class EngineAssessmentPointer(BaseModel):
    """Pointer to a Zone 2 Tier A engine assessment."""

    assessment_id: str
    inventory_version: int = Field(ge=0)


class EngineProjectionPointer(BaseModel):
    """Pointer to a Zone 2 Tier B derived customer/site projection."""

    projection_id: str
    inventory_version: int = Field(ge=0)


class OutageWindow(BaseModel):
    """Operational and planned time boundaries for an outage envelope."""

    started_at: datetime | None = None
    ended_at: datetime | None = None
    planned_start: datetime | None = None
    planned_end: datetime | None = None


class RootCauseEntry(BaseModel):
    """Source-attributed root cause statement from an SIA engine or ITSM ticket."""

    source: str
    detail: str
    resource_ids: list[str] = Field(default_factory=list)
    cause_code: str | None = None


class RootCause(BaseModel):
    """Attributed root cause grouped by SIA engines and ITSM tickets."""

    engines: list[RootCauseEntry] = Field(default_factory=list)
    tickets: list[RootCauseEntry] = Field(default_factory=list)


class TimelineEntry(BaseModel):
    """Append-only operational timeline event on an outage envelope."""

    timestamp: datetime = Field(default_factory=utc_now)
    event: str
    detail: str
    ref_id: str | None = None


class CurrentEstimatesSummary(BaseModel):
    """Latest RAG estimates attached to the outage envelope."""

    estimate_id: str
    inventory_version: int = Field(ge=0)
    embedding_model: str
    duration: DurationEstimate | None = None
    time_to_fix: TimeToFixEstimate | None = None
    computed_at: datetime = Field(default_factory=utc_now)


class OutageEnvelopeDocument(BaseModel):
    """Zone 3 Outage Event Envelope.

    Strict `extra="forbid"` ensures locally computed blast-radius rows
    (such as `customer_site_rows` or `affected_services`) cannot be persisted
    inside the correlation envelope.
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    id: str = Field(alias="_id")
    kind: OutageKind
    lifecycle_state: OutageLifecycleState
    freeze_state: FreezeState = "unfrozen"
    frozen_at: datetime | None = None
    window: OutageWindow = Field(default_factory=OutageWindow)
    correlation_status: Literal["pending", "correlated"] = "pending"
    ticket_links: list[TicketLink] = Field(default_factory=list)
    linked_outages: list[LinkedOutageRef] = Field(default_factory=list)
    assessment_refs: dict[str, EngineAssessmentPointer] = Field(default_factory=dict)
    projection_refs: dict[str, EngineProjectionPointer] = Field(default_factory=dict)
    root_cause: RootCause = Field(default_factory=RootCause)
    timeline: list[TimelineEntry] = Field(default_factory=list)
    current_estimates: CurrentEstimatesSummary | None = None
    summary: str = ""
    summary_hash: str = ""
    embedding: list[float] | None = None
    embedding_model: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def validate_freeze_timestamp(self) -> OutageEnvelopeDocument:
        """Ensure frozen_at is present when freeze_state is frozen."""
        if self.freeze_state == "frozen" and self.frozen_at is None:
            self.frozen_at = utc_now()
        return self
