"""Mandatory 3-tier freshness assessment and agent context formatting (tasks 6.1, 6.3, D9)."""

from __future__ import annotations

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.models import (
    EngineAssessmentDocument,
    EngineFreshnessDetail,
    EstimateRecordDocument,
    FreshnessBlock,
    FreshnessStatus,
    ImpactProjectionDocument,
    OutageEnvelopeDocument,
)
from sis.versioning import get_live_inventory_version


async def _check_footprint_changed(
    db: AsyncDatabase[dict[str, Any]],
    entity_ids: set[str],
    stamped_version: int,
) -> bool:
    if not entity_ids:
        return False
    changed = await db["entities"].find_one(
        {
            "_id": {"$in": list(entity_ids)},
            "inventory_version": {"$gt": stamped_version},
        },
        projection={"_id": 1},
    )
    return changed is not None


async def assess_assessment_freshness(
    db: AsyncDatabase[dict[str, Any]],
    assessment: EngineAssessmentDocument,
    *,
    live_version: int | None = None,
) -> FreshnessBlock:
    """Assess freshness of a Zone 2 Tier A engine assessment."""
    live = live_version if live_version is not None else await get_live_inventory_version(db)
    stamped = assessment.inventory_version

    if stamped > live:
        return FreshnessBlock(
            status="misaligned",
            is_current=False,
            stamped_version=stamped,
            live_version=live,
            version_lag=0,
            conflicting_stamps={"assessment": stamped, "live": live},
            warning=(
                f"MISALIGNED: engine assessment stamped at version {stamped} "
                f"exceeds live inventory version {live}."
            ),
        )

    if stamped < live:
        footprint = set(assessment.originating_resources) | {
            n.entity_id for n in assessment.impacted_nodes if n.entity_id
        }
        changed = await _check_footprint_changed(db, footprint, stamped)
        lag = live - stamped
        return FreshnessBlock(
            status="stale",
            is_current=False,
            stamped_version=stamped,
            live_version=live,
            version_lag=lag,
            footprint_changed=changed,
            warning=(
                f"STALE: engine assessment was stamped against inventory version {stamped} "
                f"(live is {live}, lag={lag}, footprint_changed={changed})."
            ),
        )

    return FreshnessBlock(
        status="current",
        is_current=True,
        stamped_version=stamped,
        live_version=live,
        version_lag=0,
        footprint_changed=False,
    )


async def assess_projection_freshness(
    db: AsyncDatabase[dict[str, Any]],
    projection: ImpactProjectionDocument,
    *,
    live_version: int | None = None,
) -> FreshnessBlock:
    """Assess freshness of a Zone 2 Tier B derived customer/site projection."""
    live = live_version if live_version is not None else await get_live_inventory_version(db)
    stamped = projection.inventory_version

    asm_doc = await db["engine_assessments"].find_one(
        {"_id": projection.assessment_ref},
        projection={"inventory_version": 1},
    )
    asm_ver = int(asm_doc["inventory_version"]) if asm_doc is not None else None

    if stamped > live or (asm_ver is not None and stamped < asm_ver):
        conflicts: dict[str, int] = {"projection": stamped, "live": live}
        if asm_ver is not None:
            conflicts["assessment"] = asm_ver
        return FreshnessBlock(
            status="misaligned",
            is_current=False,
            stamped_version=stamped,
            live_version=live,
            version_lag=max(0, live - stamped),
            conflicting_stamps=conflicts,
            warning=(
                f"MISALIGNED: projection stamped at v{stamped} conflicts with "
                f"assessment v{asm_ver} / live v{live}."
            ),
        )

    if stamped < live:
        footprint = {e.entity_id for e in projection.entities} | {
            ie.entity_id for ie in projection.informational_exposure
        }
        changed = await _check_footprint_changed(db, footprint, stamped)
        lag = live - stamped
        return FreshnessBlock(
            status="stale",
            is_current=False,
            stamped_version=stamped,
            live_version=live,
            version_lag=lag,
            footprint_changed=changed,
            warning=(
                f"STALE: derived customer/site projection was computed against inventory "
                f"version {stamped} (live is {live}, lag={lag}, footprint_changed={changed})."
            ),
        )

    return FreshnessBlock(
        status="current",
        is_current=True,
        stamped_version=stamped,
        live_version=live,
        version_lag=0,
        footprint_changed=False,
    )


async def assess_outage_freshness(
    db: AsyncDatabase[dict[str, Any]],
    outage: OutageEnvelopeDocument,
    *,
    live_version: int | None = None,
) -> FreshnessBlock:
    """Assess freshness across all referenced engines on a Zone 3 outage envelope."""
    live = live_version if live_version is not None else await get_live_inventory_version(db)

    pointer_versions = [p.inventory_version for p in outage.projection_refs.values()]
    asm_versions = [a.inventory_version for a in outage.assessment_refs.values()]
    all_stamps = pointer_versions or asm_versions
    min_stamp = min(all_stamps) if all_stamps else live

    # 1. Frozen outage envelopes explicitly report locked snapshot metadata
    if outage.freeze_state == "frozen":
        return FreshnessBlock(
            status="frozen",
            is_current=False,
            is_frozen=True,
            stamped_version=min_stamp,
            snapshot_version=min_stamp,
            live_version=live,
            version_lag=max(0, live - min_stamp),
            warning=(
                f"FROZEN SNAPSHOT: outage {outage.id} is locked at inventory version {min_stamp} "
                f"(live inventory is {live}); not live current impact."
            ),
        )

    engine_details: list[EngineFreshnessDetail] = []
    conflicts: dict[str, int] = {}
    any_footprint_changed = False
    worst_status: FreshnessStatus = "current"

    for engine_id, ptr in outage.projection_refs.items():
        prj_doc = await db["impact_projections"].find_one({"_id": ptr.projection_id})
        asm_ptr = outage.assessment_refs.get(engine_id)
        asm_ver = asm_ptr.inventory_version if asm_ptr else None

        if prj_doc is None:
            conflicts[f"outage_pointer:{engine_id}"] = ptr.inventory_version
            worst_status = "misaligned"
            engine_details.append(
                EngineFreshnessDetail(
                    engine_id=engine_id,
                    assessment_version=asm_ver,
                    projection_version=ptr.inventory_version,
                    status="misaligned",
                    version_lag=max(0, live - ptr.inventory_version),
                )
            )
            continue

        prj = ImpactProjectionDocument.model_validate(prj_doc)
        if ptr.inventory_version != prj.inventory_version or ptr.inventory_version > live:
            conflicts[f"outage_pointer:{engine_id}"] = ptr.inventory_version
            conflicts[f"projection:{engine_id}"] = prj.inventory_version
            worst_status = "misaligned"
            engine_details.append(
                EngineFreshnessDetail(
                    engine_id=engine_id,
                    assessment_version=asm_ver,
                    projection_version=prj.inventory_version,
                    status="misaligned",
                    version_lag=max(0, live - prj.inventory_version),
                )
            )
            continue

        prj_fresh = await assess_projection_freshness(db, prj, live_version=live)
        if prj_fresh.footprint_changed:
            any_footprint_changed = True
        if prj_fresh.status == "misaligned":
            worst_status = "misaligned"
            if prj_fresh.conflicting_stamps:
                conflicts.update(prj_fresh.conflicting_stamps)
        elif prj_fresh.status == "stale" and worst_status != "misaligned":
            worst_status = "stale"

        engine_details.append(
            EngineFreshnessDetail(
                engine_id=engine_id,
                assessment_version=asm_ver,
                projection_version=prj.inventory_version,
                status=prj_fresh.status,
                version_lag=prj_fresh.version_lag,
                footprint_changed=prj_fresh.footprint_changed,
            )
        )

    # Check estimate stamp alignment if estimates exist on this unfrozen outage
    if outage.current_estimates is not None and pointer_versions:
        est_ver = outage.current_estimates.inventory_version
        max_ptr = max(pointer_versions)
        if est_ver > live or est_ver > max_ptr:
            conflicts["estimate"] = est_ver
            conflicts["projection_pointer"] = max_ptr
            worst_status = "misaligned"

    lag = max(0, live - min_stamp)
    if worst_status == "misaligned":
        return FreshnessBlock(
            status="misaligned",
            is_current=False,
            stamped_version=min_stamp,
            live_version=live,
            version_lag=lag,
            conflicting_stamps=conflicts or {"outage": min_stamp, "live": live},
            engines=engine_details,
            warning=(
                f"MISALIGNED: outage {outage.id} has conflicting derivation stamps "
                f"{conflicts} (live inventory is {live})."
            ),
        )

    if worst_status == "stale" or min_stamp < live:
        return FreshnessBlock(
            status="stale",
            is_current=False,
            stamped_version=min_stamp,
            live_version=live,
            version_lag=lag,
            footprint_changed=any_footprint_changed,
            engines=engine_details,
            warning=(
                f"STALE: outage {outage.id} references projections computed against inventory "
                f"version {min_stamp} (live is {live}, lag={lag}, "
                f"footprint_changed={any_footprint_changed})."
            ),
        )

    return FreshnessBlock(
        status="current",
        is_current=True,
        stamped_version=min_stamp,
        live_version=live,
        version_lag=0,
        footprint_changed=False,
        engines=engine_details,
    )


async def assess_estimate_freshness(
    db: AsyncDatabase[dict[str, Any]],
    estimate: EstimateRecordDocument,
    outage: OutageEnvelopeDocument | None = None,
    *,
    live_version: int | None = None,
) -> FreshnessBlock:
    """Assess freshness of a RAG estimate against live inventory and its parent outage."""
    live = live_version if live_version is not None else await get_live_inventory_version(db)
    if outage is not None and outage.freeze_state == "frozen":
        return FreshnessBlock(
            status="frozen",
            is_current=False,
            is_frozen=True,
            stamped_version=estimate.inventory_version,
            snapshot_version=estimate.inventory_version,
            live_version=live,
            version_lag=max(0, live - estimate.inventory_version),
            warning=(
                f"FROZEN SNAPSHOT: estimate locked at inventory version "
                f"{estimate.inventory_version} (live is {live})."
            ),
        )

    stamped = estimate.inventory_version
    if stamped > live:
        return FreshnessBlock(
            status="misaligned",
            is_current=False,
            stamped_version=stamped,
            live_version=live,
            conflicting_stamps={"estimate": stamped, "live": live},
            warning=f"MISALIGNED: estimate stamped v{stamped} exceeds live v{live}.",
        )
    if stamped < live:
        lag = live - stamped
        return FreshnessBlock(
            status="stale",
            is_current=False,
            stamped_version=stamped,
            live_version=live,
            version_lag=lag,
            warning=(
                f"STALE: estimate computed against inventory version {stamped} "
                f"(live is {live}, lag={lag})."
            ),
        )
    return FreshnessBlock(
        status="current",
        is_current=True,
        stamped_version=stamped,
        live_version=live,
        version_lag=0,
    )


def format_agent_context_text(text: str, freshness: FreshnessBlock) -> str:
    """Prepend a plain-text staleness or frozen-snapshot notice to non-current agent/RAG text."""
    if freshness.is_current:
        return text
    if freshness.is_frozen:
        notice = (
            f"[FROZEN SNAPSHOT: locked at inventory version {freshness.snapshot_version}; "
            f"live inventory is {freshness.live_version}]"
        )
    elif freshness.status == "misaligned":
        notice = (
            f"[MISALIGNED DATA WARNING: stamped={freshness.stamped_version}, "
            f"live={freshness.live_version}, conflicts={freshness.conflicting_stamps}]"
        )
    else:
        notice = (
            f"[STALE DATA WARNING: computed against inventory version {freshness.stamped_version}; "
            f"live inventory is {freshness.live_version} (lag={freshness.version_lag})]"
        )
    return f"{notice}\n{text}"
