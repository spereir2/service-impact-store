"""Zone 1 foundational models: Resource + Service Inventory and ITSM Tickets."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sis.models.common import (
    LEVEL_ORDER,
    EdgeType,
    EntityLevel,
    RedundancyMode,
    RuntimeRole,
    Severity,
    SourceRef,
    utc_now,
)


class Edge(BaseModel):
    """Typed design-time dependency edge pointing from dependent to dependency."""

    target: str
    rel: str
    type: EdgeType
    target_level: EntityLevel | None = None
    group: str | None = None
    group_mode: RedundancyMode | None = None
    source: str | None = None


class Alarm(BaseModel):
    """Volatile operational alarm attached to an entity."""

    alarm_id: str
    severity: Severity
    message: str
    raised_at: datetime = Field(default_factory=utc_now)


class RuntimeState(BaseModel):
    """Volatile run-time operational state updated independently of edge skeleton."""

    oper_status: str = "up"
    role: RuntimeRole = "active"
    alarms: list[Alarm] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=utc_now)


class EntityDocument(BaseModel):
    """Denormalised, versioned assurance-graph entity (Data Kind 1)."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="_id")
    level: EntityLevel
    kind: str
    name: str
    site: str | None = None
    customer_id: str | None = None
    service_type_id: str | None = None
    sources: list[SourceRef] = Field(default_factory=list)
    single_source: bool = False
    attrs: dict[str, Any] = Field(default_factory=dict)
    edges: list[Edge] = Field(default_factory=list)
    state: RuntimeState = Field(default_factory=RuntimeState)
    record_version: int = Field(default=1, ge=1)
    inventory_version: int = Field(default=0, ge=0)
    summary: str = ""
    summary_hash: str = ""
    embedding: list[float] | None = None
    embedding_model: str | None = None
    embedding_pending: bool = False

    @model_validator(mode="after")
    def validate_impacting_edge_direction(self) -> EntityDocument:
        """Enforce that impacting edges never point upward in the four-level hierarchy."""
        src_rank = LEVEL_ORDER[self.level]
        for edge in self.edges:
            if edge.type == "impacting" and edge.target_level is not None:
                tgt_rank = LEVEL_ORDER[edge.target_level]
                if tgt_rank > src_rank:
                    raise ValueError(
                        f"Impacting edge from level '{self.level}' cannot point upward "
                        f"to level '{edge.target_level}' (target={edge.target})"
                    )
        return self


class EntityHistoryDocument(BaseModel):
    """Immutable historical snapshot of an entity record for point-in-time reads."""

    model_config = ConfigDict(populate_by_name=True)

    id: str | None = Field(default=None, alias="_id")
    entity_id: str
    record_version: int = Field(ge=1)
    inventory_version: int = Field(ge=0)
    recorded_at: datetime = Field(default_factory=utc_now)
    document: dict[str, Any]


ItsmRecordType = Literal["incident", "problem", "change_request"]


class ItsmRecordDocument(BaseModel):
    """Read-only ITSM ticket record (Data Kind 3: incidents, problems, change requests)."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="_id")
    record_type: ItsmRecordType
    system: str = "servicenow"
    ticket_id: str
    state: str
    short_description: str
    description: str = ""
    assignment_group: str | None = None
    cause_code: str | None = None
    change_type: str | None = None
    justification: str | None = None
    planned_start: datetime | None = None
    planned_end: datetime | None = None
    resolved_at: datetime | None = None
    resolution: str | None = None
    fix_duration_s: float | None = None
    work_notes: list[str] = Field(default_factory=list)
    ci_ids: list[str] = Field(default_factory=list)
    inventory_version: int = Field(default=0, ge=0)
    updated_at: datetime = Field(default_factory=utc_now)
    summary: str = ""
    summary_hash: str = ""
    embedding: list[float] | None = None
    embedding_model: str | None = None


class IngestionError(BaseModel):
    """Single isolated object error captured during an ingestion run."""

    object_id: str
    object_type: str | None = None
    error: str


class IngestionRunDocument(BaseModel):
    """Audit record for a single Zone 1 polling or webhook ingestion run."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="_id")
    source: str
    mode: Literal["poll", "webhook"]
    status: Literal["running", "succeeded", "partial", "failed"] = "running"
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None
    high_water_mark: datetime | None = None
    inventory_version: int | None = None
    objects_processed: int = 0
    objects_changed: int = 0
    errors: list[IngestionError] = Field(default_factory=list)
