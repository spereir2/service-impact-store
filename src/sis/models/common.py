"""Shared enums, types, and helpers for domain models."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel

EntityLevel = Literal[
    "resource",
    "network_service",
    "customer_service",
    "customer_topology",
]

LEVEL_ORDER: dict[str, int] = {
    "resource": 0,
    "network_service": 1,
    "customer_service": 2,
    "customer_topology": 3,
}

EdgeType = Literal["impacting", "informational"]
RedundancyMode = Literal["active/active", "active/standby"]
Severity = Literal["critical", "major", "minor", "warning", "none"]
RuntimeRole = Literal["active", "standby", "none"]


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class SourceRef(BaseModel):
    """Reference to an upstream read-only source record."""

    system: str
    type: str
    id: str | int
