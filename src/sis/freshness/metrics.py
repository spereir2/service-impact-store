"""Per-zone and per-tier freshness metrics (JSON and Prometheus text format) (task 6.4)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from prometheus_client import CollectorRegistry, Gauge, generate_latest
from pymongo.asynchronous.database import AsyncDatabase

from sis.freshness.assess import (
    assess_assessment_freshness,
    assess_outage_freshness,
    assess_projection_freshness,
)
from sis.models import (
    EngineAssessmentDocument,
    ImpactProjectionDocument,
    OutageEnvelopeDocument,
    utc_now,
)
from sis.versioning import get_live_inventory_version


def _summarise_tier(
    items: list[tuple[str, int, datetime]],
    now: datetime,
) -> dict[str, Any]:
    counts = {"current": 0, "stale": 0, "misaligned": 0}
    lags: list[int] = []
    oldest_non_current_age_s: float = 0.0

    for status, lag, ts in items:
        if status in counts:
            counts[status] += 1
        lags.append(lag)
        if status != "current":
            age = max(0.0, (now - ts).total_seconds())
            if age > oldest_non_current_age_s:
                oldest_non_current_age_s = age

    return {
        "counts": counts,
        "max_version_lag": max(lags) if lags else 0,
        "mean_version_lag": round(sum(lags) / len(lags), 3) if lags else 0.0,
        "oldest_non_current_age_s": round(oldest_non_current_age_s, 3),
    }


async def compute_freshness_metrics(db: AsyncDatabase[dict[str, Any]]) -> dict[str, Any]:
    """Compute per-zone and per-tier freshness metrics directly from MongoDB."""
    now = utc_now()
    live_version = await get_live_inventory_version(db)

    # Zone 1: live version and time since last successful ingestion run per source
    zone1_sources: dict[str, dict[str, Any]] = {}
    pipeline: list[dict[str, Any]] = [
        {"$match": {"status": {"$in": ["succeeded", "partial"]}}},
        {"$sort": {"completed_at": -1}},
        {
            "$group": {
                "_id": "$source",
                "last_completed_at": {"$first": "$completed_at"},
                "status": {"$first": "$status"},
                "inventory_version": {"$first": "$inventory_version"},
            }
        },
    ]
    cursor = await db["ingestion_runs"].aggregate(pipeline)
    async for row in cursor:
        src = str(row["_id"])
        completed_at = row.get("last_completed_at")
        age_s = (
            round(max(0.0, (now - completed_at).total_seconds()), 3)
            if isinstance(completed_at, datetime)
            else None
        )
        zone1_sources[src] = {
            "last_completed_at": completed_at.isoformat() if completed_at else None,
            "age_seconds": age_s,
            "status": row.get("status"),
            "inventory_version": row.get("inventory_version"),
        }

    # Zone 2 Tier A: active engine assessments
    asm_stats: list[tuple[str, int, datetime]] = []
    async for doc in db["engine_assessments"].find({"status": "active"}):
        asm = EngineAssessmentDocument.model_validate(doc)
        fb = await assess_assessment_freshness(db, asm, live_version=live_version)
        asm_stats.append((fb.status, fb.version_lag, asm.created_at))

    # Zone 2 Tier B: active derived customer/site projections
    prj_stats: list[tuple[str, int, datetime]] = []
    async for doc in db["impact_projections"].find({"status": "active"}):
        prj = ImpactProjectionDocument.model_validate(doc)
        fb = await assess_projection_freshness(db, prj, live_version=live_version)
        prj_stats.append((fb.status, fb.version_lag, prj.computed_at))

    # Zone 3: open unfrozen outages + frozen count
    unfrozen_stats: list[tuple[str, int, datetime]] = []
    async for doc in db["outages"].find(
        {
            "freeze_state": "unfrozen",
            "lifecycle_state": {"$in": ["scheduled", "active", "mitigated"]},
        }
    ):
        outage = OutageEnvelopeDocument.model_validate(doc)
        fb = await assess_outage_freshness(db, outage, live_version=live_version)
        unfrozen_stats.append((fb.status, fb.version_lag, outage.updated_at))

    frozen_count = await db["outages"].count_documents({"freeze_state": "frozen"})

    return {
        "computed_at": now.isoformat(),
        "zone1": {
            "live_version": live_version,
            "sources": zone1_sources,
        },
        "zone2": {
            "assessments": _summarise_tier(asm_stats, now),
            "projections": _summarise_tier(prj_stats, now),
        },
        "zone3": {
            **_summarise_tier(unfrozen_stats, now),
            "frozen_count": frozen_count,
        },
    }


def render_prometheus_metrics(metrics: dict[str, Any]) -> str:
    """Render per-zone/tier freshness metrics in Prometheus text exposition format."""
    registry = CollectorRegistry()

    g_live = Gauge(
        "sis_inventory_live_version",
        "Current Zone 1 global inventory version",
        registry=registry,
    )
    g_stale = Gauge(
        "sis_stale_items",
        "Count of open items with freshness status stale",
        ["zone", "tier"],
        registry=registry,
    )
    g_misaligned = Gauge(
        "sis_misaligned_items",
        "Count of open items with freshness status misaligned",
        ["zone", "tier"],
        registry=registry,
    )
    g_max_lag = Gauge(
        "sis_version_lag_max",
        "Maximum inventory version lag across open items",
        ["zone", "tier"],
        registry=registry,
    )
    g_mean_lag = Gauge(
        "sis_version_lag_mean",
        "Mean inventory version lag across open items",
        ["zone", "tier"],
        registry=registry,
    )
    g_frozen = Gauge(
        "sis_frozen_outages",
        "Count of frozen outage envelopes in Zone 3",
        ["zone"],
        registry=registry,
    )

    g_live.set(float(metrics["zone1"]["live_version"]))

    tiers = [
        ("zone2", "assessments", metrics["zone2"]["assessments"]),
        ("zone2", "projections", metrics["zone2"]["projections"]),
        ("zone3", "outages", metrics["zone3"]),
    ]
    for zone, tier, data in tiers:
        g_stale.labels(zone=zone, tier=tier).set(float(data["counts"]["stale"]))
        g_misaligned.labels(zone=zone, tier=tier).set(float(data["counts"]["misaligned"]))
        g_max_lag.labels(zone=zone, tier=tier).set(float(data["max_version_lag"]))
        g_mean_lag.labels(zone=zone, tier=tier).set(float(data["mean_version_lag"]))

    g_frozen.labels(zone="zone3").set(float(metrics["zone3"]["frozen_count"]))
    return generate_latest(registry).decode("utf-8")
