"""Zone 3 outage lifecycle transitions and pointer carry-through on supersession (task 5.4)."""

from __future__ import annotations

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.models import (
    EngineProjectionPointer,
    FreezeState,
    ImpactProjectionDocument,
    OutageEnvelopeDocument,
    OutageLifecycleState,
    TimelineEntry,
    utc_now,
)
from sis.outages.envelope import OutageEnvelopeStore
from sis.outages.freeze import OutageFrozenError
from sis.rag.embed import Embedder


async def transition_lifecycle(
    db: AsyncDatabase[dict[str, Any]],
    settings: Settings,
    embedder: Embedder,
    outage_id: str,
    new_state: OutageLifecycleState,
    *,
    detail: str = "",
    ref_id: str | None = None,
    auto_freeze_on_close: bool = True,
) -> OutageEnvelopeDocument:
    """Transition an unfrozen outage's lifecycle_state and append to its timeline."""
    store = OutageEnvelopeStore(db, settings, embedder)
    outage = await store.get_envelope(outage_id)
    if outage is None:
        raise KeyError(f"Outage not found: {outage_id}")
    if outage.freeze_state == "frozen":
        raise OutageFrozenError(f"Cannot transition frozen outage {outage_id}")

    now = utc_now()
    window = outage.window
    if new_state == "active" and window.started_at is None:
        window = window.model_copy(update={"started_at": now})
    if new_state in ("resolved", "closed", "cancelled") and window.ended_at is None:
        window = window.model_copy(update={"ended_at": now})

    timeline = [
        *outage.timeline,
        TimelineEntry(
            timestamp=now,
            event=f"lifecycle:{new_state}",
            detail=detail or f"Transitioned from {outage.lifecycle_state} to {new_state}",
            ref_id=ref_id,
        ),
    ]

    freeze_state: FreezeState = outage.freeze_state
    frozen_at = outage.frozen_at
    if auto_freeze_on_close and new_state == "closed":
        freeze_state = "frozen"
        frozen_at = now
        timeline.append(
            TimelineEntry(
                timestamp=now,
                event="frozen",
                detail="Auto-frozen upon outage closure",
                ref_id=ref_id,
            )
        )

    updated = outage.model_copy(
        update={
            "lifecycle_state": new_state,
            "window": window,
            "freeze_state": freeze_state,
            "frozen_at": frozen_at,
            "timeline": timeline,
        }
    )
    return await store.save_envelope(updated)


async def propagate_projection_supersession(
    db: AsyncDatabase[dict[str, Any]],
    settings: Settings,
    embedder: Embedder,
    superseded_map: dict[str, ImpactProjectionDocument],
) -> list[str]:
    """Update projection_refs on unfrozen outages when Zone 2 projections supersede.

    Frozen outages are strictly skipped so their snapshot pointers remain immutable.
    """
    if not superseded_map:
        return []
    store = OutageEnvelopeStore(db, settings, embedder)
    updated_ids: list[str] = []
    now = utc_now()

    async for doc in db["outages"].find({"freeze_state": "unfrozen"}):
        outage = OutageEnvelopeDocument.model_validate(doc)
        new_refs = dict(outage.projection_refs)
        new_timeline = list(outage.timeline)
        changed = False

        for engine_id, ptr in outage.projection_refs.items():
            replacement = superseded_map.get(ptr.projection_id)
            if replacement is not None:
                new_refs[engine_id] = EngineProjectionPointer(
                    projection_id=replacement.id,
                    inventory_version=replacement.inventory_version,
                )
                new_timeline.append(
                    TimelineEntry(
                        timestamp=now,
                        event="projection_superseded",
                        detail=(
                            f"Engine {engine_id} projection updated from "
                            f"v{ptr.inventory_version} to v{replacement.inventory_version}"
                        ),
                        ref_id=replacement.id,
                    )
                )
                changed = True

        if changed:
            scope_note = _summarise_projection_scope(list(superseded_map.values()))
            updated = outage.model_copy(
                update={
                    "projection_refs": new_refs,
                    "timeline": new_timeline,
                }
            )
            await store.save_envelope(updated, scope_note=scope_note)
            updated_ids.append(outage.id)

    return updated_ids


def _summarise_projection_scope(projections: list[ImpactProjectionDocument]) -> str:
    sites = sorted({r.site for p in projections for r in p.customer_site_rows if r.site})
    customers = sorted(
        {r.customer_id for p in projections for r in p.customer_site_rows if r.customer_id}
    )
    row_count = sum(len(p.customer_site_rows) for p in projections)
    parts = [f"{row_count} customer/site rows"]
    if customers:
        parts.append(f"customers={','.join(customers)}")
    if sites:
        parts.append(f"sites={','.join(sites)}")
    return " ".join(parts)
