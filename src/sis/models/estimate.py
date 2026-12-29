"""Zone 3 RAG estimation models."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from sis.models.common import utc_now

ConfidenceLevel = Literal["high", "medium", "low"]


class CitedNeighbour(BaseModel):
    """Historical outage or problem cited in a RAG estimate."""

    id: str
    similarity: float
    duration_s: float | None = None
    summary: str = ""
    source_id: str | None = None


class DurationEstimate(BaseModel):
    """Similarity-weighted duration estimate for an outage."""

    point_s: float | None = None
    p25_s: float | None = None
    p50_s: float | None = None
    p75_s: float | None = None
    remaining_s: float | None = None
    planned_window_s: float | None = None
    expected_overrun_s: float | None = None
    basis: Literal["similar_outages", "planned_window_plus_overrun", "insufficient_history"]
    confidence: ConfidenceLevel
    inputs_stale: bool = False
    confidence_reason: str = ""
    neighbours: list[CitedNeighbour] = Field(default_factory=list)
    excluded_misaligned_count: int = 0


class TimeToFixEstimate(BaseModel):
    """Similarity-weighted time-to-fix estimate grounded in past problem resolutions."""

    point_s: float | None = None
    p25_s: float | None = None
    p50_s: float | None = None
    p75_s: float | None = None
    basis: Literal["similar_problems", "insufficient_history"]
    confidence: ConfidenceLevel
    inputs_stale: bool = False
    confidence_reason: str = ""
    resolutions: list[CitedNeighbour] = Field(default_factory=list)
    excluded_misaligned_count: int = 0


class EstimateRecordDocument(BaseModel):
    """Versioned estimate record persisted to estimate_history."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="_id")
    outage_id: str
    inventory_version: int = Field(ge=0)
    engine_versions: dict[str, int] = Field(default_factory=dict)
    embedding_model: str
    duration: DurationEstimate | None = None
    time_to_fix: TimeToFixEstimate | None = None
    computed_at: datetime = Field(default_factory=utc_now)
