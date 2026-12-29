"""Freshness evaluation models shared by all Zone 2 and Zone 3 response serialisers."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

FreshnessStatus = Literal["current", "stale", "misaligned", "frozen"]


class EngineFreshnessDetail(BaseModel):
    """Per-engine version alignment status for multi-engine outage reads."""

    engine_id: str
    assessment_version: int | None = None
    projection_version: int | None = None
    status: FreshnessStatus
    version_lag: int = 0
    footprint_changed: bool | None = None


class FreshnessBlock(BaseModel):
    """Mandatory freshness metadata attached to every Zone 2 and Zone 3 response."""

    status: FreshnessStatus
    is_current: bool
    is_frozen: bool = False
    stamped_version: int | None = None
    snapshot_version: int | None = None
    live_version: int = Field(ge=0)
    version_lag: int = 0
    footprint_changed: bool | None = None
    conflicting_stamps: dict[str, int] | None = None
    engines: list[EngineFreshnessDetail] = Field(default_factory=list)
    warning: str | None = None
